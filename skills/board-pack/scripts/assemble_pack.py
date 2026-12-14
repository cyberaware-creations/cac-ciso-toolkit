#!/usr/bin/env python3
"""assemble_pack.py — stitch the section objects into one board pack.

The assembler **owns no data**. Every fact in a pack already lives in a producer's store and
has already been translated to board language by `ciso-board-translation`. What this script
adds is the part no producer can: one order, one through-line, one consolidated list of
decisions, and one honest account of what was missing.

Any temptation to *compute* a section's content belongs back in the producing skill. If you
find yourself adding a count, a band or a trend here, that is the bug.

Two responsibilities:

  **Validate.** Every `*.board.json` is checked against
  `references/section-contract.md` — the section name, the contract version, the exact item-key
  spelling, and the nesting. The flat per-item map is the dangerous one: it parses, so the
  render "succeeds", and every narrative silently falls back to a placeholder while the deck
  looks finished.

  **Assemble.** Deterministic ordering by audience, decisions deduplicated on text and never on
  meaning, cross-section counts, and a provenance record naming everything that was absent.

Standard library only. Subcommands:

  validate  <pack.manifest.json>
  assemble  <pack.manifest.json> [--out pack.json]
  self-test

See references/pack-structure.md for the order, the merge rule and the audience variants.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import date

# The graphics library owns the colour contract, including which brand tokens a client may
# override and the contrast floors an override has to clear. It is imported here — rather
# than the rules being restated — so a brand block is refused by `validate`, before a pack
# is assembled and rendered, instead of at render time when the operator has moved on.
# One copy of the floors, checked at the earliest moment they can be checked.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "renderers"))
import cac_graphics as _G  # noqa: E402

MANIFEST_VERSION = 1
CONTRACT_VERSION = 1

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

AUDIENCES = ("board", "audit-committee")

# The exact per-section item keys, from section-contract.md. Spelling is exact: this table is
# the enforcement the contract file promises.
SECTION_KEYS = {
    "risk": ("risks", "themes"),
    "posture": ("gaps",),
    "metrics": ("metrics",),
    "exceptions": ("acceptances", "exceptions"),
    # Named for what the section is ABOUT, per the contract's own rule. Not "vendors": the
    # register is contract-centric, because one provider commonly holds several arrangements
    # at different criticalities and a vendor-keyed section would force one line per company
    # for facts that differ per agreement.
    "vendor": ("arrangements",),
    # Named for what the section is ABOUT, on the same rule as `vendor`. Not "systems":
    # risk lives in the deployment, so one model used twice is two rows with different
    # owners and different exposures, and a system-keyed section would force one sentence
    # to cover both.
    "ai": ("deployments",),
    "incident": ("incidents",),
}

# `nist-csf` accepts `subcategories` as an alias for `gaps`. The contract says a validator may
# warn on it and MUST NOT reject it — every sidecar written before the contract existed is a
# valid v1 document.
DEPRECATED_ALIASES = {"posture": {"subcategories": "gaps"}}

# Keys the envelope owns. Anything else that is a dict is a suspected mis-spelled item map.
# `boundTo` is envelope, not content: it says which store state this prose was written
# against, and carries no sentence a board reads. Added to the envelope rather than bumping
# CONTRACT_VERSION because it is purely additive — every sidecar ever written omits it and
# still validates, and a version bump would refuse all of them to gain nothing.
# `opportunities` joins on the same terms and for the same reason — third use of the precedent
# above. It serves CSF 2.0 `GV.RM-07`, *"Strategic opportunities (i.e., positive risks) are
# characterized and are included in organizational cybersecurity risk discussions"*, which the
# suite had no element for. It is an ENVELOPE key rather than an item map so the mis-spelled-map
# detector does not flag it, and it is an array of `{text, cites, gvsc}` — see
# `validate_opportunities`, which refuses one with no `cites`.
ENVELOPE_KEYS = ("section", "executiveSummary", "decisions", "asOf", "contractVersion",
                 "boundTo", "opportunities")

# Both orderings are a JUDGEMENT, written down as chosen rather than left to look defaulted.
SECTION_ORDER = {
    # The frame first, then what we carry, how it moves, what we accepted, what happened.
    # `vendor` sits directly after `risk`: here is the exposure we carry, and here is who we
    # depend on to carry it. Placing third parties after metrics would put two sections
    # between a dependency and the risk it belongs to.
    # `ai` sits directly after `vendor`, in both audiences: dependencies first, then the
    # newest class of dependency. Most AI in a firm arrives through a third party, so the
    # third-party section is the context the AI section is read against — reversing them
    # would have a board meet the models before it meets who supplies them.
    "board": ("posture", "risk", "vendor", "ai", "metrics", "exceptions", "incident"),
    # An audit committee convened to examine controls, exceptions and incidents. That leads.
    # `vendor` follows `risk` here too, for the same reason, and ahead of posture because an
    # audit committee asks about outsourced dependencies before framework coverage.
    "audit-committee": ("incident", "exceptions", "risk", "vendor", "ai", "posture",
                        "metrics"),
}

SECTION_TITLE = {
    "posture": "Framework posture",
    "risk": "Risk",
    # Named for the relationship, not the register. A board does not convene to discuss a
    # vendor register; it discusses what the organisation depends on other people for.
    "vendor": "Third parties",
    # Spelled out rather than "AI". A board paper that abbreviates in its own section
    # heading reads as written for the people who already know what is in it.
    "ai": "Artificial intelligence",
    "metrics": "Metrics",
    "exceptions": "Accepted risks and exceptions",
    "incident": "Incidents",
    "pack": "Executive through-line",
}

# The through-line is an ordinary section-contract document whose section name no producer
# emits, because the assembler is its producer.
PACK_SECTION = "pack"


class Refusal(Exception):
    """A pack the assembler declines to build, with the reason a user can act on."""


def check_date(value, field: str) -> str:
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise Refusal(f"{field} must be a canonical zero-padded date, YYYY-MM-DD; "
                      f"got {value!r}")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise Refusal(f"{field} is not a real calendar date: {value!r}")
    return value


def _read_json(path: str, what: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise Refusal(f"no such {what}: {path}")
    except json.JSONDecodeError as exc:
        raise Refusal(f"{path} is not valid JSON (line {exc.lineno}, column {exc.colno}): "
                      f"{exc.msg}")


# --- The client brand ---------------------------------------------------------

def resolve_brand(value, base: str) -> dict:
    """Resolve a manifest `brand` — inline object or path — into a checked brand block.

    A client may re-colour the chrome and the measure bucket. A client may not re-colour
    RAG: those hexes carry measured contrast and colour-vision separation, and a substituted
    palette would discard both while still producing a chart that looked fine. The graphics
    library holds that rule; this function only decides *where the block came from* and
    refuses early if it fails.

    Returns {} for "no override", which renders CAC. An empty dict and an absent key mean the
    same thing here, which is why an absent key is not an error.
    """
    if value is None:
        return {}
    if isinstance(value, str):
        path = os.path.normpath(os.path.join(base, value))
        value = _read_json(path, "brand")
        if not isinstance(value, dict):
            raise Refusal(f"{path} must contain a JSON object, got {type(value).__name__}")
    if not isinstance(value, dict):
        raise Refusal("manifest 'brand' must be an object or a path to one, "
                      f"got {type(value).__name__}")
    problems = _G.validate_brand(value)
    if problems:
        raise Refusal("the brand override was refused:\n  - " + "\n  - ".join(problems))
    return value


# --- The manifest -------------------------------------------------------------

# BL-294. The short report's modes set its title and nothing else: the content rules are
# identical, because a diagnostic for a client and a 90-day plan for a new employer are the
# same evidence read for a different reader.
BRIEF_MODES = ("diagnostic", "new-role")

# Certification targets the brief can name. Only one has a CSF crosswalk lens today; the rest
# print a single line saying readiness must be assessed directly against the standard.
# `800-53-r5` is deliberately NOT offered as a CMMC lens — related, never readiness.
CERT_FRAMEWORKS = ("iso-27001-2022", "soc2", "hitrust", "cmmc-l2", "iso-42001", "other")
CERT_LENS = {"iso-27001-2022": "iso-27001-2022"}


def load_manifest(path: str) -> dict:
    """Read and check the manifest. Paths inside it resolve relative to its own directory.

    Relative-to-the-manifest rather than relative-to-the-cwd, so a manifest committed beside
    its sources keeps working from any working directory — which is how it will be run from a
    Makefile, a CI job and a shell, all three with different cwds.
    """
    raw = _read_json(path, "manifest")
    if not isinstance(raw, dict):
        raise Refusal(f"{path} must contain a JSON object, got {type(raw).__name__}")
    version = raw.get("manifestVersion", MANIFEST_VERSION)
    if version != MANIFEST_VERSION:
        raise Refusal(f"{path} declares manifestVersion {version!r}; this assembler "
                      f"implements {MANIFEST_VERSION}")
    audience = raw.get("audience") or "board"
    if audience not in AUDIENCES:
        raise Refusal(f"audience must be one of {', '.join(AUDIENCES)}; got {audience!r}")
    check_date(raw.get("asOf"), "asOf")
    sections = raw.get("sections")
    if not isinstance(sections, list) or not sections:
        raise Refusal(f"{path} must declare a non-empty 'sections' list")
    base = os.path.dirname(os.path.abspath(path))
    seen = []
    for i, entry in enumerate(sections):
        if not isinstance(entry, dict):
            raise Refusal(f"sections[{i}] must be an object, got {type(entry).__name__}")
        name = entry.get("section")
        if name not in SECTION_KEYS:
            raise Refusal(
                f"sections[{i}] declares section {name!r}, which is not one of "
                f"{', '.join(sorted(SECTION_KEYS))}. See "
                f"skills/board-pack/references/section-contract.md.")
        if name in seen:
            raise Refusal(f"section {name!r} is declared twice; one pack holds one of each")
        seen.append(name)
        for key in ("translations", "store"):
            if entry.get(key):
                entry[key + "Path"] = os.path.normpath(os.path.join(base, entry[key]))
    if raw.get("throughLine"):
        raw["throughLinePath"] = os.path.normpath(os.path.join(base, raw["throughLine"]))
    # CAC-AP-1. Optional, and absent is the normal case: a pack with no profile assembles
    # exactly as it did before, against every producer's full question set — which is the
    # safe direction and the one §2.2 requires.
    if raw.get("context"):
        raw["contextPath"] = os.path.normpath(os.path.join(base, raw["context"]))
    # BL-294: the short report. All three keys are optional and inert for the full pack —
    # a manifest without `mode` assembles byte-for-byte as before.
    mode = raw.get("mode")
    if mode is not None and mode not in BRIEF_MODES:
        raise Refusal(f"mode must be one of {', '.join(BRIEF_MODES)}; got {mode!r}")
    certs = raw.get("certifications")
    if certs is not None:
        if not isinstance(certs, list):
            raise Refusal("certifications must be a list of objects")
        for i, c in enumerate(certs):
            if not isinstance(c, dict) or c.get("framework") not in CERT_FRAMEWORKS:
                raise Refusal(f"certifications[{i}].framework must be one of "
                              f"{', '.join(CERT_FRAMEWORKS)}")
            for key in ("target", "source"):
                if not str(c.get(key) or "").strip():
                    raise Refusal(f"certifications[{i}] has no {key!r}. A certification target "
                                  f"is a commitment somebody made to somebody; record who.")
    if raw.get("plan"):
        raw["planPath"] = os.path.normpath(os.path.join(base, raw["plan"]))
    raw["brand"] = resolve_brand(raw.get("brand"), base)
    raw["audience"] = audience
    raw["manifestDir"] = base
    raw["manifestPath"] = os.path.abspath(path)
    return raw


# --- The section contract -----------------------------------------------------

def validate_section(name: str, raw: dict, path: str, grounded=None) -> dict:
    """Check one `*.board.json` against the contract. Returns {'warnings': [...], ...}.

    Errors are refusals — a section that half-renders is worse than one that does not render,
    because only one of those gets noticed. Warnings are surfaced on the provenance page and
    do not stop a pack.
    """
    warnings = []
    if not isinstance(raw, dict):
        raise Refusal(f"{path} must contain a JSON object, got {type(raw).__name__}")

    allowed = set(SECTION_KEYS[name]) if name in SECTION_KEYS else set()
    aliases = DEPRECATED_ALIASES.get(name, {})

    version = raw.get("contractVersion", CONTRACT_VERSION)
    if version != CONTRACT_VERSION:
        raise Refusal(
            f"{path} declares contractVersion {version!r}; this assembler implements "
            f"{CONTRACT_VERSION}. A section that half-renders is worse than one that does "
            f"not, so this is refused rather than best-efforted.")

    declared = raw.get("section")
    if declared is not None and declared != name:
        raise Refusal(f"{path} is a {declared!r} section but the manifest declares it as "
                      f"{name!r}. Pass the sidecar written for this section.")

    # The flat map. It parses, so without this the pack "succeeds" and every narrative falls
    # back to a placeholder while the deck looks finished.
    #
    # The test is narrow on purpose, and the limit is worth stating: the contract allows
    # passthrough string keys (`generatedBy`, and anything else it does not name), so a stray
    # top-level string cannot be rejected on sight. What can be rejected is a document with
    # stray strings and NO recognised content at all — which is what a flat map is. A sidecar
    # carrying a real summary AND a stray `"R-001": "..."` at top level is not caught here;
    # it renders correctly and the stray key is ignored, exactly as the contract says.
    #
    # `section` is a string too, so it and its fellow envelope keys are excluded — otherwise a
    # legitimately empty `{"section": "metrics"}` would be refused as a flat map, which is the
    # first thing this test did before that exclusion existed.
    item_maps = {k: v for k, v in raw.items() if isinstance(v, dict)}
    stray_strings = {k for k, v in raw.items()
                     if isinstance(v, str) and k not in ENVELOPE_KEYS}
    known_content = bool(item_maps) or raw.get("executiveSummary") or raw.get("decisions")
    if not known_content and stray_strings:
        raise Refusal(
            f'{path} looks like a flat {{"id": "sentence"}} map. Wrap it: '
            f'{{"{SECTION_KEYS[name][0]}": {{ ... }}}}. A flat map parses, so the pack would '
            f"assemble with every narrative silently replaced by a placeholder.")

    for key in item_maps:
        if key in allowed:
            continue
        if key in aliases:
            warnings.append(f"{path} uses the deprecated key {key!r}; "
                            f"{aliases[key]!r} is canonical")
            continue
        if key in ENVELOPE_KEYS:
            continue
        raise Refusal(
            f"{path} carries an item map named {key!r}, which is not a key of the {name!r} "
            f"section. Expected {' and '.join(repr(k) for k in SECTION_KEYS[name])}. "
            f"The spelling is exact — see section-contract.md.")

    if raw.get("asOf"):
        check_date(raw["asOf"], f"{path}:asOf")

    items = {}
    for key in SECTION_KEYS[name]:
        items[key] = dict(raw.get(key) or {})
    for alias, canonical in aliases.items():
        if raw.get(alias):
            items[canonical].update(raw[alias])

    total = sum(len(v) for v in items.values())
    if not total and not raw.get("executiveSummary"):
        warnings.append(f"the {name!r} section carries no items and no executive summary")
    if not raw.get("decisions"):
        warnings.append(f"the {name!r} section asks for no decision")

    return {
        "section": name,
        "path": path,
        "executiveSummary": raw.get("executiveSummary") or None,
        "items": items,
        "itemCount": total,
        "decisions": normalise_decisions(raw.get("decisions"), path),
        "opportunities": validate_opportunities(raw.get("opportunities"), path, grounded),
        "asOf": raw.get("asOf") or None,
        "contractVersion": version,
        "warnings": warnings,
    }


def grounding_key(text: str) -> str:
    """A stable id for a declared goal or crown jewel, derived from its own words.

    `business-context` stores strategic goals as plain strings — `add_listed` appends the
    sentence and nothing else. There is no id to cite, which matters, because the refusal
    below has always told authors to write `goal:<id>`. It named a format the data model could
    not supply, and nothing noticed because nothing resolved the reference (BL-95).

    Slugging the declared text supplies the id without changing the store, so every `.biz`
    written before this exists grounds correctly and exports byte-identically. Both sides are
    slugged, so `goal:Reduce time to market` and `goal:reduce-time-to-market` are one citation.
    """
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", str(text or "").lower())).strip("-")


def grounding_keys(context_path):
    """Every `goal:` / `crown-jewel:` reference a pack MAY cite, or None if none is bound.

    None and the empty set are different answers and the caller treats them differently. None
    means no applicability profile was bound, which CAC-AP-1 §2.2 calls the normal case — such
    a pack assembles exactly as it did before, so `cites` can only be checked for presence. An
    empty set means a context WAS bound and declares nothing citable, so every opportunity in
    that pack is ungrounded and is refused.

    An unreadable or malformed context yields None rather than raising, matching
    `store_organisation`: refusing a pack because one store is quiet would block the honest
    case to catch nothing.
    """
    if not context_path:
        return None
    try:
        with open(context_path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    ctx = doc.get("context") if isinstance(doc, dict) else None
    if not isinstance(ctx, dict):
        return None
    keys = set()
    for goal in (ctx.get("strategicGoals") or []):
        key = grounding_key(goal)
        if key:
            keys.add("goal:" + key)
    for cj in (ctx.get("crownJewels") or []):
        if isinstance(cj, dict) and grounding_key(cj.get("system")):
            keys.add("crown-jewel:" + grounding_key(cj.get("system")))
    return keys


def validate_opportunities(raw, path: str, grounded=None) -> list:
    """Positive risk, and the citation that is the whole point of it.

    CSF 2.0 `GV.RM-07` asks that strategic opportunities be characterised and included in
    cybersecurity risk discussions. Nothing in this suite served that Subcategory, and the
    reason it was defensible to skip is worth stating: `ciso-board-translation` warns that
    overclaiming destroys credibility faster than saying nothing, and *"better security helps
    the business move faster"* is unfalsifiable. Until `business-context` shipped there was
    nothing in the toolkit for an upside claim to cite, so silence was correct.

    That constraint is gone. `business-context` holds declared strategic goals, crown jewels
    and what each one enables — so the rule is:

    **An opportunity must cite one.** No citation, no entry. REFUSED, not warned, and refused
    here at the assembler rather than only discouraged in guidance, because a rule that lives
    only in prose is the rule this repo keeps having to convert into a check.

    That single requirement is what separates positive risk from sales language. *"This is what
    makes the renewal negotiable, against the cost-reduction goal recorded for the year"* is a
    claim with a source, and the source is a fact somebody in the business declared and signed
    their name to.

    Absent is normal and is NOT a finding. `GV.RM-07` asks that opportunities be characterised
    where they exist, not that every section invent one — and an "opportunities: none
    identified" placeholder would manufacture exactly the pressure to fill it that turns this
    into marketing copy.
    """
    if raw in (None, [], ()):
        return []
    if not isinstance(raw, list):
        raise Refusal(
            "%s: `opportunities` must be a list of {text, cites, gvsc}, got %s. It is not an "
            "item map — an opportunity has no register id, because it is a statement about a "
            "declared goal rather than about a record." % (path, type(raw).__name__))
    out = []
    for i, entry in enumerate(raw):
        where = "%s: opportunities[%d]" % (path, i)
        if not isinstance(entry, dict):
            raise Refusal("%s must be an object with `text` and `cites`, got %s"
                          % (where, type(entry).__name__))
        text = str(entry.get("text") or "").strip()
        cites = str(entry.get("cites") or "").strip()
        if not text:
            raise Refusal("%s has no `text`" % where)
        if not cites:
            raise Refusal(
                "%s has no `cites`, and an uncited opportunity is refused rather than warned.\n"
                "  An opportunity must name a declared strategic goal or crown-jewel "
                "dependency from `business-context` — `goal:<id>` or `crown-jewel:<system>`. "
                "Ungrounded upside on a board page costs more credibility than silence, which "
                "is the same reason this suite refuses to overclaim a regulatory obligation.\n"
                "  If there is nothing to cite, write no opportunity. Absence renders nothing "
                "and is not a finding: GV.RM-07 asks that opportunities be characterised where "
                "they exist, not that every section produce one.\n"
                "  The sentence was: %r" % (where, text[:120]))
        # BL-95. Presence was all this ever checked, so `goal:no-such-goal` assembled onto a
        # board page while the refusal above told the author to name a DECLARED goal. A
        # citation nothing resolves is indistinguishable from one that does, which makes the
        # rule decorative — and a decorative grounding rule on positive risk is worse than
        # none, because the page reads as evidenced.
        if grounded is not None and grounding_key_of(cites) not in grounded:
            available = ", ".join(sorted(grounded)) or "nothing citable is declared"
            raise Refusal(
                "%s cites %r, which the bound applicability profile does not declare.\n"
                "  An opportunity has to name a strategic goal or crown jewel somebody in the "
                "business declared and signed their name to. An unresolvable reference reads "
                "on the page exactly like a resolved one, which is how upside gets asserted "
                "against a goal nobody set.\n"
                "  Declared and citable here: %s\n"
                "  Add the goal with `business-context set-fact --goal`, cite one of the "
                "above, or write no opportunity.\n"
                "  The sentence was: %r" % (where, cites, available, text[:120]))
        out.append({"text": text, "cites": cites,
                    "gvsc": str(entry.get("gvsc") or "GV.RM-07").strip()})
    return out


def grounding_key_of(cites: str) -> str:
    """Normalise a `cites` value to the key space `grounding_keys` produces.

    Split on the FIRST colon only: `crown-jewel:` contains no colon but a goal's text might,
    and slugging the whole string would silently turn `goal:x` into `goal-x` and never match.
    """
    prefix, _, rest = str(cites or "").partition(":")
    return "%s:%s" % (prefix.strip().lower(), grounding_key(rest))


ALTITUDES = ("board", "management")


def normalise_decisions(raw, path: str) -> list:
    """Every decision as `{"text", "altitude"}`, from either shipped shape.

    A decision may be written as a bare string, or as `{"text": ..., "altitude": ...}`.
    A string means **unclassified**, not "board" — the difference matters, because guessing
    the altitude of an ask is exactly the inference this toolkit does not make. An
    unclassified ask stays in front of the board, which is the safe direction to fail: a
    management action shown to a board wastes five minutes, and a board decision quietly
    filed as a management action is a decision nobody took.

    Altitude is **declared by the producer, never inferred here.** Only the skill that
    raised the ask knows whether it needs a board, and no amount of reading the sentence
    tells the assembler. This follows the vanity flag: a human sets it, the engine reports
    it, and nothing pattern-matches its way to a governance judgement.
    """
    out = []
    for entry in raw or []:
        if isinstance(entry, str):
            text, altitude = entry, None
        elif isinstance(entry, dict):
            text = entry.get("text")
            altitude = entry.get("altitude")
            if not isinstance(text, str) or not text.strip():
                raise Refusal(
                    f"{path} carries a decision object with no 'text'. A decision the board "
                    f"cannot read is not a decision — see section-contract.md.")
            if altitude is not None and altitude not in ALTITUDES:
                raise Refusal(
                    f"{path} carries a decision with altitude {altitude!r}. Expected one of "
                    f"{' or '.join(repr(a) for a in ALTITUDES)}, or the key omitted. An "
                    f"unrecognised altitude is refused rather than defaulted, because "
                    f"defaulting it would silently re-file somebody's board decision.")
        else:
            raise Refusal(
                f"{path} carries a decision that is neither a string nor an object "
                f"({type(entry).__name__}). See section-contract.md.")
        if str(text or "").strip():
            out.append({"text": str(text).strip(), "altitude": altitude})
    return out


# --- Whose pack is this? ----------------------------------------------------------
#
# Every store in this suite records the organisation it describes, and until now nothing
# compared them. A manifest could name one company on the cover and assemble sections from
# four others — and the shipped specimen did exactly that, pulling posture, risk, metrics,
# exceptions and incident from stores belonging to three different fictional firms. Each page
# was correct about its own source. The document was a composite of companies that do not
# exist together, and nothing anywhere said so.
#
# That is worse than a wrong number. A board, an audit committee, a regulator or a court
# reading this pack would have no way to notice, because the cover is the only place the
# organisation is named and the cover is not evidence.
#
# So this REFUSES rather than warns, which is the opposite of how the pack treats almost
# everything else. The distinction is between a fact that is bad and a document that is not
# about one thing. §1.2 flag-never-block protects EXPOSURES — a lapsed acceptance must never
# be silently dropped, because suppressing it hides a risk someone accepted. Here there is no
# exposure to hide: the pack simply cannot be trusted to be about the entity on its cover, and
# rendering it anyway produces the authoritative-looking artifact that is the whole problem.
#
# The override is a consolidation declaration, attributed, in the manifest — the same shape
# `exceptions-register` demands for an acceptance and `business-context` demands for a flag.
# A group pack IS legitimate; a group pack assembled by accident is not, and the difference
# is a human saying so by name.

ORG_FIELDS = ("clientName", "orgName", "organisationName", "organizationName")

# Legal forms only. `group` and `holdings` are deliberately NOT here: they distinguish real
# entities, and this guard errs toward a refusal a human can override rather than toward a
# silent merge nobody sees. A false refusal is visible and cheap; a missed mismatch is the
# defect this exists for.
_LEGAL_FORM = re.compile(
    r"\b(ltd|limited|inc|incorporated|llc|llp|lp|plc|co|corp|corporation|company|"
    r"gmbh|ag|sa|sarl|nv|bv|ab|as|oy|pty|spa|srl)\b\.?", re.I)
_PARENTHETICAL = re.compile(r"\([^)]*\)")


def normalise_org(name: str) -> str:
    """A comparison key. `Acme Manufacturing Co.` and `ACME Manufacturing` are one company.

    Never stored and never rendered — the pack always shows what the source actually said,
    because a normalised name is this function's opinion and the store's name is the record.
    """
    text = _PARENTHETICAL.sub(" ", str(name or ""))
    text = _LEGAL_FORM.sub(" ", text)
    text = re.sub(r"[^0-9a-z]+", " ", text.lower())
    return " ".join(text.split())


def store_organisation(path: str) -> str:
    """The organisation a store says it describes, or "" if it does not say.

    An unreadable or nameless store contributes nothing rather than raising. Refusing a pack
    because one store omits a field it was never required to carry would block the honest
    case to catch nothing — the guard is about stores that DISAGREE, not stores that are quiet.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return ""
    if not isinstance(doc, dict):
        return ""
    for holder in (doc.get("meta") or {}, doc):
        if isinstance(holder, dict):
            for field in ORG_FIELDS:
                value = holder.get(field)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return ""


