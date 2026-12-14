#!/usr/bin/env python3
"""The short report: a diagnostic or a 90-day plan, from the same assembled pack (BL-294).

The full board pack is the right document for a board that meets quarterly. It is the wrong
one for the first conversation with a client after a diagnostic, or the first conversation
with a new employer — the 2026-12-10 dry run on a fictional company ran to 21 slides with
one section translated. This renders the SAME `pack.json` as a capped, 3-5 page document,
so every producer, audience rule, provenance stamp and refusal is reused rather than rebuilt.

    python3 render_short_report.py --in pack.json --html short-report.html

The manifest asks for it with `"mode": "diagnostic"` or `"mode": "new-role"`, which sets the
title and nothing else. Optional manifest keys `plan` (a plan.json sidecar) and
`certifications` feed two of the sections. See references/short-report.md.

The rules, each enforced here and pinned by evals/short-report.sh:

  * Fixed sections, each capped: in brief · decisions needed (3) · top risks above appetite
    (5, translated text only) · where the program stands · escalations from vendor, AI and
    exceptions (6) · certification path (2 targets) · 30/60/90 plan (sized by owners'
    capacity in person-days, not by a count of items).
  * A capped list says how many it left out, and where they are. Nothing is dropped silently.
  * No placeholder prose. A section with no translation is omitted with a one-line
    "not yet written" note — the report is short, so the gap shows plainly.
  * Every plan item cites something the pack holds. An item with no cites, or one citing an
    identifier the pack does not carry, is REFUSED: the whole report is not written.
  * An outcome nobody has rated is never counted as a gap (BL-295). Not-yet-assessed is
    shown as its own figure.
  * The certification section never prints a percentage and never says "compliant". It shows
    the counts the CSF crosswalk lens already reports, with that lens's own disclaimer; a
    framework with no lens gets one line saying readiness must be assessed directly.

Exit 1 is a refusal, 2 a usage error, 0 success (CAC-EN-1).
"""
import argparse
import html
import json
import sys

TITLE = {"diagnostic": "Security diagnostic", "new-role": "First 90 days"}

CAP_DECISIONS = 3
CAP_RISKS = 5
CAP_ESCALATIONS = 6
CAP_CERTS = 2
PHASES = ("30", "60", "90")
ESCALATING_SECTIONS = ("vendor", "ai", "exceptions")

FRAMEWORK_NAME = {
    "iso-27001-2022": "ISO/IEC 27001:2022",
    "soc2": "SOC 2",
    "hitrust": "HITRUST",
    "cmmc-l2": "CMMC Level 2",
    "iso-42001": "ISO/IEC 42001",
    "other": "Other framework",
}
NO_LENS = ("No CSF crosswalk for this framework yet. Readiness must be assessed directly.")
NOT_WRITTEN = "Not yet written: this section has no board-language translation."


class Refusal(Exception):
    """A report this renderer will not write. Exit 1."""


def esc(s) -> str:
    return html.escape("" if s is None else str(s))


def _more(n_shown: int, n_total: int, where: str) -> str:
    if n_total <= n_shown:
        return ""
    return (f'<p class="more">and {n_total - n_shown} more, in {esc(where)}.</p>')


