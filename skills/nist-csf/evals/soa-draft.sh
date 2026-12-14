#!/usr/bin/env bash
# BL-300. The ISO/IEC 27001:2022 Statement of Applicability DRAFT — `crosswalk soa` — on the
# fictional Fernbrook Profile the short report is built from.
#
# The Statement of Applicability is the document an ISO 27001 auditor reads first. This command
# drafts its skeleton from a CSF assessment and nothing else. The properties, each in the
# direction that would fail if the rule broke:
#
#   1. One row per Annex A control (93), in catalogue order, under a fixed header. The ISMS
#      clauses (4 to 10) are not SoA rows.
#   2. NO NORMATIVE TEXT. Every cell is the catalogue's own ID or its CAC-generated label, a
#      word from a closed evidence vocabulary, a CSF Subcategory ID, or an intake ID. Nothing
#      else can reach the file, so no ISO wording can either.
#   3. APPLICABILITY IS NEVER INFERRED. `applicable` and `justification` are blank on every row,
#      and asking the command to fill them is refused.
#   4. The evidence status is the lens's own: a published band, "withheld" where the lens
#      suppressed one, "not yet rated", or "assess directly" where CSF does not reach the
#      control. Never a percentage, never "compliant".
#   5. Read-only. The store is byte-identical afterwards, and an existing --out file (a SoA a
#      person may have started filling in) is never overwritten.
#   6. A lens with no Statement of Applicability (CIS, 800-53) is refused.
#   7. The disclaimer travels with the data: a `basis` column carries it on every row, so a
#      forwarded or spreadsheet-opened copy still says what it is; and when the CSV goes to
#      stdout, the summary and disclaimer go to stderr rather than nowhere.
set -u

PY="${PY:-$(command -v python3)}"
here="$(cd "$(dirname "$0")" && pwd)"
skill="$(cd "$here/.." && pwd)"
repo="$(cd "$skill/../.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

