#!/usr/bin/env python3
"""ISO/IEC 27001 certification walkthrough — the page to talk a company through certification.

Consumes `profile_analysis.py crosswalk walkthrough <store> --lens iso-27001-2022 --out walk.json`
and renders the management clauses (4 to 10) in the nine steps a certification conversation
takes, with the Statement of Applicability draft's counts at its step:

    python3 render_iso_walkthrough.py --in walk.json --out walk.html [--offline]

Written for Darren (2026-12-14): interviewing with or onboarding to a company that wants ISO
certification, he needs to pivot to this conversation and walk it step by step.

What this page will not do, each for a stated reason (pinned by evals/iso-walkthrough.sh):

- Compute anything. Every evidence word, record phrase and count is the engine's, which takes
  them from `crosswalk clauses` and `crosswalk soa`. The page and the two CSVs cannot disagree.
- Draw a page with a hole in it. A walkthrough that does not place every management clause in
  the catalogue exactly once is refused (exit 1) and nothing is written.
- Say anything is met, ready or certified, or print a percentage or a score. A count of records
  is not a judgement that a clause is fulfilled; the certification body makes that judgement.
- Show ISO wording. Labels are CAC paraphrases; identifiers are given so the reader can look up
  the text in their own licensed copy.

Exit 1 is a refusal, 2 a usage error, 0 success (CAC-EN-1).
"""
import argparse
import json
import os
import sys

import _common as c

CATALOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "references",
                       "crosswalks", "iso-27001-2022.catalog.json")

# The words the engine writes, shown as they are. Kept here only to choose a chip style.
DIRECT = "no toolkit record: evidence directly"


def css() -> str:
    return f"""
.intro p{{margin:0 0 8px}} .intro p:last-child{{margin:0}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px}}
.tile{{background:{c.WB_SURF};border:1px solid {c.WB_LINE};border-radius:10px;padding:12px 14px}}
.tile .n{{font-family:'Space Grotesk',system-ui,sans-serif;font-size:24px;font-weight:600;
  line-height:1.1}}
.tile .k{{color:{c.SLATE};font-size:12px;margin-top:4px}}
.step{{background:{c.WB_SURF};border:1px solid {c.WB_LINE};border-left:3px solid {c.PATINA};
  border-radius:10px;padding:14px 16px;margin-bottom:14px}}
.step h2{{font-size:16px;margin-bottom:10px}}
.step h2 .num{{color:{c.SLATE};font-weight:500;margin-right:6px}}
.cl{{display:grid;grid-template-columns:110px minmax(0,2fr) minmax(0,1.3fr) minmax(0,2fr);
  gap:4px 14px;padding:8px 0;border-top:1px solid {c.WB_LINE};font-size:13px}}
.cl.head{{border-top:none;padding-top:0;color:{c.SLATE};font-size:11.5px;font-weight:600;
  text-transform:uppercase;letter-spacing:.04em}}
.cl .id{{font-family:'IBM Plex Mono',ui-monospace,monospace;font-size:12px;font-weight:600}}
.cl .rec,.cl .ev{{overflow-wrap:anywhere}}
.cl .rec.direct{{font-weight:600}}
.gather{{margin:10px 0 0;padding:10px 12px;background:{c.WB};border-radius:8px;font-size:13px}}
.gather b{{display:block;font-size:11.5px;text-transform:uppercase;letter-spacing:.04em;
  color:{c.SLATE};margin-bottom:4px}}
.gather ul{{margin:0;padding-left:18px}}
.soa{{margin:10px 0 0}}
@media (max-width:760px){{
  .cl{{grid-template-columns:minmax(0,1fr)}}
  .cl.head{{display:none}}
  .cl .ev::before{{content:"Evidence from CSF: ";color:{c.SLATE}}}
  .cl .rec::before{{content:"Toolkit records: ";color:{c.SLATE};font-weight:400}}
}}
@media print{{.step{{break-inside:avoid}}}}
"""