def check_plan(plan, citable: set) -> list:
    """The plan's items, or a Refusal. Claim discipline: every item cites something real."""
    if plan is None:
        return []
    items = plan.get("items") if isinstance(plan, dict) else None
    if not isinstance(items, list):
        raise Refusal("the plan sidecar must be an object with an 'items' list")
    capacity = plan.get("capacity")
    if capacity is not None and not isinstance(capacity, dict):
        raise Refusal("the plan's capacity must be an object: {phase: {owner: person-days}}")
    for ph, owners in (capacity or {}).items():
        if ph not in PHASES or not isinstance(owners, dict) or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
                for v in owners.values()):
            raise Refusal(f"capacity for phase {ph!r} must map each owner to person-days (a number "
                          f"of 0 or more), under phase 30, 60 or 90")
    out = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise Refusal(f"plan item {i + 1} is not an object")
        phase = str(item.get("phase") or "")
        if phase not in PHASES:
            raise Refusal(f"plan item {i + 1} has phase {phase!r}; it must be 30, 60 or 90")
        action = str(item.get("action") or "").strip()
        if not action:
            raise Refusal(f"plan item {i + 1} has no action")
        cites = item.get("cites")
        if not isinstance(cites, list) or not [c for c in cites if str(c).strip()]:
            raise Refusal(f"plan item {i + 1} ({action[:60]!r}) cites nothing. Every item in "
                          f"the plan must cite a risk, outcome, arrangement, deployment, "
                          f"exception or control the pack holds.")
        unknown = [c for c in cites if c not in citable]
        if unknown:
            raise Refusal(f"plan item {i + 1} ({action[:60]!r}) cites {', '.join(map(str, unknown))}, "
                          f"which this pack does not hold. Cite a record the pack carries, or "
                          f"add the record to its register first.")
        # Sized by capacity, not by count (Darren, 2026-12-14): what matters is whether the work
        # fits the people who have to do it. So every item names who does it and how long it
        # takes; an item nobody owns or sized cannot be checked against anything.
        owner = str(item.get("owner") or "").strip()
        if not owner:
            raise Refusal(f"plan item {i + 1} ({action[:60]!r}) has no owner. Name who does it, "
                          f"so the plan can be checked against their capacity.")
        effort = item.get("effortDays")
        if isinstance(effort, bool) or not isinstance(effort, (int, float)) or effort <= 0:
            raise Refusal(f"plan item {i + 1} ({action[:60]!r}) has no effort. Give effortDays, "
                          f"the person-days it takes, as a number above 0.")
        out.append({"phase": phase, "action": action, "cites": list(cites),
                    "owner": owner, "effortDays": effort})
    return out


def plan_capacity(plan) -> dict:
    return (plan or {}).get("capacity") or {} if isinstance(plan, dict) else {}


def _days(n) -> str:
    return f"{n:g} person-day{'' if n == 1 else 's'}"


def phase_load(items: list, phase: str, capacity: dict) -> str:
    """Planned person-days against declared capacity for one phase. Flags, never refuses: a plan
    that does not fit is a fact the reader needs, and only a person can decide what gives."""
    load: dict = {}
    for i in items:
        if i["phase"] == phase:
            load[i["owner"]] = load.get(i["owner"], 0) + i["effortDays"]
    cap = capacity.get(phase)
    if cap is None:
        return ('<p class="cap nw">No capacity declared for this phase, so it can\'t be checked '
                'against what\'s available.</p>') if load else ""
    lines = []
    for owner in sorted(load):
        have = cap.get(owner)
        if have is None:
            lines.append(f'<li class="over">No capacity declared for {esc(owner)}: '
                         f'{_days(load[owner])} planned.</li>')
        elif load[owner] > have:
            lines.append(f'<li class="over">Over capacity: {esc(owner)} has '
                         f'{load[owner]:g} person-days planned and {have:g} available.</li>')
        else:
            lines.append(f'<li>{esc(owner)}: {load[owner]:g} of {_days(have)}.</li>')
    return f'<ul class="cap">{"".join(lines)}</ul>' if lines else ""



# --- Sections -------------------------------------------------------------------------------

def sec_in_brief(pack: dict) -> str:
    tl = pack.get("throughLine") or {}
    text = tl.get("executiveSummary")
    source = "the through-line"
    if not text:
        risk = next((s for s in pack["sections"] if s["section"] == "risk"), None)
        text = (risk or {}).get("executiveSummary")
        source = "the risk section"
    body = (f'<p class="lede">{esc(text)}</p><p class="src">from {source}</p>' if text
            else f'<p class="nw">{NOT_WRITTEN}</p>')
    return f'<section><h2>In brief</h2>{body}</section>'