def organisation_claims(manifest: dict) -> list:
    """(source, name) for every place this pack states whose it is, in reading order."""
    claims = []
    if (manifest.get("client") or "").strip():
        claims.append(("the manifest cover", manifest["client"].strip()))
    if manifest.get("contextPath"):
        name = store_organisation(manifest["contextPath"])
        if name:
            claims.append(("the applicability profile", name))
    for entry in manifest.get("sections") or []:
        path = entry.get("storePath")
        if not path:
            continue
        name = store_organisation(path)
        if name:
            claims.append((f"the {entry['section']!r} store", name))
    return claims


def check_one_organisation(manifest: dict) -> list:
    """Refuse a pack assembled from stores belonging to different organisations.

    Returns the provenance lines a consolidated pack must carry; raises otherwise.
    """
    claims = organisation_claims(manifest)
    groups = {}
    for source, name in claims:
        groups.setdefault(normalise_org(name), []).append((source, name))
    groups.pop("", None)
    if len(groups) <= 1:
        return []

    detail = "\n".join(f"  - {source} says {name!r}"
                       for members in groups.values() for source, name in members)
    consolidation = manifest.get("consolidation")
    if not isinstance(consolidation, dict):
        raise Refusal(
            "this pack is assembled from stores belonging to %d different organisations:\n"
            "%s\n"
            "Refused rather than rendered. Every page would be correct about its own source "
            "and the pack as a whole would describe a company that does not exist, with "
            "nothing on any page for a reader to notice it by.\n"
            "If these entities genuinely belong in one pack, say so in the manifest and sign "
            "it:\n"
            '  "consolidation": {"declaredBy": "Name", "basis": "why these are one pack"}'
            % (len(groups), detail))
    missing = [k for k in ("declaredBy", "basis")
               if not str(consolidation.get(k) or "").strip()]
    if missing:
        raise Refusal(
            "manifest 'consolidation' is missing %s. Consolidating %d organisations into one "
            "board pack is a judgement someone has to own by name and justify, exactly as an "
            "accepted risk is — an unsigned consolidation is the silent merge this refusal "
            "exists to prevent, with an extra key.\nThe organisations are:\n%s"
            % (", ".join(missing), len(groups), detail))
    named = sorted({name for members in groups.values() for _s, name in members})
    return ["this pack consolidates %d organisations (%s) on a declaration by %s: %s"
            % (len(groups), "; ".join(named), consolidation["declaredBy"],
               consolidation["basis"])]


# --- Was this prose written against these numbers? --------------------------------
#
# A pack pairs each section's FIGURES, read live from its store, with that section's PROSE,
# read from a sidecar `ciso-board-translation` wrote at some earlier moment. Nothing tied the
# two together. A register edited after its sidecar was written produced a pack whose
# sentences described one state of the world and whose numbers described another, with the
# sidecar's `asOf` — a reporting date, not a store version — still agreeing with the pack.
#
# That is a quieter failure than a mixed-entity pack and a worse one to argue with later: the
# board was told a risk improved, in a sentence a human wrote and signed, beside a figure
# showing it did not.
#
# `boundTo` is OPTIONAL and additive. Every sidecar in existence predates it, so requiring one
# would refuse every pack ever built — and unlike the organisation check there is no honest
# default to fall back on. So:
#
#   * bound and matching   -> silence, which is the ordinary case and earns no words
#   * bound and MISMATCHED -> a warning naming both timestamps. The store moved under the
#                             prose, and that is exactly what this exists to catch.
#   * not bound            -> ONE note for the whole pack listing the unbound sections, never
#                             one note per section. Five notes on every pack until the world
#                             catches up is how a provenance page teaches people to skim it,
#                             which is the same reasoning that deferred `fact-unattributed`.

BINDING_KEY = "boundTo"


def _store_version(path: str) -> str:
    """The store's own last-modified stamp, as it records it. "" if it does not say."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return ""
    return str(doc.get("updatedAt") or "") if isinstance(doc, dict) else ""


def check_sidecar_bindings(manifest: dict, profile_version: str = "") -> dict:
    """Compare each sidecar's declared binding against the store being assembled now."""
    warnings, unbound = [], []
    for entry in manifest.get("sections") or []:
        name = entry.get("section")
        sidecar_path, store_path = entry.get("translationsPath"), entry.get("storePath")
        if not sidecar_path or not store_path:
            continue
        try:
            with open(sidecar_path, encoding="utf-8") as fh:
                sidecar = json.load(fh)
        except (OSError, ValueError):
            continue                      # validate_pack already reports an unreadable sidecar
        if not isinstance(sidecar, dict):
            continue
        bound = sidecar.get(BINDING_KEY)
        if not isinstance(bound, dict) or not bound:
            unbound.append(name)
            continue
        declared = str(bound.get("storeUpdatedAt") or "")
        actual = _store_version(store_path)
        if declared and actual and declared != actual:
            warnings.append(
                f"the {name!r} prose was written against the store as it stood at {declared} "
                f"and the store now reads {actual}: it has been edited since, so the "
                f"sentences in this section may describe a state its figures no longer show. "
                f"Re-run ciso-board-translation for {name!r}, or confirm the prose still holds")
        want_profile = str(bound.get("profileVersion") or "")
        if want_profile and profile_version and want_profile != profile_version:
            warnings.append(
                f"the {name!r} prose was written against applicability profile "
                f"{want_profile!r} and this pack was assembled against {profile_version!r}: "
                f"the perimeter moved, so the questions behind that prose are not the "
                f"questions behind these figures")
    notes = []
    if unbound:
        notes.append(
            "%s %s no `boundTo` block, so whether %s prose was written against the store "
            "being assembled here could not be checked. It is optional and additive; a "
            "sidecar that declares it gets that check."
            % (", ".join(f"{n!r}" for n in sorted(unbound)),
               "carries" if len(unbound) == 1 else "carry",
               "its" if len(unbound) == 1 else "their"))
    return {"warnings": warnings, "notes": notes}


def validate_pack(manifest: dict) -> dict:
    """Validate every declared section. Collects warnings; raises on the first error."""
    sections, warnings, missing = [], [], []
    # Read once for the whole pack. None when no applicability profile is bound, which is the
    # normal case and leaves `cites` checked for presence only (CAC-AP-1 §2.2).
    grounded = grounding_keys(manifest.get("contextPath"))
    for entry in manifest["sections"]:
        name = entry["section"]
        path = entry.get("translationsPath")
        if not path:
            missing.append(f"the {name!r} section declares no translations sidecar; "
                           f"it will render placeholders")
            sections.append({"section": name, "path": None, "executiveSummary": None,
                             "items": {k: {} for k in SECTION_KEYS[name]}, "itemCount": 0,
                             "decisions": [], "asOf": None,
                             "contractVersion": CONTRACT_VERSION, "warnings": []})
            continue
        raw = _read_json(path, f"{name} section sidecar")
        result = validate_section(name, raw, path, grounded)
        warnings.extend(result["warnings"])
        sections.append(result)
        store = entry.get("storePath")
        if store and not os.path.exists(store):
            missing.append(f"the {name!r} section declares store {entry['store']!r}, "
                           f"which does not exist")

    # asOf drift. A warning, not an error: mixing a July posture with a June metric snapshot
    # is sometimes deliberate and always worth seeing.
    dates = sorted({s["asOf"] for s in sections if s["asOf"]})
    if len(dates) > 1:
        detail = ", ".join(f'{s["section"]}={s["asOf"]}' for s in sections if s["asOf"])
        warnings.append(f"sections are dated differently ({detail}); a pack that mixes "
                        f"snapshots is sometimes deliberate and always worth seeing")

    return {"sections": sections, "warnings": warnings, "missing": missing,
            "sectionDates": dates}