EXPECTED_CHECKS=18
checks=0
fails=0
ok()  { checks=$((checks + 1)); printf '  ok    %s\n' "$1"; }
bad() { checks=$((checks + 1)); fails=$((fails + 1)); printf '  FAIL  %s\n         %s\n' "$1" "$2"; }
eq()  { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected [$3], got [$2]"; fi; }

E="$skill/scripts/profile_analysis.py"
CAT="$skill/references/crosswalks/iso-27001-2022.catalog.json"
STORE="$repo/skills/board-pack/examples/brief/posture.csfp"
echo "soa-draft: $($PY -V 2>&1)"
cp "$STORE" "$work/posture.csfp"
before=$("$PY" -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$work/posture.csfp")

"$PY" "$E" crosswalk soa "$work/posture.csfp" --lens iso-27001-2022 --out "$work/soa.csv" >"$work/soa.out" 2>"$work/soa.err"
eq "the Fernbrook SoA draft is written (exit 0)" "$?" "0"

# One Python pass over the CSV answers properties 1, 2 and 4; each line it prints is a fact.
"$PY" - "$work/soa.csv" "$CAT" >"$work/facts" 2>&1 <<'PYEOF'
import csv, json, re, sys
rows = list(csv.reader(open(sys.argv[1], encoding="utf-8", newline="")))
cat = json.load(open(sys.argv[2], encoding="utf-8"))
annex = [c for c in cat["controls"] if c["groupingId"] != "CL"]
label = {c["id"]: c["label"] for c in cat["controls"]}
header, body = rows[0], rows[1:]
print("header", ",".join(header))
print("rows", len(body))
print("order", "same" if [r[0] for r in body] == [c["id"] for c in annex] else "different")
DISCLAIMER = "Derived from your NIST CSF assessment — not an audit or certification."
vocab = {"strong", "moderate", "weak", "minimal", "withheld", "not yet rated",
         "not reached by CSF: assess directly", "CSF Category level only: assess directly"}
stray = []
for r in body:
    cid, lab, app, just, ev, subs, intake, basis = r
    if basis != DISCLAIMER: stray.append(("basis", cid, basis))
    if label.get(cid) != lab: stray.append(("label", cid, lab))
    if ev not in vocab: stray.append(("evidenceStatus", cid, ev))
    for s in filter(None, subs.split(";")):
        if not re.fullmatch(r"[A-Z]{2}\.[A-Z]{2}-\d{2}", s): stray.append(("csf", cid, s))
    for s in filter(None, intake.split(";")):
        if not re.fullmatch(r"in-\d{4,}", s): stray.append(("intake", cid, s))
print("stray", len(stray), stray[:3])
print("blank", sum(1 for r in body if r[2] == "" and r[3] == ""))
print("withheld", sum(1 for r in body if r[4] == "withheld"))
print("direct", sum(1 for r in body if r[4].endswith("assess directly")))
print("banded", sum(1 for r in body if r[4] in ("strong", "moderate", "weak", "minimal")))
print("cited", sum(1 for r in body if r[6]))
print("basis", sum(1 for r in body if len(r) > 7 and r[7] == DISCLAIMER))
PYEOF
fact() { sed -n "s/^$1 //p" "$work/facts"; }

# ---- 1. shape ---------------------------------------------------------------------------
eq "the header is fixed" "$(fact header)" \
   "controlId,cacLabel,applicable,justification,evidenceStatus,csfSubcategories,intakeSources,basis"
eq "one row per Annex A control, no clause rows" "$(fact rows)" "93"
eq "rows are in catalogue order" "$(fact order)" "same"
# ---- 2. no normative text -----------------------------------------------------------------
eq "every cell is a catalogue ID or label, a vocabulary word, a CSF ID or an intake ID" "$(fact stray)" "0 []"
# ---- 3. applicability is never inferred ---------------------------------------------------
eq "applicable and justification are blank on all 93 rows" "$(fact blank)" "93"
"$PY" "$E" crosswalk soa "$work/posture.csfp" --lens iso-27001-2022 --out "$work/x.csv" --applicable yes >/dev/null 2>&1
eq "asking it to fill 'applicable' is refused" "$?$([ -e "$work/x.csv" ] && echo ' written')" "1"
"$PY" "$E" crosswalk soa "$work/posture.csfp" --lens iso-27001-2022 --out "$work/y.csv" --justification "in scope" >/dev/null 2>&1
eq "asking it to fill 'justification' is refused" "$?$([ -e "$work/y.csv" ] && echo ' written')" "1"
# ---- 4. the lens's own evidence status --------------------------------------------------
# Fernbrook: 7 controls banded and 21 withheld across the whole lens (coverage says so); the
# Annex A share of those, plus the 28 outside CSF and 3 Category-only, which all sit in Annex A.
eq "banded controls match the lens (Annex A only)" "$(fact banded)" \
   "$("$PY" "$E" crosswalk coverage "$work/posture.csfp" --lens iso-27001-2022 --json | "$PY" -c '
import json,sys; c=json.load(sys.stdin)
print(sum(1 for x in c["controls"] if x["groupingId"]!="CL" and x["score"] is not None))')"
eq "withheld controls match the lens (Annex A only)" "$(fact withheld)" \
   "$("$PY" "$E" crosswalk coverage "$work/posture.csfp" --lens iso-27001-2022 --json | "$PY" -c '
import json,sys; c=json.load(sys.stdin)
print(sum(1 for x in c["controls"] if x["groupingId"]!="CL" and x["bandSuppressed"]))')"
eq "controls CSF does not reach say assess directly (28 outside + 3 Category-only, less clauses)" \
   "$(fact direct)" \
   "$("$PY" "$E" crosswalk coverage "$work/posture.csfp" --lens iso-27001-2022 --json | "$PY" -c '
import json,sys; c=json.load(sys.stdin)["completeness"]
print(sum(1 for x in c["controlsOutsideCSF"]+c["controlsCategoryOnly"] if not x.startswith("Clause")))')"
if grep -qiE '%|percent|compliant' "$work/soa.csv" "$work/soa.out"; then
  bad "no percentage and no 'compliant' in the file or the summary" "$(grep -iE '%|percent|compliant' "$work/soa.csv" "$work/soa.out" | head -2)"
else ok "no percentage and no 'compliant' in the file or the summary"; fi
grep -q "not an audit or certification" "$work/soa.out" \
  && ok "the summary carries the lens disclaimer" || bad "the summary carries the lens disclaimer" "$(cat "$work/soa.out")"
# ---- 5. read-only, and never over a started SoA -----------------------------------------
after=$("$PY" -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$work/posture.csfp")
eq "the store is byte-identical afterwards" "$after" "$before"
echo "controlId,applicable" > "$work/started.csv"; echo "A.5.1,yes" >> "$work/started.csv"
"$PY" "$E" crosswalk soa "$work/posture.csfp" --lens iso-27001-2022 --out "$work/started.csv" >/dev/null 2>&1
eq "an existing --out file is refused and left as it was" "$? $(tail -1 "$work/started.csv")" "1 A.5.1,yes"
# ---- 7. the disclaimer travels with the data -------------------------------------------
eq "every row carries the not-an-audit disclaimer in its basis column" "$(fact basis)" "93"
"$PY" "$E" crosswalk soa "$work/posture.csfp" --lens iso-27001-2022 >"$work/stdout.csv" 2>"$work/stdout.err"
if grep -q "not an audit or certification" "$work/stdout.err" && head -1 "$work/stdout.csv" | grep -q '^controlId,'; then
  ok "to stdout, the CSV stays clean and the disclaimer goes to stderr"
else bad "to stdout, the CSV stays clean and the disclaimer goes to stderr" "stderr: $(head -c 200 "$work/stdout.err")"; fi
# ---- 6. only ISO 27001 has a SoA --------------------------------------------------------
"$PY" "$E" crosswalk soa "$work/posture.csfp" --lens cis-8.1 --out "$work/cis.csv" >/dev/null 2>&1
eq "a lens with no Statement of Applicability is refused" "$?$([ -e "$work/cis.csv" ] && echo ' written')" "1"

if [ "$checks" -ne "$EXPECTED_CHECKS" ]; then
  echo "soa-draft: ran $checks checks, expected $EXPECTED_CHECKS"; exit 1
fi
if [ "$fails" -gt 0 ]; then echo "soa-draft: $fails of $checks checks FAILED"; exit 1; fi
echo "soa-draft: all $checks checks passed"