def sec_decisions(pack: dict) -> str:
    ds = pack.get("decisions") or []
    if not ds:
        return ('<section><h2>Decisions needed</h2>'
                f'<p class="nw">{NOT_WRITTEN}</p></section>')
    # Board-altitude asks first; an unmarked ask stays in front of the reader, as in the pack.
    ordered = ([d for d in ds if d.get("altitude") != "management"]
               + [d for d in ds if d.get("altitude") == "management"])
    shown = ordered[:CAP_DECISIONS]
    lis = "".join(f'<li>{esc(d["text"])}'
                  + (' <span class="tag">management</span>'
                     if d.get("altitude") == "management" else "") + '</li>'
                  for d in shown)
    return (f'<section><h2>Decisions needed</h2><ol>{lis}</ol>'
            f'{_more(len(shown), len(ds), "the full board pack")}</section>')


def sec_risks(pack: dict) -> str:
    over = list((pack.get("brief") or {}).get("overAppetite") or [])
    risk = next((s for s in pack["sections"] if s["section"] == "risk"), None)
    translated = ((risk or {}).get("items") or {}).get("risks") or {}
    rows = [(rid, translated[rid]) for rid in over if translated.get(rid)]
    head = '<section><h2>Top risks above appetite</h2>'
    if not over:
        return head + '<p>No risk is recorded above appetite.</p></section>'
    if not rows:
        return head + f'<p class="nw">{NOT_WRITTEN}</p></section>'
    shown = rows[:CAP_RISKS]
    lis = "".join(f'<li><span class="id">{esc(rid)}</span> {esc(text)}</li>'
                  for rid, text in shown)
    untranslated = len(over) - len(rows)
    note = (f'<p class="more">{untranslated} more above appetite with no translation yet, '
            f'in the risk register.</p>' if untranslated else "")
    return (head + f'<ul class="risks">{lis}</ul>'
            + _more(len(shown), len(rows), "the risk register") + note + '</section>')


def sec_standing(pack: dict) -> str:
    h = {x["label"]: x["value"] for x in pack.get("headlines") or []
         if x.get("section") == "posture"}
    assessed = h.get("outcomes assessed")
    gaps = h.get("outcomes short of target")
    unrated = h.get("outcomes not yet assessed")
    if assessed is None and gaps is None:
        return ('<section><h2>Where the program stands</h2><p class="nw">No framework '
                'posture was read for this report.</p></section>')
    tiles = "".join(
        f'<div class="tile"><span class="n">{esc(v)}</span><span class="l">{esc(l)}</span></div>'
        for l, v in (("outcomes assessed", assessed),
                     ("of those, short of target", gaps)) if v is not None)
    side = (f'<p class="unrated"><strong>{esc(unrated)}</strong> outcomes are not yet '
            f'assessed. They are not gaps and are not counted as gaps; they are the work still '
            f'to do.</p>' if unrated is not None else "")
    return (f'<section><h2>Where the program stands</h2><p class="src">NIST CSF 2.0 '
            f'outcomes, rated so far</p><div class="tiles">{tiles}</div>{side}</section>')


def sec_escalations(pack: dict) -> str:
    es = [e for e in pack.get("escalations") or [] if e.get("section") in ESCALATING_SECTIONS]
    head = '<section><h2>Escalations from third parties, AI and exceptions</h2>'
    if not es:
        return head + '<p>None of these registers raised an escalation.</p></section>'
    shown = es[:CAP_ESCALATIONS]
    rows = ""
    for e in shown:
        ev = e.get("evidence")
        ev = ev.get("detail") if isinstance(ev, dict) else ev
        rows += (f'<tr><td class="id">{esc(e.get("subjectRef"))}</td>'
                 f'<td>{esc(e.get("severity"))}</td><td>{esc(ev)}</td></tr>')
    return (head + '<table><thead><tr><th>Record</th><th>Severity</th><th>What the register '
            f'found</th></tr></thead><tbody>{rows}</tbody></table>'
            + _more(len(shown), len(es), "the full board pack")
            + '<p class="src">Worded by the register that raised it, unchanged.</p></section>')