# --- Assembly: order, decisions, rollups --------------------------------------

def order_sections(sections: list, audience: str) -> list:
    """Sections in this audience's fixed order, omitting the ones not present.

    Fixed matters. A pack whose section positions move quarter to quarter forces every
    reader to re-navigate and makes two quarters impossible to compare side by side.
    """
    by_name = {s["section"]: s for s in sections}
    return [by_name[name] for name in SECTION_ORDER[audience] if name in by_name]


def _normalise_decision(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().rstrip(".;:!?").casefold()


def consolidate_decisions(ordered: list, through_line: dict = None) -> list:
    """Every section's asks, merged into one list, in audience order.

    Deduplicated on a **normalised form only** — case-folded, whitespace-collapsed, trailing
    punctuation dropped. Two differently-worded asks stay two entries, always. The assembler
    cannot tell a genuine duplicate from two asks that happen to rhyme, and collapsing them
    on meaning would silently delete a decision the board was supposed to make.

    First appearance wins its position; a later duplicate only adds its section.

    The through-line's own asks go **first**, labelled `pack`. They are the cross-cutting ones
    — the asks that only something seeing every section could make — and a board that reads
    the synthesis and then meets the same ask again five sections later has been asked twice
    for one decision.
    """
    out, index = [], {}
    sources = list(ordered)
    if through_line and through_line.get("decisions"):
        sources.insert(0, {"section": PACK_SECTION,
                           "decisions": normalise_decisions(
                               through_line["decisions"], "the through-line sidecar")})
    for section in sources:
        for raw in section["decisions"]:
            text, altitude = raw["text"], raw["altitude"]
            if not text.strip():
                continue
            key = _normalise_decision(text)
            if key in index:
                entry = out[index[key]]
                if section["section"] not in entry["sections"]:
                    entry["sections"].append(section["section"])
                # Two sections wording one ask identically but filing it at different
                # altitudes is a disagreement between producers, not a merge conflict to
                # resolve here. Keep the higher one — the board seeing an ask it did not
                # need is recoverable; the board never seeing it is not.
                if entry["altitude"] != altitude and "board" in (entry["altitude"], altitude):
                    entry["altitude"] = "board"
                elif entry["altitude"] is None:
                    entry["altitude"] = altitude
            else:
                index[key] = len(out)
                out.append({"text": text, "sections": [section["section"]],
                            "altitude": altitude})
    return out


# Record ids as the producers mint them: R-003, A-002, X-001, M-001, I-002, and the CSF
# Subcategory form PR.DS-01. Used only to notice that two sections named the same record.
RECORD_ID_RE = re.compile(r"\b(?:[A-Z]{1,2}-\d{3,}|[A-Z]{2}\.[A-Z]{2}-\d{2})\b")


def possible_duplicate_asks(decisions: list) -> list:
    """Flag asks from different sections that name the same record, without merging them.

    The merge rule is textual and never semantic, for a good reason: the assembler cannot
    tell a real duplicate from two asks that happen to rhyme, and collapsing them would
    delete a decision the board was supposed to make. But the failure that rule permits is
    real — the exceptions section asking to "re-validate A-002 or withdraw it" and the
    incident section asking to "re-confirm or withdraw A-002" are one decision arriving
    twice, and a board asked twice for one decision is the thing consolidation exists to
    prevent.

    So: notice, name, and leave both entries standing. Surfacing beats smoothing over, and
    the person who can tell whether they are the same ask is the one writing the pack.
    """
    by_id = {}
    for entry in decisions:
        for rid in set(RECORD_ID_RE.findall(entry["text"])):
            by_id.setdefault(rid, []).append(entry)
    notes = []
    for rid, entries in sorted(by_id.items()):
        sections = []
        for entry in entries:
            for name in entry["sections"]:
                if name not in sections:
                    sections.append(name)
        if len(entries) > 1 and len(sections) > 1:
            notes.append(
                f"{len(entries)} separate decisions name {rid} ({', '.join(sections)}). "
                f"They were not merged — the wording differs and this assembler never merges "
                f"on meaning — but they may be one ask arriving twice.")
    return notes


# How many things a board can genuinely decide in one sitting.
#
# A convention this tool declares, not a standard it cites. There is no authority to appeal
# to here, so the number is named in one place, at the top, where a reader can disagree with
# it — rather than buried in a comparison where they would have to guess where it came from.
# It sits alongside the deck's own 12-18 slide target: both are claims about what a meeting
# can absorb, and both are the writer's to overrule.
BOARD_ASK_SITTING = 5


def crowded_board_agenda(decisions: list) -> list:
    """Say when a pack asks the board for more decisions than a sitting can take.

    Every ask in the list may be individually correct and still be wrong as an agenda. That
    is the same failure the organisation check and the conflict page exist for: an artifact
    true on every page and unusable as a whole. Ten votes in one meeting does not get ten
    decisions — it gets a few decisions and a queue nobody names.

    This counts and does not choose. Which asks are genuinely due this quarter needs the
    board's calendar, what was deferred last time, and what the chair will actually table:
    none of which is in this pack, and all of which the person writing it has.

    It deliberately suggests no remedy, because the obvious one is harmful. Re-pitching an
    ask from `board` to `management` would make this warning disappear without changing a
    thing about the exposure, and a governance tool that nudges toward relabelling decisions
    so the deck looks tidier is worse than one that stays quiet. Holding an ask back is a
    decision in itself, and it belongs in the minutes rather than in an altitude field.
    """
    board = [d for d in decisions if d.get("altitude") == "board"]
    if len(board) <= BOARD_ASK_SITTING:
        return []
    by_section = {}
    for entry in board:
        for name in entry.get("sections") or []:
            by_section[name] = by_section.get(name, 0) + 1
    breakdown = ", ".join("%s %d" % (n, c) for n, c in sorted(by_section.items()))
    return [
        "%d decisions in this pack are pitched at the board (%s), against the %d a sitting "
        "can genuinely take. Nothing was dropped and nothing was re-pitched: which asks are "
        "due this quarter is the writer's call, and an ask held back is itself a decision "
        "worth minuting."
        % (len(board), breakdown, BOARD_ASK_SITTING)]


# Each producer computes its own figures. The assembler runs the producer's analysis and
# READS them. It does not recompute a count, a band or a trend — any temptation to do so
# belongs back in the producing skill, and a headline the assembler derived would be a second
# number that could disagree with the section it sits above.
# --- Carrying severity, not deciding it ---------------------------------------
#
# A headline figure may carry a `sev` so the pack can show at a glance which
# numbers are the bad ones. Every rule below is the same rule the rest of this
# file follows for figures: the assembler READS what a producer declared and
# never decides anything itself.
#
# Two consequences worth stating, because both are easy to get wrong later:
#
#   * A `sev` is the WORST band the producer already declared among the items a
#     headline counts. It is not derived from the count. "3 risks over appetite"
#     is critical because one of those three risks is declared critical, not
#     because three is a lot of risks.
#   * A count of zero carries no `sev` at all. Nothing over appetite is the good
#     outcome, and colouring that zero red because it sits in the breach row
#     would report an alarm the number itself contradicts.
#
# Each producer names its bands in its own vocabulary. The translations below are
# stated once, per producer, and are translations only — never judgements. Where
# a producer declares nothing for a figure, the figure carries no sev and renders
# neutral, which is the honest rendering of "this is a population, not a status".
SEV_ORDER = ("good", "medium", "high", "critical")

# risk-register calls its lowest band `low`; the shared vocabulary calls it
# `good`. The other three names already agree.
RISK_BAND_SEV = {"low": "good", "medium": "medium",
                 "high": "high", "critical": "critical"}

# metrics-register bands on warn and critical only; anything past warn is ok.
# `warn` maps to `high`, not `medium`, so the pack agrees with the metric's own
# bullet — see skills/metrics-register/renderers/_common.py STATUS_SEV.
METRIC_STATUS_SEV = {"ok": "good", "warn": "high", "critical": "critical"}


def _worst(sevs):
    """The most severe band among those declared. None when none were.

    None is a real answer and not a failure: it means the producer declared no
    band for anything counted here, so the pack has nothing to colour with.
    """
    present = [s for s in sevs if s in SEV_ORDER]
    return max(present, key=SEV_ORDER.index) if present else None


# --- Figures: the chartable series behind each section ------------------------
#
# A headline is one number. A figure is a series a mark can be drawn from, and it obeys
# exactly the same rule: every value is lifted from a field the producer computed. The
# assembler picks *which* series is worth a board's attention and what kind of mark suits
# it — that is a presentation judgement, not a fact — but it never sums, counts or bands
# anything. Where a producer had no rollup to lift, the rollup was added to that producer
# (see exceptions-register and incident-materiality `counts.byBand`) rather than computed
# here, because a count derived in two places is a count that can disagree with itself.
#
# Every figure carries `source`, naming the analysis field it came from. That turns "read,
# not computed" from a claim in a doc into something a reader can check, and it is what the
# provenance page prints.
#
# Three kinds, and the colour contract decides which colour each gets:
#   bar       a categorical measure. No thresholds, so MEASURE — never RAG.
#   band-mix  a population split by a band the producer declared. RAG is legitimate here
#             precisely because the bands are declared rather than inferred.
#   bullet    one thresholded metric against its target, with its zones.

FIGURE_KINDS = ("bar", "band-mix", "bullet")

# The keys every figure carries regardless of kind. `kind` chooses the mark, `title` names it
# on the page, and `source` is the producer field the numbers came from — the printed receipt
# for "the pack computes nothing".
REQUIRED_FIGURE_KEYS = ("kind", "title", "source")


def _figure_contract_breach(fig):
    """What is wrong with this figure, or None if nothing is.
    Checked at the point of collection, and this is the lesson from the defect that made it
    necessary. `vendor` and `ai` returned bare `{label, value}` series points where a figure
    was expected. `_figure` in the renderer dispatches on `kind` and returns an empty string
    for anything it does not recognise, so the charts did not fail — they vanished. The
    headline numbers still printed, so the pack looked complete, and the only way to notice
    was to count figure captions against model entries by hand.
    A missing chart is exactly the failure this pack refuses everywhere else: the silent one.
    A breach is therefore named on the provenance page like every other thing that could not
    be drawn, rather than being allowed to disappear between two layers that each believed
    the other had checked.
    """
    if not isinstance(fig, dict):
        return "it is not an object"
    missing = [k for k in REQUIRED_FIGURE_KEYS if not fig.get(k)]
    if missing:
        return "it is missing " + ", ".join(missing)
    if fig["kind"] not in FIGURE_KINDS:
        return ("its kind %r is not one of %s"
                % (fig["kind"], ", ".join(FIGURE_KINDS)))
    if fig["kind"] in ("bar", "band-mix"):
        series = fig.get("series")
        if not isinstance(series, list) or not series:
            return "it is a %s carrying no series" % fig["kind"]
        for point in series:
            if not isinstance(point, dict) or "label" not in point or "value" not in point:
                return "one of its series points is missing a label or a value"
    elif fig["kind"] == "bullet":
        if fig.get("value") is None or not fig.get("threshold"):
            return "it is a bullet with no value or no threshold"
    return None


def _scale_label(level):
    """Capitalise for the page without rewriting the word the organisation declared.

    `str.capitalize()` lowercases the tail, which would turn a declared scale member like
    `IT-critical` into `It-critical`. A criticality scale is the customer's vocabulary and
    the pack prints it back, not a normalised version of it.
    """
    return level[:1].upper() + level[1:] if level else level

# A board pack is a document, not a dashboard. Past this many bullets the metrics page
# stops being read and starts being flipped past. What is dropped is named on the
# provenance page — a silent cap reads as "this is all of them".
MAX_METRIC_BULLETS = 6


def _posture_figures(a):
    by_fn = (a.get("coverage") or {}).get("byFunction") or {}
    if not by_fn:
        return []
    # `percent` is null for a Function with nothing assessed, and it is carried through as
    # null rather than dropped or zeroed. Both alternatives lie: zero says "assessed, and
    # covers nothing", and omission says the Function does not exist. Unassessed is its own
    # state and the mark draws it as one.
    series = [{"label": fid, "value": v.get("percent")} for fid, v in by_fn.items()]
    return [{"kind": "bar", "title": "Subcategory coverage by CSF Function",
             "unit": "percent", "series": series, "source": "coverage.byFunction",
             # No sev, for the reason the headline gives: a low coverage figure may be a
             # deliberately low Target that is fully met. Coverage is a measure.
             "note": "Coverage against Target. A Function with nothing assessed is shown "
                     "as unassessed, not as zero."}]


def _risk_figures(a):
    by_band = (a.get("summary") or {}).get("byBand") or {}
    if not by_band:
        return []
    series = [{"label": b.capitalize(), "value": by_band.get(b, 0),
               "sev": RISK_BAND_SEV[b]}
              for b in ("low", "medium", "high", "critical") if b in by_band]
    return [{"kind": "band-mix", "title": "Open risks by residual band",
             "series": series, "source": "summary.byBand"}]


def _metrics_figures(a):
    out = []
    for m in a.get("metrics") or []:
        thr = m.get("threshold")
        # A metric with no threshold has no zones, so it has no bullet to draw. It is not
        # missing from the pack — it is in the metrics section as a sentence like every
        # other. It simply has nothing for this kind of mark to say.
        if not thr or m.get("value") is None:
            continue
        fig = {"kind": "bullet", "title": m.get("name"), "unit": m.get("unit"),
               "value": m.get("value"), "direction": m.get("direction"),
               "threshold": thr, "source": "metrics[%s]" % m.get("metricId")}
        sev = METRIC_STATUS_SEV.get(m.get("status"))
        if sev is not None:
            fig["sev"] = sev
        out.append(fig)
    return out


def _exceptions_figures(a):
    by_band = (a.get("counts") or {}).get("byBand") or {}
    if not by_band:
        return []
    # `expired` and `closed` are lifecycle termini rather than severities, and the register's
    # own renderers hold them apart from the RAG bands for that reason. `expired` carries no
    # sev here and takes the unassessed treatment in the mix.
    sev_by_band = {"current": "good", "revalidation-due": "high",
                   "revalidation-overdue": "critical"}
    label = {"current": "Current", "revalidation-due": "Re-validation due",
             "revalidation-overdue": "Re-validation overdue", "expired": "Expired"}
    series = []
    for band, count in by_band.items():
        item = {"label": label.get(band, band), "value": count}
        if band in sev_by_band:
            item["sev"] = sev_by_band[band]
        series.append(item)
    fig = {"kind": "band-mix", "title": "Active acceptances and exceptions by band",
           "series": series, "source": "counts.byBand"}
    # This mix partitions the *active* records, so it sums to `active` and not to the total
    # the section may quote elsewhere. Saying which population is being split is not
    # optional: a chart summing to 4 beside a figure reading 6 makes a reader do arithmetic
    # to discover it was never the same population, and some of them will conclude one of
    # the two is wrong. The closed count is read, not subtracted.
    # Named unconditionally, including when nothing was excluded. "Active records only"
    # is true whether or not a closed record happens to exist this quarter, and a note that
    # appeared only when the excluded count was non-zero would make its own absence
    # meaningful — a reader would have to know the rule to read the silence.
    #
    # Phrased as two independent clauses rather than one sentence with a slot in it. The
    # slotted version produced "Active records only. No closed records not shown." on the
    # commonest case of all — a register with nothing closed — because the fixed tail
    # "not shown" collided with a substitution that was itself a negative. A double negative
    # on a board figure reads as unfinished at best and as the opposite of the truth at worst.
    closed = (a.get("counts") or {}).get("closed") or 0
    fig["note"] = ("Active records only. There are no closed records." if not closed else
                   "Active records only. %d closed record%s not shown."
                   % (closed, " is" if closed == 1 else "s are"))
    return [fig]


def _incident_figures(a):
    by_band = (a.get("counts") or {}).get("byBand") or {}
    # Every band, including the empty ones, is what the producer returns — but a board pack
    # that drew nine segments of which six were zero would spend a whole mark saying
    # nothing. The empty ones are dropped from the *drawing* and the total is unchanged,
    # because the segments that remain still sum to `open`.
    present = {b: n for b, n in by_band.items() if n}
    if not present:
        return []
    sev_by_band = {"disclosure-overdue": "critical", "disclosure-due": "high",
                   "material": "high", "not-material": "good", "filed": "good"}
    label = {"no-determination": "No determination", "assessing": "Under assessment",
             "not-yet-determinable": "Not yet determinable", "not-material": "Not material",
             "material": "Material", "disclosure-due": "Reporting window open",
             "disclosure-overdue": "Past a reporting deadline", "filed": "Reported"}
    series = []
    for band, count in present.items():
        item = {"label": label.get(band, band), "value": count}
        if band in sev_by_band:
            item["sev"] = sev_by_band[band]
        series.append(item)
    # Same rule as the exceptions mix, and here it matters more: this partitions the *open*
    # incidents, so it sums to `open` while the headline beside it counts every incident in
    # the period. Both counts come from the producer; neither is a subtraction.
    # Same double-negative trap as the exceptions note, and the same fix. This one was not in
    # the test report only because the specimen happens to carry a closed incident; on an
    # empty quarter it read "No closed incidents not shown."
    closed = (a.get("counts") or {}).get("closed") or 0
    note = ("Open incidents only; bands with none are not drawn. "
            + ("There are no closed incidents." if not closed else
               "%d closed incident%s not shown."
               % (closed, " is" if closed == 1 else "s are")))
    return [{"kind": "band-mix", "title": "Open incidents by band",
             "series": series, "source": "counts.byBand", "note": note}]


# --- Escalations: read from the producers, aggregated, never derived --------------
#
# CAC-EL-1 §1.3. An escalation is a derived, stateless determination made by the skill that
# owns the clock — a crossed band, a lapsed acceptance, a metric past its threshold. This
# assembler collects them and orders them; it decides nothing about them, on exactly the same
# terms as every headline figure. A pack that computed an escalation would be a second opinion
# able to contradict the section printed beside it.
#
# Only `risk-register` emits them today. The others are absent rather than empty, which is why
# this is a per-producer adapter and not a field the collector assumes: a skill that escalates
# nothing and a skill that cannot escalate yet are different states, and the provenance page
# says which is which.

ESCALATION_KEYS = ("subjectRef", "subjectKind", "trigger", "severity", "since", "evidence")

# Optional, and read only by the duplicate check below. A producer sets it when it can name,
# from data it already holds, the record in ANOTHER skill that its subject is the same thing
# as. Nothing here infers one: an absent or null `relatedRef` means no link was declared, and
# the assembler never goes looking for one.
ESCALATION_LINK_KEY = "relatedRef"


def possible_duplicate_escalations(escalations: list) -> list:
    """Flag escalations from different producers about one underlying record, without merging.

    The failure is real. `exceptions-register` owns the acceptance lifecycle and escalates
    `expired` on the authoritative record; `risk-register` keeps its own lightweight
    `accepted` marker and escalates `acceptance-lapsed` on that. One expiry, two entries, and
    — because each skill severities its own concern on its own terms — often two different
    severities for the same day. A board reading "one critical and one high" counts two
    problems.

    This is the same answer the assembler gives to two sections asking for one decision:
    notice, name, leave both standing. With one difference in its favour. `possible_duplicate_asks`
    regexes ids out of free prose and can only say the two *may* be the same ask, because it
    cannot tell a real duplicate from two asks that rhyme. Here the join is declared — the
    producer stamped `relatedRef` from a field it owns — so the identity is a fact, and the
    only judgement left is whether one fact reported twice needs saying twice.

    Merging is still refused, for the reason it is always refused: the two records were
    derived by two skills that each own a clock, and an assembler that dropped one would be
    deciding which owner was right. Reporting both, and saying they are linked, leaves that
    where it belongs.
    """
    by_id, notes = {}, []
    for e in escalations:
        keys = {e["subjectRef"]}
        link = e.get(ESCALATION_LINK_KEY)
        if link:
            keys.add(link)
        for key in keys:
            by_id.setdefault(key, []).append(e)
    for key, group in sorted(by_id.items()):
        sections = []
        for e in group:
            if e.get("section") not in sections:
                sections.append(e.get("section"))
        # Two triggers from ONE producer on one subject is ordinary and already ordered —
        # an incident with a missing anchor and a superseded determination is two facts, not
        # one reported twice. Only a cross-producer collision is the failure described above.
        #
        # This is the whole condition. An earlier version also guarded `len(group) < 2`,
        # which cannot fire: two distinct sections need two escalations to carry them, so
        # the group is already at least that big. Mutation testing found it unreachable and
        # it came out rather than staying as a branch no test could ever justify.
        if len(sections) < 2:
            continue
        named = ", ".join(sorted(
            "{} {} ({})".format(e.get("section"), e["subjectRef"], e["trigger"])
            for e in group))
        severities = sorted({e["severity"] for e in group})
        note = ("{} escalations are linked to the same record {}: {}. They were not merged — "
                "each was derived by the skill that owns that clock — but they may be one "
                "fact reported twice.".format(len(group), key, named))
        if len(severities) > 1:
            # Worth its own sentence. A reader who spots the duplicate still has to decide
            # which severity the board sees, and the pack must not quietly pick.
            note += (" They also disagree on severity ({}), so the same day reads as two "
                     "different sizes of problem.".format(", ".join(severities)))
        notes.append(note)
    return notes


def _risk_escalations(a):
    """The escalations risk-register derived. Lifted whole, not re-read field by field.

    Carried verbatim so the record the board sees is the record the producer emitted. Picking
    it apart here and rebuilding it would be the assembler asserting a shape, and the shape
    belongs to the contract.
    """
    return list(a.get("escalations") or [])


def _metrics_escalations(a):
    """The escalations metrics-register derived. Same contract, different subjectKind.

    The second producer, and the one that tests whether §1.3 actually generalises: a
    breached metric and a crossed risk band arrive here in one shape, and the pack orders
    them together without knowing anything about either skill's clock.
    """
    return list(a.get("escalations") or [])


def _exceptions_escalations(a):
    """The escalations exceptions-register derived — it owns the acceptance clock.

    Third producer, third subjectKind vocabulary (`acceptance` / `exception`). The pack
    still knows nothing about any of them: it orders by severity and prints what it was
    handed, which is the whole claim §1.3 makes.
    """
    return list(a.get("escalations") or [])


def _incident_escalations(a):
    """The escalations incident-materiality derived — statutory clocks, and only those.

    Fourth producer, and the narrowest of the four by design. This one emits no verdict, so
    what arrives here is a passed deadline, an absent anchor or a record that moved after a
    determination — never a judgment about materiality. The pack ranks it beside a crossed
    risk band and a breached metric and, as with the other three, understands none of them.
    """
    return list(a.get("escalations") or [])


# --- Applicability conflicts: the profile and the record disagreeing ---------------
#
# CAC-AP-1 §2.3 says a profile keeps the default question set proportionate and does NOT
# overrule an assessor standing in front of the evidence. `incident-materiality` implements
# that exactly: where the profile narrowed a battery away but the incident is tracked against
# that regime anyway, it keeps the clock and emits a conflict record saying so.
#
# It emitted them and this pack dropped them. A context-enabled pack therefore printed
# "the applicability profile narrowed incident", showed three references to Form 8-K, and
# said nothing at all about the profile declaring the entity not listed. Every page was
# individually true and the document as a whole was not, which is the failure mode a board
# paper is least able to defend itself against.
#
# Carried, never derived — the same rule as escalations. A conflict is the producer's
# determination about its own evidence; this assembler collects and orders, and if it ever
# computed one it would be a second opinion able to contradict the section beside it.
#
# These do NOT block. The producer's own comment is the reason: reported, never resolved.
# Blocking would resolve it — in favour of whichever side the pack happened to prefer — and
# the whole point is that a human resolves it in one place or the other. What they must be
# is impossible to hide, which is why they reach the provenance page, the incident section
# and the deck rather than only the JSON.

# `regime` is NOT required. It is a regulatory concept and not every conflict is regulatory:
# `nist-csf` reports a disagreement about whether an assessment lens applies, which has no
# regime at all. Requiring one would have made every posture conflict "malformed" and dropped
# it into a provenance note — a guard rejecting the very records it exists to carry.
CONFLICT_KEYS = ("battery", "flag", "sentence")


def _citable_ids(name: str, a: dict) -> list:
    """Identifiers a short-report plan item may cite, as the producer recorded them.

    A posture outcome is citable only once RATED below its Target — an unrated outcome is
    not a finding (BL-295), so a plan may not cite it as one. Every other producer's records
    are cited by their own `id`, from any top-level list of records it returns.
    """
    if name == "posture":
        return [g["subcategoryId"] for g in a.get("gaps") or []
                if g.get("current") is not None and g.get("subcategoryId")]
    ids = []
    for value in a.values():
        if isinstance(value, list):
            ids += [r["id"] for r in value
                    if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"]]
    return ids


def certification_readiness(manifest: dict, skills_root: str) -> tuple:
    """(rows, citable control ids, notes) for the manifest's certification targets.

    Each count is READ from `nist-csf crosswalk coverage --json`, the lens that already exists,
    and its disclaimer is carried verbatim. No percentage is formed and no target is called
    met: a crosswalk is derived from a CSF assessment, never an audit (see the lens's own
    disclaimer). A framework with no lens gets no figures at all.
    """
    import subprocess
    rows, ids, notes = [], set(), []
    store = next((e.get("storePath") for e in manifest["sections"]
                  if e["section"] == "posture"), None)
    for cert in (manifest.get("certifications") or [])[:2]:
        row = {"framework": cert["framework"], "target": cert["target"],
               "source": cert["source"], "lens": CERT_LENS.get(cert["framework"])}
        if row["lens"] and store:
            script = os.path.join(skills_root, "nist-csf", "scripts", "profile_analysis.py")
            proc = subprocess.run([sys.executable, script, "crosswalk", "coverage", store,
                                   "--lens", row["lens"], "--json"],
                                  capture_output=True, text=True, timeout=120)
            try:
                cov = json.loads(proc.stdout) if proc.returncode == 0 else None
            except json.JSONDecodeError:
                cov = None
            if cov is None:
                notes.append(f"the {row['lens']} crosswalk could not be read, so the "
                             f"{cert['framework']} target carries no readiness counts")
                row["lens"] = None
            else:
                controls = cov.get("controls") or []
                comp = cov.get("completeness") or {}
                outside = list(comp.get("controlsOutsideCSF") or [])
                every = [c.get("controlId") for c in controls] + outside
                row.update({
                    "frameworkName": cov.get("frameworkName"),
                    "controlsTotal": comp.get("controlsTotal"),
                    "banded": sum(1 for c in controls if not c.get("bandSuppressed")
                                  and c.get("band") not in ("unknown", "insufficient")),
                    "withheld": sum(1 for c in controls if c.get("bandSuppressed")),
                    "noRatingYet": sum(1 for c in controls if not c.get("bandSuppressed")
                                       and c.get("band") == "unknown"),
                    "outsideCSF": len(outside),
                    "categoryOnly": len(comp.get("controlsCategoryOnly") or []),
                    "managementClauses": sum(1 for i in every
                                             if str(i or "").startswith("Clause")),
                    "disclaimer": cov.get("disclaimer") or "",
                })
                ids.update(i for i in every if i)
        elif row["lens"]:
            notes.append(f"the {cert['framework']} target has a crosswalk lens but the pack "
                         f"has no posture store to read it from")
            row["lens"] = None
        rows.append(row)
    if len(manifest.get("certifications") or []) > 2:
        notes.append("the short report shows at most two certification targets; the manifest "
                     "declares %d" % len(manifest["certifications"]))
    return rows, ids, notes


def conflict_headline(c: dict) -> str:
    """One clause saying which way a conflict runs, for the provenance note and both renderers.

    BL-296. There used to be one template, written for incident-materiality — "N records are
    tracked against <regime> while the profile declares <flag> does not apply. The clocks were
    computed anyway." A posture conflict has no regime and no clock: it is an assessment LENS
    the profile and the Profile disagree about, and it runs in one of two directions. Fed a
    posture conflict, the template swapped the battery in for the regime and stated the
    disagreement backwards — it said the profile declared AI does not apply when the profile
    had declared AI in use. A board told the opposite of the declaration it is meant to resolve
    cannot resolve it.

    So the wording follows what the producer says the conflict IS. A regime conflict keeps the
    incident wording. A lens conflict is worded from the producer's `direction`. One with
    neither is stated as a disagreement and nothing more, rather than guessed into a direction.
    """
    regime = c.get("regime")
    battery, flag = c.get("battery") or "", c.get("flag") or ""
    if regime:
        return f"tracked against {regime} while the profile declares {regime} does not apply"
    direction = c.get("direction")
    if direction == "declared-in-use-not-applied":
        return f"{flag} declared in use, overlay not applied ({battery})"
    if direction == "declared-not-in-use-applied":
        return f"{flag} declared not in use, overlay applied ({battery})"
    return f"the profile and the {c.get('section') or 'section'} disagree about {battery}"


def _incident_conflicts(a):
    """Applicability conflicts incident-materiality reported, per incident.

    Read from the per-incident view rather than the top-level rollup so each one can name
    the incident it belongs to. A board asked to resolve a legal-perimeter disagreement
    needs to know which record raised it.
    """
    rows = []
    for inc in a.get("incidents") or []:
        for conflict in (inc.get("context") or {}).get("conflicts") or []:
            rows.append(dict(conflict, id=inc.get("id") or ""))
    return rows


def _posture_conflicts(a):
    """Applicability conflicts nist-csf reported about its own assessment lenses.

    Store-level rather than per-record: a Profile applies an overlay once, so there is no
    record to name. The `id` is left empty and the renderers show a dash — the alternative
    is inventing an identifier for a thing that does not have one.
    """
    return [dict(c, id="") for c in (a.get("context") or {}).get("conflicts") or []]


def _posture_headline(a):
    # No sev on either figure. A gap is a distance from a Target, and this skill
    # is explicit that a low coverage figure may be a deliberately low Target
    # that is fully met -- so a gap count is not a severity and must not be
    # coloured as one. See skills/nist-csf/assets/brand.md.
    completeness = (a.get("completeness") or {}).get("overall") or {}
    # BL-295. `gaps` ranks distance to Target with an unrated outcome counted from 0, which
    # is right for a working view and wrong for a headline: a 14-of-106 diagnostic read
    # "104 outcomes short of target" when 12 were. A gap is a RATED outcome below its Target.
    # The unrated are a different fact, and a board reading a first-month diagnostic needs
    # both, so they are stated beside it rather than folded in or dropped.
    # Both read from the producer, which states them; the pack computes nothing.
    summary = a.get("gapSummary") or {}
    rated_gaps = summary.get("belowTarget")
    not_assessed = completeness.get("notAssessed")
    assessed = completeness.get("assessed")
    return [("outcomes short of target", rated_gaps),
            ("outcomes assessed", assessed),
            ("outcomes not yet assessed", not_assessed)]


def _risk_headline(a):
    summary = a.get("summary") or {}
    # The band each over-appetite risk already carries. Read, not derived: the
    # engine writes residualBand and overAppetite onto every risk.
    over = [RISK_BAND_SEV.get(r.get("residualBand"))
            for r in (a.get("risks") or []) if r.get("overAppetite")]
    out = [("risks over appetite", summary.get("overAppetite"), _worst(over)),
           ("risks tracked", summary.get("total"))]
    # Money, at last. The register has always recorded `response.cost`; nothing ever showed
    # it, so a pack could carry eleven risks and not one figure a board could act on.
    #
    # The string and the counts both come from the producer — the assembler formats nothing
    # and sums nothing, which is the same rule every other headline follows. The label
    # carries `priced/of` because a total without its denominator is the false precision
    # this pack refuses everywhere else.
    tc = summary.get("treatmentCost") or {}
    if tc.get("priced"):
        label = f"recorded treatment cost, {tc['priced']} of {tc['of']} open risks priced"
        if not tc.get("currencyRecorded"):
            label += " (currency not recorded)"
        out.append((label, tc.get("display")))
    return out


def _metrics_headline(a):
    att = a.get("attention") or {}
    breached = set(att.get("breached") or [])
    worsening = set(att.get("worsening") or [])
    by_id = {m.get("metricId"): m for m in (a.get("metrics") or [])}

    def sev_of(ids):
        return _worst(METRIC_STATUS_SEV.get((by_id.get(i) or {}).get("status"))
                      for i in ids)

    return [("metrics past a threshold", len(breached), sev_of(breached)),
            # A trend is not a band, so this figure carries the worst status
            # among the metrics that are moving the wrong way, not a severity
            # invented from the direction of travel.
            ("metrics moving the wrong way", len(worsening), sev_of(worsening)),
            # The population, which this producer alone was not supplying.
            #
            # `_risk_headline` states the rule two hundred lines up — "a total without its
            # denominator is the false precision this pack refuses everywhere else" — and
            # posture, risk, exceptions and incident all follow it. Metrics did not, so a
            # pack carried "3 metrics past a threshold" with nothing anywhere saying
            # whether that was three of four or three of forty.
            #
            # It reads worst on an empty register, where the two figures above are both
            # zero and a board slide says the metrics programme is healthy when what it
            # means is that nobody has recorded a metric. That is the same failure
            # `nist-csf` suppresses its coverage figure to avoid, and it went unseen here
            # because every fixture in this suite is populated.
            #
            # A population takes no sev, per the note in `_exceptions_headline`.
            ("metrics tracked", (a.get("counts") or {}).get("metrics", len(by_id)))]


def _exceptions_headline(a):
    att = a.get("attention") or {}
    overdue = att.get("overdue") or []
    # Overdue is a lapsed clock the producer already declared -- a real
    # threshold, crossed -- so it is legitimately critical. The count of items
    # carried is a population and takes no sev.
    return [("acceptances and exceptions carried", (a.get("counts") or {}).get("active")),
            ("overdue for re-validation", len(overdue),
             "critical" if overdue else None)]


def _vendor_headline(a):
    counts = a.get("counts") or {}
    by = counts.get("byCriticality") or {}
    untraced = int(by.get("untraced", 0)) + int(by.get("unclassified", 0))
    # Deliberately NOT a share, a coverage percentage or any single figure standing for the
    # third-party estate. This register refuses to score a vendor, and a pack that derived
    # one from its counts would put the number back that the skill exists without.
    #
    # "tracked", not a bare noun. `_popcheck.py` holds the rule — a count needs the population
    # it was drawn from — and "2 whose criticality is untraced" says nothing until the page
    # also says out of how many. This shipped without it for the same reason the renderer
    # crash did: no eval assembled this section from the specimen, because the specimen had
    # no vendor section to assemble.
    return [("third-party arrangements tracked", counts.get("live")),
            # Untraced is a real, crossed threshold in this register's terms: nobody can say
            # what these arrangements hold up. That is a question, and questions about
            # dependencies are what a board is for.
            ("whose criticality is untraced or unassigned", untraced,
             "critical" if untraced else None)]


def _vendor_figures(a):
    """Live arrangements by criticality — a measure, and deliberately never a band-mix.

    `bar`, not `band-mix`, and the distinction is the whole argument. A band-mix earns RAG
    colour because the producer declared its bands *as severities*; criticality is a declared
    scale of how much depends on an arrangement, and this register refuses to rate a vendor.
    Painting the segments red-through-green would put the vendor score back on the page
    through the chart, which is precisely the number the skill exists without.

    Ordered by the scale the producer declares, never alphabetically — a scale sorted into
    `critical, important, routine` reads as ranked when it is not, and `vendor_register.py`
    raises rather than rank `untraced`. `untraced` (the walk ran and could not finish) and
    `unclassified` (it has not run) are states rather than members of the scale, so they are
    drawn after it and never sorted into it.
    """
    by = (a.get("counts") or {}).get("byCriticality") or {}
    if not by:
        return []
    on_scale = [lvl for lvl in (a.get("scale") or []) if lvl in by]
    off_scale = [lvl for lvl in sorted(by) if lvl not in on_scale]
    series = [{"label": _scale_label(lvl), "value": int(by[lvl])}
              for lvl in on_scale + off_scale]
    return [{"kind": "bar", "title": "Third-party arrangements by criticality",
             "series": series, "source": "counts.byCriticality",
             # No sev on any segment, for the reason above. The note says why the last two
             # sit apart rather than leaving a reader to assume they are the bottom of the
             # scale — which is the exact misreading `untraced` was designed to prevent.
             "note": "Live arrangements only. Criticality is a declared scale, not a rating; "
                     "no arrangement is scored. Untraced and unclassified are states rather "
                     "than levels on that scale and are never ordered into it."}]


def _vendor_escalations(a):
    return list(a.get("escalations") or [])


def _ai_headline(a):
    counts = a.get("counts") or {}
    unsanctioned = int(counts.get("unsanctioned", 0))
    uncontrolled = int(a.get("uncontrolledClasses", 0))
    # Deliberately NOT a coverage percentage, a maturity figure or any single number
    # standing for the AI estate. That register refuses to score a deployment, and a pack
    # deriving one from its counts would put back the number the skill exists without.
    #
    # `uncontrolledClasses` takes NO severity, and that is the interesting omission. It is a
    # count of attack classes with nothing recorded against them — real, and worth seeing —
    # but marking it critical would imply the opposite state is finished, and there is no
    # finished state for an attack class. The severity goes on the thing that genuinely is a
    # crossed threshold: something in production that nobody sanctioned.
    # "tracked" for the same reason as `vendor` above: the population the other two counts
    # are drawn from has to be on the page beside them.
    return [("AI deployments tracked", counts.get("live")),
            ("attack classes with no control recorded", uncontrolled),
            ("running on systems nobody sanctioned", unsanctioned,
             "critical" if unsanctioned else None)]


def _ai_figures(a):
    """Live deployments by declared autonomy — informs, recommends, decides, acts.

    `bar` for the same reason as `_vendor_figures`: autonomy is an ordered scale, not a
    severity, and `acts` is not a red band. What a deployment is allowed to do on its own is
    the single most useful thing a board can be shown about an AI estate, and it is a fact
    about the deployment rather than a judgement about it.

    Empty levels are drawn, unlike the incident mix, and the difference is deliberate. There
    the empty bands were noise; here a zero is the answer to the question the board is
    actually asking. `acts: 0` and `acts` missing from the chart are very different
    statements, and only one of them is true.

    The producer emits the scale in `AUTONOMY` order, which is the order it is drawn in — a
    scale reordered by size stops being a scale.
    """
    by = (a.get("counts") or {}).get("byAutonomy") or {}
    # Nothing declared anywhere: no shape to draw, and four zero bars would imply an estate
    # was assessed for autonomy when none of it was.
    if not any(by.values()):
        return []
    series = [{"label": _scale_label(level), "value": int(n)} for level, n in by.items()]
    return [{"kind": "bar", "title": "AI deployments by autonomy",
             "series": series, "source": "counts.byAutonomy",
             # Which population is being split, stated on the figure — the rule
             # `_exceptions_figures` sets out. A deployment whose autonomy nobody declared is
             # counted by no level here, so this mix can legitimately total less than the
             # `AI deployments tracked` headline beside it, and a reader is told that rather
             # than left to find it with arithmetic.
             "note": "Live deployments only. Autonomy is what a deployment is permitted to do "
                     "without a person, not a severity. A deployment with no autonomy "
                     "declared appears at no level here."}]


def _ai_escalations(a):
    return list(a.get("escalations") or [])


def _incident_headline(a):
    att = a.get("attention") or {}
    due = att.get("due") or []
    # An open reporting window is a declared statutory clock, not a judgement
    # about the incident. It is high rather than critical: the window being open
    # is the state to act on; missing it would be the breach.
    return [("incidents in the period", (a.get("counts") or {}).get("incidents")),
            ("reporting windows open", len(due), "high" if due else None)]


PRODUCERS = {
    "posture": {"skill": "nist-csf", "script": "scripts/profile_analysis.py",
                "argv": ["analyze", "{store}", "--today", "{asOf}"],
                "context": True,
                "headline": _posture_headline, "figures": _posture_figures,
                "conflicts": _posture_conflicts},
    # `--today` matters here and did not before. The escalation triggers that depend on a
    # date — a lapsed acceptance, a long dwell over appetite — are skipped rather than guessed
    # when the producer is given no reference date, so a pack assembled without it would
    # report fewer escalations than the same register reports on the same day. One number,
    # one answer: the pack dates the producer exactly as it dates every other section.
    "risk": {"skill": "risk-register", "script": "scripts/score_register.py",
             "argv": ["score", "{store}", "--json", "--today", "{asOf}"],
             "context": True,
             "headline": _risk_headline, "figures": _risk_figures,
             "escalations": _risk_escalations},
    "metrics": {"skill": "metrics-register", "script": "scripts/metrics_analysis.py",
                "argv": ["analyze", "{store}", "--today", "{asOf}"],
                "context": True,
                "headline": _metrics_headline, "figures": _metrics_figures,
                "escalations": _metrics_escalations},
    "exceptions": {"skill": "exceptions-register", "script": "scripts/exceptions_register.py",
                   "argv": ["analyze", "{store}", "--today", "{asOf}"],
                   "context": True,
                   "headline": _exceptions_headline, "figures": _exceptions_figures,
                   "escalations": _exceptions_escalations},
    # `context: True` says this producer accepts `--context`. Declared per adapter and
    # never assumed: passing the flag to a producer that does not take it makes its
    # analyze exit 2, and the whole section would drop off the pack with a note about an
    # unrecognised argument — strictly worse than not narrowing at all.
    "vendor": {"skill": "vendor-register", "script": "scripts/vendor_register.py",
               "argv": ["analyze", "{store}", "--today", "{asOf}", "--json"],
               # Reads a profile: the criticality walk traces into the crown jewels the
               # payload carries, and with no profile every arrangement derives `untraced`.
               "context": True,
               "headline": _vendor_headline, "figures": _vendor_figures,
               "escalations": _vendor_escalations},
    "ai": {"skill": "ai-register", "script": "scripts/ai_register.py",
           "argv": ["analyze", "{store}", "--today", "{asOf}", "--json"],
           # Reads a profile: the criticality walk traces into the crown jewels the payload
           # carries, and the batteries narrow on its flags. With no profile every
           # deployment derives `untraced`, which is loud and correct.
           "context": True,
           "headline": _ai_headline, "figures": _ai_figures,
           "escalations": _ai_escalations},
    "incident": {"skill": "incident-materiality", "script": "scripts/incident_analysis.py",
                 "argv": ["analyze", "{store}", "--today", "{asOf}",
                          "--now", "{asOf}T00:00:00+00:00"],
                 "context": True,
                 "headline": _incident_headline, "figures": _incident_figures,
                 "escalations": _incident_escalations,
                 "conflicts": _incident_conflicts},
}


def default_skills_root() -> str:
    """`skills/`, two levels up from this file. Overridable per manifest."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def export_context(biz_path: str, skills_root: str):
    """Turn a `.biz` into the CAC-AP-1 payload its consumers read. Returns (path, reason).

    Run as a subprocess, exactly like every other producer here. `business-context` owns the
    narrowing decision and this assembler must not re-derive it — §2.6 forbids the import
    and the contract reference is explicit that §2.2 lives in one place. So the pack asks
    that skill for its answer rather than reading the flags itself.

    Never fatal, on the same reasoning as `run_producer`: a profile that cannot be exported
    is reported on the provenance page and the pack assembles un-narrowed, which is the
    full question set and the safe direction.

    A file already holding a payload is passed through. A pack committed next to an
    exported payload should not need the producing skill installed to build.
    """
    import subprocess
    try:
        with open(biz_path, encoding="utf-8") as fh:
            head = json.load(fh)
    except (OSError, ValueError) as exc:
        return None, f"the applicability profile could not be read: {exc}"
    if head.get("contractVersion") == "CAC-AP-1":
        return biz_path, None

    script = os.path.join(skills_root, "business-context", "scripts", "business_context.py")
    if not os.path.exists(script):
        return None, ("business-context is not present, so the applicability profile was "
                      "not applied and every producer asked its full question set")
    try:
        proc = subprocess.run([sys.executable, script, "export", biz_path],
                              capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"the applicability profile could not be exported: {exc}"
    if proc.returncode != 0:
        first = (proc.stderr or proc.stdout or "").strip().splitlines()
        return None, ("the applicability profile was refused by business-context"
                      + (f": {first[0]}" if first else ""))
    fd, tmp = tempfile.mkstemp(suffix=".cac-ap-1.json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(proc.stdout)
    return tmp, None


def run_producer(name: str, store: str, as_of: str, skills_root: str, context=None):
    """Run one producer's own analysis and return its JSON, or (None, reason).

    Never fatal. A store that cannot be read, a producer that errors, a version of a
    sibling skill that is not installed — each is reported on the provenance page and the
    pack assembles without that headline. A pack that refuses to build because one optional
    rollup failed would be trading a complete deliverable for a number.
    """
    import subprocess
    spec = PRODUCERS.get(name)
    if spec is None:
        return None, f"no producer adapter for section {name!r}"
    script = os.path.join(skills_root, spec["skill"], spec["script"])
    if not os.path.exists(script):
        return None, f"{spec['skill']} is not present at {script}"
    argv = [sys.executable, script] + [
        a.replace("{store}", store).replace("{asOf}", as_of) for a in spec["argv"]]
    # Only where the adapter declares it. See the note on the incident entry.
    if context and spec.get("context"):
        argv += ["--context", context]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"{spec['skill']} analysis could not be run: {exc}"
    if proc.returncode != 0:
        first = (proc.stderr or proc.stdout or "").strip().splitlines()
        return None, (f"{spec['skill']} analysis exited {proc.returncode}"
                      + (f": {first[0]}" if first else ""))
    try:
        return json.loads(proc.stdout), None
    except json.JSONDecodeError as exc:
        return None, f"{spec['skill']} analysis did not return JSON: {exc.msg}"


def sections_names(sections) -> list:
    return [s.get("section") for s in sections]


def headline_counts(manifest: dict, sections: list, skills_root: str) -> dict:
    """Cross-section headline figures and chartable series, each read from its producer.

    One pass over the producers, not two. Each analysis is expensive enough — it is a
    subprocess running another skill's engine — that running it twice to collect two kinds
    of number from it would double the cost of a pack to no purpose, and would open the
    possibility of the two passes seeing different output.
    """
    figures, charts, escalations, unavailable = [], [], [], []
    conflicts = []
    citable, over_appetite = set(), []
    stores = {e["section"]: e.get("storePath") for e in manifest["sections"]}

    # The applicability profile, exported once for the whole pass. Once, because the
    # payload is what every consumer reads and two exports of one file could not disagree
    # about anything worth the second subprocess — the same reasoning as the single pass
    # over the producers above.
    context, context_tmp = None, None
    profile_version = ""
    if manifest.get("contextPath"):
        context, reason = export_context(manifest["contextPath"], skills_root)
        if reason:
            unavailable.append(reason)
        elif context:
            context_tmp = context if context != manifest["contextPath"] else None
            try:
                with open(context, encoding="utf-8") as fh:
                    profile_version = str(json.load(fh).get("profileVersion") or "")
            except (OSError, ValueError):
                profile_version = ""
            # Which producers could actually use it. A profile that narrowed nothing
            # because no producer reads one yet is a fact about this pack, not a silent
            # no-op: a reader who supplied a profile is entitled to know it did nothing.
            takers = sorted(n for n in sections_names(sections)
                            if (PRODUCERS.get(n) or {}).get("context"))
            deaf = sorted(n for n in sections_names(sections)
                          if not (PRODUCERS.get(n) or {}).get("context"))
            if not takers:
                unavailable.append(
                    "an applicability profile was supplied and no section in this pack "
                    "reads one yet, so nothing was narrowed")
            elif deaf:
                unavailable.append(
                    # Pluralised, because this list SHRINKS as producers implement the
                    # contract. It read "posture do not read one yet" the day only one was
                    # left — a broken sentence on the page whose whole job is to be trusted.
                    "the applicability profile narrowed %s; %s %s not read one yet and "
                    "asked %s full question set"
                    % (", ".join(takers), ", ".join(deaf),
                       "does" if len(deaf) == 1 else "do",
                       "its" if len(deaf) == 1 else "their"))
            else:
                # The list emptied. Every section reads a profile now, and the branch above
                # stopped firing — which removed the note ENTIRELY, so a pack assembled
                # against a profile said nothing at all about having been narrowed. The
                # milestone silently deleted the record of itself.
                unavailable.append(
                    "the applicability profile narrowed every section in this pack (%s); "
                    "none asked a question the profile had ruled out"
                    % ", ".join(takers))

    for section in sections:
        name = section["section"]
        store = stores.get(name)
        if not store:
            unavailable.append(f"the {name!r} section declares no store, so its headline "
                               f"figures were not read")
            continue
        analysis, reason = run_producer(name, store, manifest["asOf"], skills_root,
                                        context)
        if analysis is None:
            unavailable.append(reason)
            continue

        # BL-294: what a short-report plan item may cite. Read from the producer's own
        # records; nothing is computed, and only the identifiers travel.
        citable.update(_citable_ids(name, analysis))
        if name == "risk":
            over_appetite = [r["id"] for r in analysis.get("risks") or []
                             if r.get("overAppetite") and r.get("id")]

        for esc in PRODUCERS[name].get("escalations", lambda _a: [])(analysis):
            # A record missing a contract key cannot be rendered without the renderer
            # inventing the gap, so it is reported rather than drawn. This is not the lapse
            # rule in reverse: §1.2 forbids dropping a *lapsed* item, and a malformed record
            # is a producer defect, which the provenance page exists to name.
            missing = [k for k in ESCALATION_KEYS if k not in esc]
            if missing:
                unavailable.append(
                    f"an escalation from {name!r} is missing {', '.join(missing)} and was not "
                    f"carried; the producer emitted a record the CAC-EL-1 shape does not allow")
                continue
            row = dict(esc)
            row["section"] = name
            escalations.append(row)

        for conflict in PRODUCERS[name].get("conflicts", lambda _a: [])(analysis):
            # Same rule as an escalation missing a contract key: reported rather than drawn,
            # because a renderer cannot show a conflict whose sentence is absent without
            # writing one. The difference is that here the report itself carries the alarm —
            # a conflict this pack could not render is still a disagreement about a legal
            # perimeter, so the note says so rather than filing it as a producer defect.
            missing = [k for k in CONFLICT_KEYS if not conflict.get(k)]
            if missing:
                unavailable.append(
                    f"an applicability conflict from {name!r} is missing "
                    f"{', '.join(missing)} and could not be rendered; the profile and this "
                    f"section's records disagree and the disagreement is NOT described below")
                continue
            conflicts.append(dict(conflict, section=name))

        drawn = PRODUCERS[name].get("figures", lambda _a: [])(analysis)
        if name == "metrics" and len(drawn) > MAX_METRIC_BULLETS:
            unavailable.append(
                f"{len(drawn) - MAX_METRIC_BULLETS} of {len(drawn)} metrics are not drawn "
                f"on the metrics page; a board pack shows the first {MAX_METRIC_BULLETS}. "
                f"All of them remain in the metrics section.")
            drawn = drawn[:MAX_METRIC_BULLETS]
        for fig in drawn:
            breach = _figure_contract_breach(fig)
            if breach:
                unavailable.append(
                    f"a figure from {name!r} does not meet the chart contract — {breach} — "
                    f"so it is not drawn. The numbers in that section are unaffected; the "
                    f"chart that would have shown their shape is missing.")
                continue
            fig["section"] = name
            charts.append(fig)

        for row in PRODUCERS[name]["headline"](analysis):
            # A headline row is (label, value) or (label, value, sev). The third
            # element is optional so a producer that declares no band for a
            # figure says so by omission rather than by passing a placeholder
            # that a renderer would then have to recognise.
            label, value = row[0], row[1]
            sev = row[2] if len(row) > 2 else None
            if value is None:
                continue
            figure = {"section": name, "label": label, "value": value}
            # Absent, not null: a figure with no declared band carries no `sev`
            # key at all, so `"sev" in figure` is the whole test a renderer needs
            # and there is no second way to spell "nothing declared".
            if sev is not None:
                figure["sev"] = sev
            figures.append(figure)
    # One order across every producer, so a board reads the worst thing on the page first
    # regardless of which skill raised it — which is the point of aggregating them at all.
    # Severity first, then the section order the audience already fixed, then the subject, so
    # two runs over one pack list them identically.
    # SEV_ORDER runs good -> critical, so a higher index is worse and the sort negates it.
    # An unrecognised severity gets -1, which negates to 1 and lands it after every known
    # band — visible at the bottom rather than silently first.
    worst_first = {s: i for i, s in enumerate(SEV_ORDER)}
    section_rank = {s["section"]: i for i, s in enumerate(sections)}
    escalations.sort(key=lambda e: (-worst_first.get(e["severity"], -1),
                                    section_rank.get(e["section"], 99), e["subjectRef"]))
    # The narrowing note above says the profile narrowed a section. On its own that reads as
    # the profile having done its job, which is exactly wrong when the profile and the
    # records disagree — so the disagreement is stated in the same place, in the terms a
    # reader needs to act on it, and it is stated FIRST because it outranks the accounting
    # of which sections read a profile.
    if conflicts:
        for c in conflicts:
            c["headline"] = conflict_headline(c)
        clauses = sorted({c["headline"] for c in conflicts})
        n = len(conflicts)
        clocked = any(c.get("regime") for c in conflicts)
        unavailable.insert(0, (
            "the applicability profile and this pack's own records DISAGREE (%d conflict%s): "
            "%s. %sResolve this in the profile or in the records before this pack is relied on."
            % (n, "" if n == 1 else "s", "; ".join(clauses),
               "The clocks were computed anyway and the sections below still describe them. "
               if clocked else "")))
    if context_tmp:
        try:
            os.unlink(context_tmp)
        except OSError:
            pass
    citable.update(e.get("subjectRef") for e in escalations if e.get("subjectRef"))
    return {"figures": figures, "charts": charts, "escalations": escalations,
            "conflicts": conflicts,
            "unavailable": unavailable, "profileVersion": profile_version,
            "citable": sorted(citable), "overAppetite": over_appetite}


def assemble(manifest: dict, skills_root: str = None, with_stores: bool = True) -> dict:
    """The content model. Everything in it was read; nothing in it was computed."""
    skills_root = skills_root or manifest.get("skillsRoot") or default_skills_root()
    # Before the producers run. A pack that will be refused for describing four companies
    # should not first spend four subprocesses computing their figures, and a reader who
    # made a manifest mistake should hear about it immediately rather than after the slow part.
    consolidation_notes = check_one_organisation(manifest)
    validated = validate_pack(manifest)
    ordered = order_sections(validated["sections"], manifest["audience"])

    through_line = None
    if manifest.get("throughLinePath"):
        raw = _read_json(manifest["throughLinePath"], "through-line sidecar")
        through_line = validate_through_line(raw, manifest["throughLinePath"])

    decisions = consolidate_decisions(ordered, through_line)

    rollup = ({"figures": [], "charts": [], "escalations": [], "conflicts": [],
               "unavailable": ["store-backed rollups were not requested"],
               "profileVersion": ""}
              if not with_stores
              else headline_counts(manifest, ordered, skills_root))

    # Checked against the profile version this pack actually used, which is only known once
    # the rollup has run — a sidecar written under last quarter's perimeter is not stale
    # against a pack that used the same one.
    bindings = check_sidecar_bindings(manifest, rollup.get("profileVersion") or "")
    warnings = (list(bindings["warnings"]) + list(validated["warnings"])
                + possible_duplicate_asks(decisions)
                + crowded_board_agenda(decisions)
                + possible_duplicate_escalations(rollup.get("escalations") or []))
    # A consolidated pack must never look like a single-entity one. The declaration that
    # allowed it through is carried onto the page, so a reader can see that the scope was
    # widened deliberately and by whom.
    missing = (list(consolidation_notes) + list(validated["missing"])
               + list(rollup["unavailable"]) + list(bindings["notes"]))
    if through_line is None:
        missing.append("no through-line sidecar was supplied; the pack opens on a "
                       "placeholder rather than a synthesis")
    declared = [e["section"] for e in manifest["sections"]]
    # `incident` is the ONLY exemption, and it is exempt because a quarter with no incident is
    # a normal quarter — its own warning below says so.
    #
    # `vendor` is deliberately NOT exempt, and this is a decision rather than an oversight.
    # Adding it in v0.39.0 meant a pack with no vendor sidecar gained this line, which broke a
    # byte-identity check the implementation plan had listed. Exempting it would have restored
    # that check by making an entire board section silently absent — a reader could not then
    # tell "third parties were considered and there are none" from "nobody asked", which is the
    # CAC-AP-1 §2.2 failure wearing different clothes. Third-party risk is a board section in
    # its own right, so its absence reads exactly like a missing `risk` or `posture` section.
    #
    # `ai` takes the same answer, added in v0.41.0, and the reasoning transfers exactly. It
    # is arguably stronger there: most AI in a firm arrived without a procurement decision, so
    # "we looked and there is none" is a genuinely useful thing for a board to be told, and it
    # is indistinguishable from silence unless the pack says which.
    #
    # Pinned by an assembly check, so the decision cannot be undone by someone tidying up.
    for name in SECTION_ORDER[manifest["audience"]]:
        if name not in declared and name != "incident":
            missing.append(f"the {name!r} section is not in this pack")
    if "incident" not in declared:
        warnings.append("no incident section: none occurred in this period, or none was "
                        "declared. Absence is normal and is recorded rather than left silent.")

    doc = {
        "client": manifest.get("client") or "",
        "period": manifest.get("period") or "",
        "audience": manifest["audience"],
        "asOf": manifest["asOf"],
        # {} means CAC. Carried in the model rather than re-read by the renderers, so the
        # HTML and the deck cannot end up branded differently from one another.
        "brand": manifest.get("brand") or {},
        "throughLine": through_line,
        "sections": ordered,
        "decisions": decisions,
        "headlines": rollup["figures"],
        # The chartable series behind the sections. Separate from `headlines` because they
        # answer different questions: a headline is the one number a director remembers,
        # a chart is the shape behind it. A renderer that has no way to draw marks can
        # ignore this key entirely and lose nothing it was previously showing.
        "charts": rollup.get("charts") or [],
        # What the producers raised on their own, in one list across every section — the
        # aggregation no single skill can do, which is the reason this one exists. Separate
        # from `decisions` on purpose: a decision is board prose from
        # ciso-board-translation, and an escalation is a fact a producer derived. Merging
        # them would put a machine-written sentence in the one place this pack promises
        # every sentence came from a human translator.
        "escalations": rollup.get("escalations") or [],
        "provenance": {
            "manifest": manifest.get("manifestPath"),
            "sectionOrder": [s["section"] for s in ordered],
            "sectionDates": validated["sectionDates"],
            "sources": [{"section": e["section"], "translations": e.get("translations"),
                         "store": e.get("store")} for e in manifest["sections"]],
            "warnings": warnings,
            "missing": missing,
        },
    }
    # CAC-AP-1 §2.5, and additive exactly as `--context` is in every consumer: the key
    # appears only when a profile was actually applied. A pack built without one produces
    # the model it always did, which is how a renderer tells "not narrowed" from
    # "narrowed by something" without an empty string standing for both.
    if rollup.get("profileVersion"):
        doc["profileVersion"] = rollup["profileVersion"]
    # Additive on the same rule, and for a sharper reason than symmetry: a pack with no
    # conflicts must not carry an empty list that a renderer could draw an empty "no
    # disagreements" panel from. Absent means the question does not arise; present means it
    # does and here it is. A renderer that ignores the key loses nothing it used to show.
    if rollup.get("conflicts"):
        doc["contextConflicts"] = rollup["conflicts"]
    # BL-294. The short report's inputs, present only when the manifest asks for one, on the
    # same additive rule: a pack without `mode` is the model it always was.
    if manifest.get("mode"):
        certs, cert_ids, cert_notes = (certification_readiness(manifest, skills_root)
                                       if with_stores else ([], set(), []))
        plan = None
        if manifest.get("planPath"):
            plan = _read_json(manifest["planPath"], "plan sidecar")
        doc["brief"] = {
            "mode": manifest["mode"],
            "certifications": certs,
            "citable": sorted(set(rollup.get("citable") or []) | cert_ids),
            "overAppetite": rollup.get("overAppetite") or [],
            "plan": plan,
            "notes": cert_notes,
        }
    return doc


def validate_through_line(raw: dict, path: str) -> dict:
    """The pack sidecar: an ordinary section-contract document with `section: "pack"`.

    It is the one section name no producer emits, because the assembler is its producer.
    """
    if not isinstance(raw, dict):
        raise Refusal(f"{path} must contain a JSON object, got {type(raw).__name__}")
    version = raw.get("contractVersion", CONTRACT_VERSION)
    if version != CONTRACT_VERSION:
        raise Refusal(f"{path} declares contractVersion {version!r}; this assembler "
                      f"implements {CONTRACT_VERSION}")
    declared = raw.get("section")
    if declared is not None and declared != PACK_SECTION:
        raise Refusal(f"{path} is a {declared!r} section; the through-line sidecar must be "
                      f"{PACK_SECTION!r}. A section sidecar is not a through-line — the "
                      f"through-line reconciles the sections and cannot be one of them.")
    if not raw.get("executiveSummary"):
        raise Refusal(f"{path} carries no executiveSummary, which is the only thing a "
                      f"through-line is. Compose it with ciso-board-translation.")
    return {"executiveSummary": raw["executiveSummary"],
            "decisions": list(raw.get("decisions") or []),
            "asOf": raw.get("asOf") or None,
            "path": path}


def compose_brief(pack: dict) -> dict:
    """The input `ciso-board-translation` needs to write the through-line.

    The assembler's half of the bargain is to supply the material and none of the words. It
    hands over each section's own summary, the figures each producer computed, and the asks
    already on the table — then consumes whatever comes back. Nothing here drafts a sentence,
    because one voice across every pack is the whole reason the composition exists.
    """
    audience_note = {
        "board": ("The board reads for direction and decisions. Lead with what changed and "
                  "where it is going, then the decision."),
        "audit-committee": ("The audit committee reads for controls, exceptions and "
                            "incidents. Lead with what was accepted, what deviated, and what "
                            "happened."),
    }[pack["audience"]]
    return {
        "task": "Compose the through-line for this board pack.",
        "audience": pack["audience"],
        "audienceNote": audience_note,
        "client": pack["client"],
        "period": pack["period"],
        "asOf": pack["asOf"],
        "sections": [
            {"section": s["section"],
             "title": SECTION_TITLE.get(s["section"], s["section"]),
             "executiveSummary": s["executiveSummary"],
             "itemCount": s["itemCount"],
             "asOf": s["asOf"],
             "decisions": s["decisions"]}
            for s in pack["sections"]],
        "headlines": pack["headlines"],
        "crossSectionNotes": pack["provenance"]["warnings"] + pack["provenance"]["missing"],
        "instructions": [
            "Write ONE paragraph that reconciles these sections into a single story with a "
            "direction. Not a summary of summaries — name the thread that runs through more "
            "than one section.",
            "Carry a direction, not just a state. 'Improving, with one exception' is a "
            "through-line; 'here is our posture' is a table of contents.",
            "Use only figures that appear in `headlines` or in a section's own summary. Do "
            "not compute a new number.",
            "Add cross-cutting asks to `decisions` only if they are not already asked by a "
            "section; per-section asks are consolidated separately.",
            "Mark each ask's altitude: {\"text\": \"...\", \"altitude\": \"board\"} for "
            "something a board must decide, \"management\" for something management should "
            "just do. Omit `altitude` if you genuinely cannot tell — an unmarked ask stays "
            "in front of the board, which is the safe way to be wrong. Do not guess it from "
            "the wording.",
            "Return a section-contract document: "
            '{"section": "pack", "contractVersion": 1, "executiveSummary": "...", '
            '"decisions": [...], "asOf": "%s"}' % pack["asOf"],
        ],
    }


# --- CLI ----------------------------------------------------------------------

def _cmd_compose_brief(args):
    manifest = load_manifest(args.manifest)
    pack = assemble(manifest, with_stores=not args.no_stores)
    brief = compose_brief(pack)
    text = json.dumps(brief, indent=2, ensure_ascii=False)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(f"wrote {args.out}")
        print("  Hand this to the ciso-board-translation skill. Save what it returns as the "
              "manifest's throughLine sidecar.", file=sys.stderr)
    else:
        print(text)
    return 0


def _load_with_brand(args) -> dict:
    """The manifest, with `--brand FILE` overriding any block inside it.

    `--brand` resolves against the working directory, not the manifest: it is a flag someone
    typed just now, and a flag that silently resolved somewhere else would be the surprise.
    Manifest paths resolve against the manifest for the opposite reason.
    """
    manifest = load_manifest(args.manifest)
    if getattr(args, "brand", None):
        manifest["brand"] = resolve_brand(args.brand, os.getcwd())
    return manifest


def _cmd_assemble(args):
    manifest = _load_with_brand(args)
    pack = assemble(manifest, with_stores=not args.no_stores)
    text = json.dumps(pack, indent=2, ensure_ascii=False)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(f"wrote {args.out}")
    else:
        print(text)
    order = " → ".join(pack["provenance"]["sectionOrder"])
    print(f"  {len(pack['sections'])} sections ({order})", file=sys.stderr)
    print(f"  {len(pack['decisions'])} decisions after consolidation", file=sys.stderr)
    print(f"  {len(pack['headlines'])} headline figures read from the producers",
          file=sys.stderr)
    for note in pack["provenance"]["missing"] + pack["provenance"]["warnings"]:
        print(f"  note: {note}", file=sys.stderr)
    return 0


def _cmd_validate(args):
    manifest = _load_with_brand(args)
    result = validate_pack(manifest)
    brand_note = ("CAC" if not manifest.get("brand")
                  else "client override (%s)" % ", ".join(sorted(manifest["brand"])))
    print(f"{os.path.basename(args.manifest)}: {len(result['sections'])} sections, "
          f"audience {manifest['audience']}, as at {manifest['asOf']}, brand {brand_note}")
    for s in result["sections"]:
        print(f"  {s['section']:<11} {s['itemCount']:>3} items · "
              f"{len(s['decisions'])} decisions · "
              f"{'summary' if s['executiveSummary'] else 'NO SUMMARY'}")
    for w in result["warnings"] + result["missing"]:
        print(f"  warning: {w}", file=sys.stderr)
    print(f"valid — {len(result['warnings']) + len(result['missing'])} warnings")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="assemble_pack.py",
                                description=__doc__.split("\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd")

    brand_help = ("a client brand block, overriding any in the manifest. Chrome and the "
                  "measure colour only — RAG is fixed, and a palette that misses the "
                  "contrast floors is refused rather than applied")

    sp = sub.add_parser("validate", help="check a manifest and its sections against the contract")
    sp.add_argument("manifest")
    sp.add_argument("--brand", default=None, help=brand_help)
    sp.set_defaults(fn=_cmd_validate)

    sp = sub.add_parser("compose-brief",
                        help="emit the input ciso-board-translation needs for the through-line")
    sp.add_argument("manifest")
    sp.add_argument("--out", default=None)
    sp.add_argument("--no-stores", action="store_true")
    sp.set_defaults(fn=_cmd_compose_brief)

    sp = sub.add_parser("assemble", help="build the pack content model")
    sp.add_argument("manifest")
    sp.add_argument("--out", default=None)
    sp.add_argument("--no-stores", action="store_true",
                    help="skip the store-backed headline figures; sections and decisions "
                         "still assemble")
    sp.add_argument("--brand", default=None, help=brand_help)
    sp.set_defaults(fn=_cmd_assemble)

    sp = sub.add_parser("self-test")
    sp.set_defaults(fn=lambda a: _cmd_self_test(a))
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not getattr(args, "fn", None):
        build_parser().print_help()
        return 2
    try:
        return args.fn(args)
    except Refusal as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


# --- Self-test ----------------------------------------------------------------

def _cmd_self_test(_args):
    import shutil
    import tempfile as _tf
    checks = [0]
    fails = []

    def ok(cond, label):
        checks[0] += 1
        if not cond: fails.append(label)

    def eq(actual, expected, label):
        checks[0] += 1
        if actual != expected: fails.append(f"{label}: expected {expected!r}, got {actual!r}")

    def refuses(fn, label, needle=""):
        checks[0] += 1
        try:
            fn()
        except Refusal as exc:
            if needle and needle not in str(exc):
                fails.append(f"{label}: refused, but not for the stated reason: {exc}")
            return
        fails.append(f"{label}: did not refuse")

    work = _tf.mkdtemp()
    try:
        def write(name, obj):
            path = os.path.join(work, name)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(obj, fh)
            return path

        good_risk = {"section": "risk", "contractVersion": 1, "asOf": "2026-07-31",
                     "executiveSummary": "Risk is concentrated in third parties.",
                     "risks": {"R-001": "a sentence"}, "themes": {"third-party": "a theme"},
                     "decisions": ["Fund the vendor review."]}
        write("risk.board.json", good_risk)

        # --- the contract, section by section ---------------------------------
        r = validate_section("risk", good_risk, "risk.board.json")
        eq(r["itemCount"], 2, "both risk item maps are counted")
        eq([d["text"] for d in r["decisions"]], ["Fund the vendor review."],
           "decisions carry through")
        eq(r["decisions"][0]["altitude"], None,
           "a bare string is unclassified, NOT assumed to be a board decision")
        eq(r["warnings"], [], "a complete section warns about nothing")

        # --- decision altitude -------------------------------------------------
        # Declared by the producer, never inferred. A wrong guess here either wastes a
        # board's time or quietly buries a decision nobody then takes.
        d = normalise_decisions(
            [{"text": "Name a control owner.", "altitude": "management"},
             {"text": "Fund segmentation.", "altitude": "board"},
             "Decide the programme's shape."], "s.json")
        eq([x["altitude"] for x in d], ["management", "board", None],
           "both shapes read, and an unmarked ask stays unmarked")
        eq(d[0]["text"], "Name a control owner.", "the object form keeps its text")
        refuses(lambda: normalise_decisions([{"text": "x", "altitude": "committee"}], "s.json"),
                "an unrecognised altitude is refused, not defaulted — defaulting it would "
                "silently re-file somebody's board decision", "altitude")
        refuses(lambda: normalise_decisions([{"altitude": "board"}], "s.json"),
                "a decision object with no text is refused", "text")
        refuses(lambda: normalise_decisions([42], "s.json"),
                "a decision that is neither shape is refused", "neither a string nor an object")
        # Producers disagreeing on one identically-worded ask resolves upward.
        up = consolidate_decisions([
            {"section": "risk", "itemCount": 0,
             "decisions": normalise_decisions(
                 [{"text": "Fund it.", "altitude": "management"}], "a.json")},
            {"section": "metrics", "itemCount": 0,
             "decisions": normalise_decisions(
                 [{"text": "Fund it.", "altitude": "board"}], "b.json")}])
        eq(len(up), 1, "the identical ask still merges")
        eq(up[0]["altitude"], "board",
           "and resolves to the higher altitude — a board never seeing a decision is the "
           "failure that cannot be recovered from")

        # THE dangerous shape. It parses, so without this check the pack assembles and every
        # narrative is silently a placeholder while the deck looks finished.
        refuses(lambda: validate_section("risk", {"R-001": "a flat map"}, "flat.json"),
                "a flat per-item map is refused", "flat")
        # The boundary that moved when a legitimately empty section was first refused as a
        # flat map: envelope keys are excluded from the test, but a flat map that also
        # declares its section is still a flat map.
        refuses(lambda: validate_section("risk", {"section": "risk", "R-001": "flat"},
                                         "flat2.json"),
                "a flat map that also declares its section is still refused", "flat")
        eq(validate_section("metrics", {"section": "metrics"}, "e.json")["itemCount"], 0,
           "but a legitimately empty section is not a flat map")
        eq(validate_section("risk", dict(good_risk, generatedBy="ciso-board-translation"),
                            "pt.json")["itemCount"], 2,
           "and a passthrough string key is ignored, as the contract says")
        refuses(lambda: validate_section("risk", dict(good_risk, contractVersion=2), "v2.json"),
                "an unknown contractVersion is refused, not best-efforted", "contractVersion")
        refuses(lambda: validate_section("risk", dict(good_risk, section="metrics"), "x.json"),
                "a sidecar for the wrong section is refused", "metrics")
        refuses(lambda: validate_section("risk", dict(good_risk, gaps={"ID.RA-01": "x"}),
                                         "x.json"),
                "an item key from another section is refused", "not a key of the")
        refuses(lambda: validate_section("risk", dict(good_risk, asOf="2026-7-31"), "x.json"),
                "an unpadded asOf is refused", "canonical zero-padded")

        # contractVersion is absent-means-one: every sidecar written before the contract
        # existed is a valid v1 document.
        pre = {k: v for k, v in good_risk.items() if k not in ("contractVersion", "section")}
        eq(validate_section("risk", pre, "pre.json")["contractVersion"], 1,
           "an absent contractVersion reads as 1")
        eq(validate_section("risk", pre, "pre.json")["itemCount"], 2,
           "and a pre-contract sidecar validates unchanged")

        # The deprecated alias warns and still resolves.
        alias = {"section": "posture", "subcategories": {"ID.RA-01": "a gap"},
                 "executiveSummary": "s", "decisions": ["d"]}
        res = validate_section("posture", alias, "alias.json")
        eq(res["items"]["gaps"], {"ID.RA-01": "a gap"},
           "the deprecated alias resolves to the canonical key")
        eq(len(res["warnings"]), 1, "and warns exactly once")
        ok("deprecated" in res["warnings"][0], "naming it as deprecated")

        empty = validate_section("metrics", {"section": "metrics"}, "empty.json")
        eq(len(empty["warnings"]), 2,
           "an empty section warns about both its emptiness and its silence on decisions")

        # --- the manifest ------------------------------------------------------
        base = {"manifestVersion": 1, "client": "Test Co", "period": "Q3 2026",
                "asOf": "2026-07-31", "audience": "board",
                "sections": [{"section": "risk", "translations": "risk.board.json"}]}
        mpath = write("pack.manifest.json", base)
        m = load_manifest(mpath)
        eq(m["audience"], "board", "audience defaults are respected")
        eq(m["sections"][0]["translationsPath"],
           os.path.normpath(os.path.join(work, "risk.board.json")),
           "paths resolve relative to the manifest, not the working directory")

        refuses(lambda: load_manifest(write("m2.json", dict(base, manifestVersion=2))),
                "an unknown manifestVersion is refused", "manifestVersion")
        refuses(lambda: load_manifest(write("m3.json", dict(base, audience="shareholders"))),
                "an unknown audience is refused", "audience")
        refuses(lambda: load_manifest(write("m4.json", dict(base, asOf="2026-7-31"))),
                "an unpadded manifest asOf is refused", "canonical")
        refuses(lambda: load_manifest(write("m5.json", dict(base, sections=[]))),
                "an empty sections list is refused", "non-empty")
        refuses(lambda: load_manifest(write("m6.json", dict(
                    base, sections=[{"section": "budget", "translations": "x.json"}]))),
                "an unknown section name is refused", "budget")
        refuses(lambda: load_manifest(write("m7.json", dict(
                    base, sections=[{"section": "risk", "translations": "risk.board.json"},
                                    {"section": "risk", "translations": "risk.board.json"}]))),
                "the same section declared twice is refused", "twice")
        refuses(lambda: load_manifest(os.path.join(work, "nope.json")),
                "a manifest that does not exist is refused", "no such manifest")

        # --- the client brand --------------------------------------------------
        # Absent means CAC, and {} and "absent" have to be the same thing or a manifest
        # that never heard of branding would start refusing.
        eq(m["brand"], {}, "a manifest with no brand block renders CAC")

        inline = {"ink": "#101820", "measure": "#7A3E9D", "mark": "Northwind"}
        eq(load_manifest(write("mb1.json", dict(base, brand=inline)))["brand"], inline,
           "an inline brand block is carried through")

        write("client.brand.json", inline)
        eq(load_manifest(write("mb2.json", dict(base, brand="client.brand.json")))["brand"],
           inline,
           "a brand given as a path resolves relative to the manifest, like every other path")

        # Refused early — at validate time, not at render time. An operator who learns
        # their palette is illegal only once the deck is written has already moved on.
        refuses(lambda: load_manifest(write("mb3.json", dict(base, brand={"ink": "#AAAAAA"}))),
                "a brand below the contrast floor is refused when the manifest loads",
                "needs 4.5:1")
        refuses(lambda: load_manifest(write("mb4.json", dict(base, brand={"critical": "#F00"}))),
                "a brand that tries to re-colour RAG is refused", "not overridable")
        refuses(lambda: load_manifest(write("mb5.json", dict(base, brand={"accent": "#123456"}))),
                "a brand with an unknown key is refused", "unknown brand key")
        refuses(lambda: load_manifest(write("mb6.json", dict(base, brand="nope.brand.json"))),
                "a brand path that does not exist is refused", "brand")
        refuses(lambda: load_manifest(write("mb7.json", dict(base, brand=["#101820"]))),
                "a brand that is neither an object nor a path is refused", "must be an object")

        # --- the whole pack ----------------------------------------------------
        write("posture.board.json", {"section": "posture", "contractVersion": 1,
                                     "asOf": "2026-06-30", "executiveSummary": "p",
                                     "gaps": {"ID.RA-01": "g"},
                                     "decisions": ["Fund the vendor review."]})
        full = dict(base, sections=[
            {"section": "posture", "translations": "posture.board.json"},
            {"section": "risk", "translations": "risk.board.json"},
            {"section": "metrics"},
        ])
        m = load_manifest(write("full.manifest.json", full))
        out = validate_pack(m)
        eq(len(out["sections"]), 3, "every declared section is validated")
        ok(any("dated differently" in w for w in out["warnings"]),
           "an asOf mismatch across sections is surfaced")
        ok(any("no translations sidecar" in w for w in out["missing"]),
           "a section with no sidecar is named, not silently dropped")
        eq(out["sections"][2]["itemCount"], 0, "and renders as an empty section")
        eq(out["sectionDates"], ["2026-06-30", "2026-07-31"], "both section dates are kept")

        same = dict(base, sections=[
            {"section": "risk", "translations": "risk.board.json"}])
        out2 = validate_pack(load_manifest(write("same.manifest.json", same)))
        ok(not any("dated differently" in w for w in out2["warnings"]),
           "one section cannot drift from itself")

        store_missing = dict(base, sections=[
            {"section": "risk", "translations": "risk.board.json",
             "store": "nowhere/register.rr"}])
        out3 = validate_pack(load_manifest(write("sm.manifest.json", store_missing)))
        ok(any("does not exist" in w for w in out3["missing"]),
           "a declared store that cannot be read is named")

        refuses(lambda: validate_pack(load_manifest(write("bad.manifest.json", dict(
                    base, sections=[{"section": "risk", "translations": "absent.json"}])))),
                "a sidecar path that does not resolve is refused", "no such")

        # --- ordering ----------------------------------------------------------
        def secs(*names):
            return [{"section": n, "decisions": [], "itemCount": 0} for n in names]

        eq([s["section"] for s in order_sections(
                secs("incident", "metrics", "posture", "risk", "exceptions"), "board")],
           ["posture", "risk", "metrics", "exceptions", "incident"],
           "the board order is the frame first, then what we carry")
        eq([s["section"] for s in order_sections(
                secs("posture", "risk", "metrics", "exceptions", "incident"),
                "audit-committee")],
           ["incident", "exceptions", "risk", "posture", "metrics"],
           "an audit committee sees incidents and exceptions first — its own remit")
        eq([s["section"] for s in order_sections(secs("risk", "posture"), "board")],
           ["posture", "risk"], "an absent section is omitted, not left as a hole")
        eq(order_sections(secs(), "board"), [], "no sections is not an error here")
        # The order is fixed, not input-dependent: the same set in a different declared
        # order must produce the same pack, or two quarters cannot be compared.
        eq([s["section"] for s in order_sections(secs("risk", "posture"), "board")],
           [s["section"] for s in order_sections(secs("posture", "risk"), "board")],
           "declaration order does not change the pack")

        # --- decision consolidation --------------------------------------------
        def dsec(name, *decisions):
            return {"section": name, "itemCount": 0,
                    "decisions": normalise_decisions(list(decisions), f"{name}.json")}

        merged = consolidate_decisions([
            dsec("posture", "Fund the vendor review."),
            dsec("risk", "fund the vendor review", "Accept the residual on R-004."),
            dsec("metrics", "Fund  the   vendor review!"),
        ])
        eq(len(merged), 2, "textual duplicates merge across sections")
        eq(merged[0]["text"], "Fund the vendor review.",
           "the first appearance keeps its wording and its position")
        eq(merged[0]["sections"], ["posture", "risk", "metrics"],
           "and collects every section that asked for it")
        eq(merged[1]["sections"], ["risk"], "a unique ask keeps its single section")

        # The rule that protects the board: never merge on meaning.
        two = consolidate_decisions([
            dsec("risk", "Fund the vendor review."),
            dsec("metrics", "Fund the third-party assurance programme."),
        ])
        eq(len(two), 2,
           "two differently-worded asks stay two entries — merging on meaning would delete "
           "a decision the board was supposed to make")
        eq(len(consolidate_decisions([dsec("risk", "", "   ")])), 0,
           "an empty decision is dropped rather than rendered as a blank bullet")

        # --- the through-line sidecar ------------------------------------------
        tl = {"section": "pack", "contractVersion": 1,
              "executiveSummary": "One story, with a direction.",
              "decisions": ["Fund the vendor review."]}
        eq(validate_through_line(tl, "tl.json")["executiveSummary"],
           "One story, with a direction.", "a through-line sidecar validates")
        refuses(lambda: validate_through_line(dict(tl, section="risk"), "tl.json"),
                "a section sidecar cannot be used as the through-line", "cannot be one of them")
        refuses(lambda: validate_through_line(
                    {k: v for k, v in tl.items() if k != "executiveSummary"}, "tl.json"),
                "a through-line with no summary is refused", "only thing a through-line is")
        refuses(lambda: validate_through_line(dict(tl, contractVersion=2), "tl.json"),
                "an unknown contractVersion is refused here too", "contractVersion")

        # --- assemble end to end, without touching any store --------------------
        write("metrics.board.json", {"section": "metrics", "contractVersion": 1,
                                     "asOf": "2026-07-31", "executiveSummary": "m",
                                     "metrics": {"M-001": "a metric"},
                                     "decisions": ["Fund the vendor review."]})
        write("tl.board.json", tl)
        full2 = dict(base, throughLine="tl.board.json", sections=[
            {"section": "metrics", "translations": "metrics.board.json"},
            {"section": "risk", "translations": "risk.board.json"},
            {"section": "posture", "translations": "posture.board.json"},
        ])
        pack = assemble(load_manifest(write("a.manifest.json", full2)), with_stores=False)
        eq(pack["provenance"]["sectionOrder"], ["posture", "risk", "metrics"],
           "the assembled pack is in audience order, not declaration order")
        eq([d["text"] for d in pack["decisions"]], ["Fund the vendor review."],
           "one ask, made by three sections, appears once")
        eq(pack["decisions"][0]["sections"], ["pack", "posture", "risk", "metrics"],
           "the through-line asked for it too, and it leads")
        # A board that reads the synthesis and then meets the same ask five sections later
        # has been asked twice for one decision.
        tl2 = dict(tl, decisions=["Decide the third-party programme's owner."])
        write("tl2.board.json", tl2)
        pack_tl = assemble(load_manifest(write("c.manifest.json",
                                               dict(full2, throughLine="tl2.board.json"))),
                           with_stores=False)
        eq(pack_tl["decisions"][0]["text"], "Decide the third-party programme's owner.",
           "a cross-cutting ask from the through-line comes first")
        eq(pack_tl["decisions"][0]["sections"], ["pack"], "labelled as the pack's own")
        eq(len(pack_tl["decisions"]), 2, "and the sections' single shared ask follows it")

        # --- two sections, one record, two asks ---------------------------------
        # Exactly what the shipped example produces: the exceptions section asks to
        # "re-validate A-002 or withdraw it" and the incident section asks to "re-confirm or
        # withdraw A-002". One decision, arriving twice, in wording too different to merge.
        dupes = possible_duplicate_asks([
            {"text": "Re-validate the CRM vendor acceptance (A-002), or withdraw it.",
             "sections": ["exceptions"]},
            {"text": "Re-confirm or withdraw acceptance A-002 on the record.",
             "sections": ["incident"]},
        ])
        eq(len(dupes), 1, "two asks naming the same record are flagged")
        ok("A-002" in dupes[0] and "exceptions" in dupes[0] and "incident" in dupes[0],
           "and the flag names the record and both sections")
        ok("not merged" in dupes[0],
           "while stating plainly that both entries still stand")
        eq(possible_duplicate_asks([
               {"text": "Re-validate A-002.", "sections": ["exceptions"]},
               {"text": "Fund segmentation for R-006.", "sections": ["risk"]}]), [],
           "two asks about different records are not flagged")
        eq(possible_duplicate_asks([
               {"text": "Re-validate A-002 and close X-001.", "sections": ["exceptions"]}]), [],
           "one ask naming two records is not a duplicate of itself")
        # A merged entry already carries both sections, so it must not be flagged as well.
        eq(possible_duplicate_asks([
               {"text": "Re-validate A-002.", "sections": ["exceptions", "incident"]}]), [],
           "an ask that already merged is not then flagged as a possible duplicate")
        eq(possible_duplicate_asks([
               {"text": "Close PR.DS-01.", "sections": ["posture"]},
               {"text": "Fund the work behind PR.DS-01.", "sections": ["metrics"]}])[0][:1],
           "2", "CSF Subcategory ids are recognised too")

        # --- more asks than a sitting can take ----------------------------------
        # Every ask individually correct, the agenda wrong as a whole. Both directions are
        # asserted: a check that only fires on the crowded case would pass against a
        # function that warned about every pack, which is a warning nobody reads.
        def _asks(n, altitude="board", section="risk"):
            return [{"text": "Fund thing %d." % i, "sections": [section],
                     "altitude": altitude} for i in range(n)]

        eq(crowded_board_agenda(_asks(BOARD_ASK_SITTING)), [],
           "a pack at the sitting convention says nothing")
        eq(len(crowded_board_agenda(_asks(BOARD_ASK_SITTING + 1))), 1,
           "and one ask past it warns")
        eq(crowded_board_agenda([]), [], "a pack with no decisions at all says nothing")
        # The load-bearing one. Management actions are not board votes, so twenty of them
        # must not trip a warning about the board's agenda. A function that counted the
        # list length would pass every other case here and fail this.
        eq(crowded_board_agenda(_asks(20, altitude="management")), [],
           "twenty management actions are not a crowded board agenda")
        eq(len(crowded_board_agenda(_asks(20, altitude="management") + _asks(2))), 0,
           "and management actions do not push a small board agenda over the line")
        crowded = crowded_board_agenda(
            _asks(4, section="risk") + _asks(3, section="incident"))
        # One warning about the agenda, never one per ask: a note repeated seven times is how
        # a provenance page becomes something nobody reads to the bottom of. Indexing this
        # list directly also made a broken function raise IndexError instead of failing a
        # check, which loses the count of what else broke.
        eq(len(crowded), 1, "a crowded agenda produces ONE warning, not one per ask")
        note = crowded[0] if crowded else ""
        ok("7 decisions" in note, "the warning states how many asks there are")
        ok("risk 4" in note and "incident 3" in note,
           "and where they came from, so the writer can see the crowding")
        ok(str(BOARD_ASK_SITTING) in note,
           "and the convention it is measured against, not a bare complaint")
        # It must never suggest the remedy that would hide the problem: re-pitching a board
        # ask as a management action makes the warning vanish and changes nothing real.
        ok("management" not in note.lower(),
           "and never suggests re-pitching an ask to make the count go down")
        ok("Nothing was dropped" in note,
           "and says plainly that the pack still carries every ask")

        # --- two producers, one record, two escalations -------------------------
        # `exceptions-register` owns the acceptance lifecycle and escalates `expired` on the
        # authoritative record; `risk-register` keeps its own `accepted` marker and escalates
        # `acceptance-lapsed` on that. One expiry, two entries, two severities.
        def _esc(section, ref, trigger, sev, related=None):
            row = {"section": section, "subjectRef": ref, "subjectKind": "x",
                   "trigger": trigger, "severity": sev, "since": "2026-07-15",
                   "evidence": {"from": "", "to": "", "baseline": "", "detail": ""}}
            if related is not None:
                row["relatedRef"] = related
            return row

        pair = [_esc("risk", "R-010", "acceptance-lapsed", "high"),
                _esc("exceptions", "A-002", "expired", "critical", related="R-010")]
        dups = possible_duplicate_escalations(pair)
        eq(len(dups), 1, "one declared link produces one flag, not one per id")
        ok("R-010" in dups[0] and "A-002" in dups[0],
           "and it names both records, so a reader can find each")
        ok("risk" in dups[0] and "exceptions" in dups[0], "and both producers")
        ok("not merged" in dups[0], "while stating plainly that both entries still stand")
        ok("disagree on severity" in dups[0] and "critical" in dups[0] and "high" in dups[0],
           "and names the severity disagreement, which is the sharpest symptom")

        # Only exceptions-register can declare the link — the bridge is one-way and
        # risk-register has no back-channel — so the join has to work from one side alone,
        # whichever order the producers ran in.
        eq(len(possible_duplicate_escalations(list(reversed(pair)))), 1,
           "and finds the pair from the one side that can declare it, in either order")

        # Same severity is still a duplicate, just without the extra sentence.
        agree = possible_duplicate_escalations(
            [_esc("risk", "R-010", "acceptance-lapsed", "high"),
             _esc("exceptions", "A-002", "expired", "high", related="R-010")])
        eq(len(agree), 1, "two producers agreeing on severity is still one fact twice")
        ok("disagree on severity" not in agree[0],
           "but there is no disagreement to report, and none is invented")

        # No declared link, no flag. The assembler never infers identity — two records that
        # merely concern related things are two facts.
        eq(possible_duplicate_escalations(
               [_esc("risk", "R-003", "appetite-dwell", "high"),
                _esc("exceptions", "A-002", "revalidation-overdue", "high")]), [],
           "without a declared link nothing is joined, however suggestive the pair looks")
        eq(possible_duplicate_escalations(
               [_esc("risk", "R-010", "acceptance-lapsed", "high"),
                _esc("exceptions", "A-002", "expired", "critical", related=None)]), [],
           "and a null relatedRef is no link, not a link to nothing")

        # Two triggers from ONE producer on one subject is ordinary, not a duplicate: an
        # incident with an absent anchor and a superseded determination is two facts.
        eq(possible_duplicate_escalations(
               [_esc("incident", "I-001", "anchor-missing", "high"),
                _esc("incident", "I-001", "determination-superseded", "high")]), [],
           "two triggers from one producer on one subject are not a duplicate")

        # Three collide when a risk escalates twice and its acceptance escalates once.
        triple = possible_duplicate_escalations(
            [_esc("risk", "R-010", "band-crossed", "critical"),
             _esc("risk", "R-010", "acceptance-lapsed", "high"),
             _esc("exceptions", "A-002", "expired", "critical", related="R-010")])
        eq(len(triple), 1, "one record, one flag, however many escalations name it")
        ok(triple[0].startswith("3 escalations"), "which counts all of them")

        # The shipped example declares no bridge link — its acceptances were hand-entered,
        # so `sourceRiskRef` is null on every one. Four distinct facts, no flag. Asserted
        # rather than assumed, because a flag appearing here would mean the join had started
        # matching on something it was built not to match on.
        eq(possible_duplicate_escalations(pack["escalations"]), [],
           "the shipped example's escalations are distinct facts, and none is joined")

        # --- the brief handed to ciso-board-translation -------------------------
        brief = compose_brief(pack)
        eq(brief["audience"], "board", "the brief carries the audience")
        eq([s["section"] for s in brief["sections"]], ["posture", "risk", "metrics"],
           "and the sections in reading order")
        ok(brief["headlines"] == pack["headlines"],
           "the figures handed over are the ones the producers computed")
        ok(any("Not a summary of summaries" in i for i in brief["instructions"]),
           "the brief asks for a synthesis, not a concatenation")
        ok(any("Do not compute a new number" in i for i in brief["instructions"]),
           "and forbids inventing a figure")
        ok(not any(isinstance(v, str) and len(v) > 400 for v in brief.values()),
           "the brief supplies material, never drafted prose")
        ac = compose_brief(assemble(load_manifest(write("d.manifest.json",
                                                        dict(full2, audience="audit-committee"))),
                                    with_stores=False))
        ok("controls, exceptions and incidents" in ac["audienceNote"],
           "the audit-committee brief says what that audience reads for")
        # This manifest declares no exceptions and no incident section, so the audit-committee
        # order is what remains of it: risk, posture, metrics. The two sections it would lead
        # with are simply absent — which is the point of omitting rather than holding a slot.
        eq([s["section"] for s in ac["sections"]], ["risk", "posture", "metrics"],
           "and orders the sections for it, omitting the two it does not have")
        eq(pack["throughLine"]["executiveSummary"], "One story, with a direction.",
           "the through-line is carried")
        ok(any("incident" in m for m in pack["provenance"]["warnings"]),
           "an absent incident section is recorded, not left silent")
        ok(any("exceptions" in m for m in pack["provenance"]["missing"]),
           "and a missing non-episodic section is named as missing")
        eq(pack["headlines"], [], "--no-stores means no headline figures")

        no_tl = dict(full2); no_tl.pop("throughLine")
        pack2 = assemble(load_manifest(write("b.manifest.json", no_tl)), with_stores=False)
        eq(pack2["throughLine"], None, "an absent through-line is None, never fabricated")
        ok(any("through-line" in m for m in pack2["provenance"]["missing"]),
           "and its absence is on the provenance record")

        # --- the producer adapters are wired to real siblings --------------------
        # Reading a headline from the producer that computed it is the whole design; a
        # table of adapters nobody exercises is a table of guesses.
        root = default_skills_root()
        eq(sorted(PRODUCERS), sorted(SECTION_KEYS),
           "every section has a producer adapter")
        csf_store = os.path.join(root, "nist-csf", "examples", "example-profile.csfp")
        if os.path.exists(csf_store):
            analysis, reason = run_producer("posture", csf_store, "2026-07-26", root)
            ok(analysis is not None, f"the posture adapter runs its producer ({reason})")
            if analysis is not None:
                labels = [lbl for lbl, val in _posture_headline(analysis) if val is not None]
                eq(labels, ["outcomes short of target", "outcomes assessed",
                            "outcomes not yet assessed"],
                   "and reads the three figures the producer computed")
                # BL-295: an unrated outcome is not a gap. Synthetic, so the arithmetic is
                # pinned independently of whatever the example profile happens to hold.
                _syn = {"gaps": [{"current": None}] * 92 + [{"current": 0}] * 12,
                        "gapSummary": {"belowTarget": 12, "unassessedTargeted": 92},
                        "completeness": {"overall": {"inScope": 106, "assessed": 14,
                                                     "notAssessed": 92}}}
                eq([v for _l, v in _posture_headline(_syn)], [12, 14, 92],
                   "14 of 106 rated: 12 short of target among assessed, 92 not yet assessed "
                   "— read from the producer, not counted from its gap list")
        else:
            ok(False, "the nist-csf example profile is missing; the adapter went untested")
        # BL-296: a conflict is worded by what it is, in both posture directions.
        eq([conflict_headline(c) for c in (
                {"battery": "sec-1.05", "flag": "listedEntity", "regime": "sec-1.05"},
                {"battery": "ai-overlay", "flag": "aiInUse",
                 "direction": "declared-in-use-not-applied"},
                {"battery": "ai-overlay", "flag": "aiInUse",
                 "direction": "declared-not-in-use-applied"})],
           ["tracked against sec-1.05 while the profile declares sec-1.05 does not apply",
            "aiInUse declared in use, overlay not applied (ai-overlay)",
            "aiInUse declared not in use, overlay applied (ai-overlay)"],
           "conflicts are worded by direction, never by the incident template alone")

        # --- the figures each adapter draws --------------------------------------
        eq(sorted(k for k, v in PRODUCERS.items() if "figures" in v), sorted(SECTION_KEYS),
           "every section has a figures adapter too")

        if os.path.exists(csf_store):
            analysis, _ = run_producer("posture", csf_store, "2026-07-26", root)
            if analysis is not None:
                figs = _posture_figures(analysis)
                eq(len(figs), 1, "posture draws one figure")
                eq(figs[0]["kind"], "bar", "coverage by Function is a measure, not a band")
                ok(all("sev" not in s for s in figs[0]["series"]),
                   "and carries no severity — a low coverage may be a met low Target")
                # The null case is the one that matters. An unassessed Function must reach
                # the renderer as null, because zero would claim it was assessed and found
                # to cover nothing, and dropping it would claim it does not exist.
                ok(any(s["value"] is None for s in figs[0]["series"]),
                   "an unassessed Function reaches the model as null, not as zero")

        # A band-mix is a partition, and the segments must sum to the population the
        # producer says it split. This is the property that makes the chart trustworthy
        # beside the headline, and it is checked against the real sibling engines.
        for name, store_rel, total_key in (
                ("exceptions", ("exceptions-register", "examples", "example.exc"), "active"),
                ("incident", ("incident-materiality", "examples", "example-incident.inc"),
                 "open")):
            store = os.path.join(root, *store_rel)
            if not os.path.exists(store):
                ok(False, f"the {name} example store is missing; its mix went untested")
                continue
            analysis, reason = run_producer(name, store, "2026-07-31", root)
            if analysis is None:
                ok(False, f"the {name} figures adapter could not run its producer ({reason})")
                continue
            figs = PRODUCERS[name]["figures"](analysis)
            eq(len(figs), 1, f"{name} draws one mix")
            total = (analysis.get("counts") or {}).get(total_key)
            eq(sum(s["value"] for s in figs[0]["series"]), total,
               f"the {name} mix sums to the {total_key!r} count it partitions")
            note = figs[0].get("note") or ""
            closed = (analysis.get("counts") or {}).get("closed") or 0
            ok("closed" in note,
               f"and the {name} mix names the population it leaves out")
            # This used to assert the literal "not shown", which passed while the sentence it
            # was checking read "Active records only. No closed records not shown." The count
            # was right and always had been; the English was not, and a substring test cannot
            # tell the difference. So the two cases are asserted apart, and the double
            # negative is asserted against directly.
            ok(("not shown" in note) if closed else ("not shown" not in note),
               f"and the {name} mix note is written for the case it is in "
               f"({'some closed' if closed else 'none closed'})")
            ok(not re.search(r"\bno\b(?:(?!\.).)*\bnot shown\b", note, re.I),
               f"and the {name} mix note carries no double negative")

        missing_store = os.path.join(work, "nope.csfp")
        analysis, reason = run_producer("posture", missing_store, "2026-07-26", root)
        eq(analysis, None, "a store that cannot be read yields no analysis")
        ok(reason and "exited" in reason,
           "and the reason is reported rather than raised — a pack does not fail to "
           "build because one optional rollup did")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if fails:
        print("FAILED:")
        for f in fails: print(f"  - {f}")
        print(f"self-test: {checks[0] - len(fails)}/{checks[0]} checks passed")
        return 1
    print(f"self-test: {checks[0]}/{checks[0]} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
