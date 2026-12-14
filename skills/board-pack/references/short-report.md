# The short report — a diagnostic, or the first 90 days (BL-294)

The full board pack is the document for a board that meets quarterly. It is too heavy for the
first conversation after a diagnostic, or with a new employer: the 2026-12-10 dry run on a
fictional company ran to 21 slides with one section translated. The short report renders the
**same assembled `pack.json`** as a capped document of 3 to 5 printed pages. Every producer,
audience rule, provenance stamp and refusal is the full pack's own.

```bash
python3 scripts/assemble_pack.py assemble examples/brief/brief.manifest.json --out pack.json
python3 renderers/render_short_report.py --in pack.json --html short-report.html
```

The worked example in `examples/brief/` is a **fictional** company, Fernbrook Health Data, Inc.
`examples/brief/build.sh` rebuilds its stores from nothing.

## Manifest keys

All three are optional. A manifest without `mode` assembles exactly as before, and the pack
carries no `brief` block.

| Key | Shape | Meaning |
|---|---|---|
| `mode` | `"diagnostic"` or `"new-role"` | Sets the title: "Security diagnostic" or "First 90 days". Content rules are identical. |
| `plan` | path to a `plan.json` sidecar | The 30/60/90 plan. See below. |
| `certifications` | list of `{framework, target, source}` | Up to two certification targets. `framework` is one of `iso-27001-2022`, `soc2`, `hitrust`, `cmmc-l2`, `iso-42001`, `other`. `target` is free text ("Type II by Q3 2027"). `source` says who committed it, to whom. All three are required. |

## The sections, and their caps

| Section | Cap | Source |
|---|---|---|
| In brief | one paragraph | the through-line, else the risk section's executive summary |
| Decisions needed | 3 | the pack's consolidated decisions, board altitude first |
| Top risks above appetite | 5 | translated text only, for the risks the register marks over appetite |
| Where the program stands | — | posture headlines: assessed, short of target among assessed, and **not yet assessed shown separately** |
| Escalations from third parties, AI and exceptions | 6 | the producers' own escalations, worded as they wrote them |
| Certification path | 2 targets | see below |
| 30 / 60 / 90 | sized by capacity, not count | `plan.json` |

A capped list says how many it left out and where they are. A section with no translation is
omitted with a one-line "Not yet written" note — never placeholder prose.

## `plan.json`

```json
{"planVersion": 2,
 "capacity": {"30": {"CTO": 6, "Fractional CISO": 8}},
 "items": [{"phase": "30", "action": "Restore the patient data store once, end to end.",
            "cites": ["R-010", "PR.DS-11", "A.8.13"],
            "owner": "CTO", "effortDays": 4}]}
```

**Every item must cite something the pack holds**, or the renderer refuses the whole report
(exit 1, nothing written). Citable identifiers are read from the producers: risk IDs, exception,
arrangement and deployment IDs, the subjects of escalations, CSF Subcategories that are **rated**
below Target (an unrated outcome is not a finding), and the control IDs of any certification
lens.

**Every item names an `owner` and an `effortDays`** (person-days, above 0), or the report is
refused: an item nobody owns or sized cannot be checked against anything.

**The plan is sized by capacity, not by a count of items** (Darren, 2026-12-14). `capacity`
gives, for each phase, the person-days each owner has. Under each phase the report shows every
owner's planned days against what they have. An owner planned beyond capacity, or with no
capacity declared, is **flagged in red with both numbers, never refused**: a plan that does not
fit is something the reader needs to see, and only a person can decide what gives. A phase with
no `capacity` at all says it can't be checked against what's available. There is no limit on
the number of items, so a long plan makes a longer report.

## Certification path

For each target, readiness is shown from the **existing** `nist-csf crosswalk coverage --json`
lens where one exists — today `iso-27001-2022` only. The counts are the ones the lens already
reports: controls with a published band, controls withheld as too thinly rated, controls whose
CSF outcomes are not yet rated, controls no CSF Subcategory reaches ("assess directly against the
standard", with the ISMS management clauses 4 to 10 counted among them), and controls reached
only at Category grain. The lens's own disclaimer is carried verbatim.

**Never a percentage, and never "compliant" or "ready".** Where no lens exists (SOC 2, HITRUST,
CMMC, ISO 42001, other) the report prints one line: "No CSF crosswalk for this framework yet.
Readiness must be assessed directly." `800-53-r5` is not offered as a CMMC lens: it is related,
never readiness.

Verified by `evals/short-report.sh`.