def sec_certifications(pack: dict) -> str:
    certs = ((pack.get("brief") or {}).get("certifications") or [])[:CAP_CERTS]
    if not certs:
        return ""
    blocks = ""
    for c in certs:
        name = c.get("frameworkName") or FRAMEWORK_NAME.get(c["framework"], c["framework"])
        blocks += (f'<div class="cert"><h3>{esc(name)}</h3>'
                   f'<p>Target: {esc(c["target"])} <span class="src">(committed by '
                   f'{esc(c["source"])})</span></p>')
        if not c.get("lens"):
            blocks += f'<p>{esc(NO_LENS)}</p></div>'
            continue
        blocks += (
            '<table class="counts"><tbody>'
            f'<tr><td>{esc(c["banded"])}</td><td>controls with a published band from rated '
            f'CSF outcomes</td></tr>'
            f'<tr><td>{esc(c["withheld"])}</td><td>controls withheld as too thinly rated to '
            f'band</td></tr>'
            f'<tr><td>{esc(c["noRatingYet"])}</td><td>controls whose CSF outcomes are not yet '
            f'rated</td></tr>'
            f'<tr><td>{esc(c["outsideCSF"])}</td><td>controls no CSF Subcategory reaches: '
            f'assess directly against the standard (of which {esc(c["managementClauses"])} '
            f'are ISMS management clauses 4 to 10)</td></tr>'
            f'<tr><td>{esc(c["categoryOnly"])}</td><td>controls reached only at Category '
            f'grain</td></tr>'
            f'</tbody></table><p class="src">{esc(c["controlsTotal"])} controls in the lens. '
            f'{esc(c["disclaimer"])}</p></div>')
    return f'<section><h2>Certification path</h2>{blocks}</section>'


def sec_plan(items: list, capacity: dict | None = None) -> str:
    capacity = capacity or {}
    if not items:
        return ('<section><h2>30 / 60 / 90</h2><p class="nw">Not yet written: no plan '
                'sidecar was supplied.</p></section>')
    cols = ""
    for ph in PHASES:
        lis = "".join(f'<li>{esc(i["action"])} <span class="who">{esc(i["owner"])} · '
                      f'{_days(i["effortDays"])}</span> <span class="cites">'
                      f'{esc(" · ".join(i["cites"]))}</span></li>'
                      for i in items if i["phase"] == ph)
        cols += (f'<div class="phase"><h3>{ph} days</h3>'
                 f'{"<ol>" + lis + "</ol>" if lis else "<p class=nw>Nothing planned.</p>"}'
                 f'{phase_load(items, ph, capacity)}</div>')
    return (f'<section><h2>30 / 60 / 90</h2><div class="phases">{cols}</div>'
            f'<p class="src">Each item cites the records it acts on, and names who does it and '
            f'how long it takes. Each phase is checked against the person-days its owners have.'
            f'</p></section>')