def refuse(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(1)


def check(walk: dict) -> None:
    """Refuse a walkthrough that is not one, or that drops or repeats a management clause."""
    if not isinstance(walk, dict) or walk.get("kind") != "iso-27001-walkthrough":
        refuse("this is not the output of `profile_analysis.py crosswalk walkthrough`.")
    with open(CATALOG, encoding="utf-8") as f:
        want = [x["id"] for x in json.load(f)["controls"] if x.get("groupingId") == "CL"]
    seen = [cl.get("id") for st in walk.get("steps") or [] for cl in st.get("clauses") or []]
    lost = [x for x in want if x not in seen]
    twice = sorted({x for x in seen if seen.count(x) > 1})
    extra = [x for x in seen if x not in want]
    if lost or twice or extra:
        refuse(f"the walkthrough must place every ISO 27001 management clause exactly once; "
               f"missing {lost or 'none'}, repeated {twice or 'none'}, unknown {extra or 'none'}. "
               f"Regenerate it with `crosswalk walkthrough` rather than editing it.")


def tile(n, k: str) -> str:
    return f'<div class="tile"><div class="n">{c.esc(n)}</div><div class="k">{c.esc(k)}</div></div>'


def step_html(i: int, st: dict, walk: dict) -> str:
    parts = [f'<section class="step" id="step-{c.esc(st["id"])}">'
             f'<h2><span class="num">Step {i}.</span>{c.esc(st["title"])}</h2>']
    if st.get("clauses"):
        rows = ['<div class="cl head"><div>Clause</div><div>What it asks for (CAC label)</div>'
                '<div>Evidence from CSF</div><div>Toolkit records</div></div>']
        for cl in st["clauses"]:
            direct = " direct" if cl["toolkitRecords"] == DIRECT else ""
            rows.append(f'<div class="cl"><div class="id">{c.esc(cl["id"])}</div>'
                        f'<div>{c.esc(cl["label"])}</div>'
                        f'<div class="ev">{c.esc(cl["evidenceStatus"])}</div>'
                        f'<div class="rec{direct}">{c.esc(cl["toolkitRecords"])}</div></div>')
        parts.append("".join(rows))
    soa = st.get("soa")
    if soa:
        parts.append(
            '<p class="muted" style="margin:10px 0 6px">The Statement of Applicability draft '
            '(<span class="mono">crosswalk soa</span>) lists every Annex A control. Applicable '
            'and justification are blank on every row: a person decides them.</p>'
            '<div class="tiles soa">'
            + tile(soa["controls"], "Annex A controls in the draft")
            + tile(soa["banded"], "carry a band derived from the CSF assessment")
            + tile(soa["withheld"], "withheld as too thinly rated to band")
            + tile(soa["notYetRated"], "not yet rated")
            + tile(soa["assessDirectly"], "not reached by CSF: assess directly")
            + '</div>')
    if st.get("summary"):
        sm = walk["summary"]
        parts.append(
            '<p style="margin:0 0 8px">Before a certification body is engaged, this is where '
            'the walkthrough leaves things:</p><div class="tiles">'
            + tile(sm["clauses"], "management clauses walked through")
            + tile(sm["noToolkitRecord"], "with no toolkit record, to evidence directly")
            + tile(sm["withNotChecked"], "naming a register that was not given")
            + '</div>')
    if st.get("missing"):
        label = "Note" if st.get("summary") else "Still to gather"
        items = "".join(f"<li>{c.esc(m)}</li>" for m in st["missing"])
        parts.append(f'<div class="gather"><b>{label}</b><ul>{items}</ul></div>')
    parts.append("</section>")
    return "".join(parts)


def render(walk: dict, offline: bool) -> str:
    name = walk.get("profileName") or "(unnamed Profile)"
    meta = [f"<b>{c.esc(name)}</b>"]
    if walk.get("owner"):
        meta.append(c.esc(walk["owner"]))
    fw = f'{walk.get("frameworkName") or ""}'.strip()
    if fw:
        meta.append(f'<span class="tag">{c.esc(fw)}</span>')
    steps = walk.get("steps") or []
    sm = walk["summary"]
    sub = (f'As of {c.esc(walk.get("asOf"))} ({c.esc(walk.get("asOfZone") or "UTC")}) &middot; '
           f'{len(steps)} steps &middot; {sm["clauses"]} management clauses')
    head = (f'<header><div class="hwrap"><div class="brand"><div class="mark"></div><div>'
            f'<div class="eyebrow">Cyber Aware Creations · ISO/IEC 27001</div>'
            f'<h1>Certification walkthrough</h1></div></div>'
            f'<div class="hmeta">{"<br>".join(meta)}</div></div>'
            f'<div class="sub">{sub}</div></header>')
    checked = ", ".join(walk.get("registersChecked") or []) or "none"
    unchecked = ", ".join(walk.get("registersNotChecked") or []) or "none"
    intro = (
        '<section><div class="card intro">'
        '<p>The ISO/IEC 27001 management clauses (4 to 10), in the order a certification '
        'conversation takes them. For each clause: what the CSF assessment can say about it, and '
        'which toolkit register holds records bearing on it.</p>'
        f'<p class="muted">Registers read for this page: {c.esc(checked)}. Not given, so shown '
        f'as not checked: {c.esc(unchecked)}. A count of records is not a judgement that a '
        f'clause is fulfilled; the certification body makes that judgement against the '
        f'standard.</p>'
        f'<p class="muted">{c.esc(walk.get("disclaimer") or "")} Labels are '
        f'{c.esc(walk.get("labelSource") or "CAC paraphrases")}: bring your own copy of the '
        f'standard.</p></div></section>')
    body = (head + "<main>" + c.band("Cyber Aware Creations", "ISO walkthrough") + intro
            + "".join(step_html(i, st, walk) for i, st in enumerate(steps, 1))
            + "</main>"
            + f'<footer>{c.esc(name)} &middot; {c.esc(walk.get("disclaimer") or "")}</footer>')
    return c.page(f"{name} — ISO 27001 certification walkthrough", css(), body, offline)


def main(argv) -> int:
    p = argparse.ArgumentParser(description="ISO/IEC 27001 certification walkthrough page")
    p.add_argument("--in", dest="infile", required=True, metavar="FILE",
                   help="walk.json from `profile_analysis.py crosswalk walkthrough`")
    p.add_argument("--out", default="iso-walkthrough.html", metavar="FILE")
    p.add_argument("--offline", action="store_true",
                   help="omit the Google Fonts links so the file makes no external request")
    a = p.parse_args(argv)
    try:
        with open(a.infile, encoding="utf-8") as f:
            walk = json.load(f)
    except (OSError, ValueError) as exc:
        refuse(f"cannot read {a.infile}: {exc}")
    check(walk)
    doc = render(walk, a.offline)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"wrote {a.out} ({len(doc):,} bytes) — {len(walk['steps'])} steps, "
          f"{walk['summary']['clauses']} management clauses")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