CSS = """
@page { size: A4; margin: 18mm 16mm; }
* { box-sizing: border-box; }
body { font: 10.5pt/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; color: #1d2430;
       margin: 0 auto; max-width: 760px; padding: 24px; }
header { border-bottom: 2px solid #1d2430; margin-bottom: 14px; padding-bottom: 8px; }
header h1 { font-size: 20pt; margin: 0; }
header p { margin: 2px 0; color: #4a5566; }
h2 { font-size: 13pt; margin: 18px 0 6px; break-after: avoid; }
h3 { font-size: 11pt; margin: 8px 0 4px; }
section { break-inside: avoid-page; }
.lede { font-size: 11.5pt; }
.src, .more { color: #4a5566; font-size: 9pt; margin: 2px 0; }
.nw { color: #4a5566; font-style: italic; }
.id, .cites { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 9pt; }
.cites { color: #4a5566; display: block; }
.tag { font-size: 8.5pt; color: #4a5566; border: 1px solid #b8c0cc; padding: 0 4px; }
.tiles { display: flex; flex-wrap: wrap; gap: 12px; }
.tile { border: 1px solid #b8c0cc; padding: 8px 12px; min-width: 150px; }
.tile .n { display: block; font-size: 18pt; font-weight: 600; }
.tile .l { font-size: 9pt; color: #4a5566; }
.unrated { margin-top: 8px; }
table { border-collapse: collapse; width: 100%; font-size: 9.5pt; }
th, td { text-align: left; border-bottom: 1px solid #d5dae1; padding: 4px 6px;
         vertical-align: top; }
.counts td:first-child { width: 48px; font-weight: 600; text-align: right; }
.phases { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.phase { overflow-wrap: anywhere; }
.phase ol { padding-left: 18px; margin: 0; }
.phase li { margin-bottom: 6px; }
.who { display: block; color: #4a5566; font-size: 9pt; overflow-wrap: anywhere; }
.cap { list-style: none; padding: 6px 0 0; margin: 6px 0 0; border-top: 1px solid #d5dbe3; font-size: 9pt; }
.cap li { margin-bottom: 2px; }
.cap .over { color: #9b1c1c; font-weight: 600; }
@media screen and (max-width: 640px) {
  .phases { grid-template-columns: minmax(0, 1fr); }
}
footer { margin-top: 18px; border-top: 1px solid #d5dae1; padding-top: 6px; color: #4a5566;
         font-size: 8.5pt; }
"""


def render(pack: dict) -> str:
    brief = pack.get("brief")
    if not brief or brief.get("mode") not in TITLE:
        raise Refusal("this pack was not assembled for a short report: the manifest needs "
                      "\"mode\": \"diagnostic\" or \"new-role\"")
    items = check_plan(brief.get("plan"), set(brief.get("citable") or []))
    notes = list(brief.get("notes") or [])
    foot = ("Every figure was computed by the skill that owns it and read here unchanged. "
            "Every sentence of board language came from a translation; where none exists the "
            "section says so. Not legal advice; not an audit or a certification.")
    if notes:
        foot += " Notes: " + "; ".join(notes) + "."
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{esc(TITLE[brief["mode"]])} · {esc(pack.get("client"))}</title>'
        f'<style>{CSS}</style></head><body>'
        f'<header><h1>{esc(TITLE[brief["mode"]])}</h1>'
        f'<p>{esc(pack.get("client"))} · {esc(pack.get("period"))}</p>'
        f'<p>As at {esc(pack.get("asOf"))}</p></header>'
        + sec_in_brief(pack) + sec_decisions(pack) + sec_risks(pack) + sec_standing(pack)
        + sec_escalations(pack) + sec_certifications(pack) + sec_plan(items, plan_capacity(brief.get("plan")))
        + f'<footer>{esc(foot)}</footer></body></html>')


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="render_short_report.py",
                                 description="Render the short report from an assembled pack.")
    ap.add_argument("--in", dest="inp", required=True, help="pack.json from assemble_pack.py")
    ap.add_argument("--html", required=True, help="where to write the report")
    args = ap.parse_args(argv)
    try:
        with open(args.inp, encoding="utf-8") as fh:
            pack = json.load(fh)
        page = render(pack)
    except Refusal as exc:
        print(f"render_short_report: refused — {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"render_short_report: could not read {args.inp}: {exc}", file=sys.stderr)
        return 1
    with open(args.html, "w", encoding="utf-8") as fh:
        fh.write(page)
    print(f"wrote {args.html} ({len(page.encode('utf-8')):,} bytes)")
    print("  Print to PDF from a browser; the target is 3 to 5 A4 pages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
