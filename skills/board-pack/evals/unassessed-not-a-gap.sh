#!/usr/bin/env bash
# BL-295. An outcome nobody has rated is NOT an outcome rated 0, and it is not a gap.
#
# The 2026-12-10 diagnostic dry run (fictional company, 14 of 106 CSF Subcategories rated)
# found the same misreading at three hops in a row:
#
#   1. `nist-csf export-gaps` wrote every UNRATED Subcategory with `current_tier` 0 — 104 rows
#      where 12 were real gaps. The only trace of the difference was the word "unassessed"
#      buried in the note column.
#   2. `risk-register import-gaps` took that 0 at face value and wrote "CSF rating 0 → 2" on
#      ninety-two risks nobody had looked at, flooding the register.
#   3. `board-pack` repeated it as the posture headline: "104 outcomes short of target".
#
# A part-done assessment is the NORMAL state of a diagnostic in its first weeks, so this is
# not an edge case: it is the shape every new engagement has. Each hop is tested here on the
# same profile, because a fix at one hop that the next hop undoes is not a fix.
#
# The properties:
#
#   1. export-gaps, by default, exports rated gaps only: 12 rows, none unassessed.
#   2. --include-unassessed adds the 92 back with `current_tier` EMPTY — never 0 — and a note
#      that says unassessed.
#   3. import-gaps skips a row with an empty `current_tier`, says how many it skipped, and
#      never writes "CSF rating 0" for a Subcategory nobody rated. A CSV from an older
#      exporter (0 plus an "unassessed" note) is read the same way.
#   4. A row genuinely rated 0 still imports, and still says "CSF rating 0". The fix must not
#      turn a real zero into an absence — that is the same error in the other direction.
#   5. The pack counts outcomes short of target among ASSESSED outcomes only (12), and states
#      the not-yet-assessed outcomes as their own figure (92), beside the assessed count (14).
set -u

PY="${PY:-$(command -v python3)}"
here="$(cd "$(dirname "$0")" && pwd)"
skill="$(cd "$here/.." && pwd)"
skills="$(cd "$skill/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

EXPECTED_CHECKS=16
checks=0
fails=0
ok()  { checks=$((checks + 1)); printf '  ok    %s\n' "$1"; }
bad() { checks=$((checks + 1)); fails=$((fails + 1)); printf '  FAIL  %s\n         %s\n' "$1" "$2"; }
eq()  { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected [$3], got [$2]"; fi; }

CSF="$PY $skills/nist-csf/scripts/profile_analysis.py"
RR="$PY $skills/risk-register/scripts/score_register.py"
A="$PY $skill/scripts/assemble_pack.py"
echo "unassessed-not-a-gap: $($PY -V 2>&1)"

# ---- Fixture: a fictional profile, 14 of 106 rated, 12 of those short of target --------
cd "$work" || exit 1
$CSF init --name "Unrated Outcomes Co (fictional)" --out p.csfp --owner fixture >/dev/null || {
  echo "unassessed-not-a-gap: FIXTURE FAILED — init"; exit 1; }
$CSF quickstart-target p.csfp --level 2 --rationale fixture >/dev/null || {
  echo "unassessed-not-a-gap: FIXTURE FAILED — quickstart-target"; exit 1; }
GAPS="GV.RM-02 GV.OC-03 PR.AA-01 PR.AA-03 PR.AA-05 PR.DS-11 ID.AM-01 ID.AM-02 DE.CM-01 RS.MA-01 RC.RP-01 GV.PO-01"
MET="PR.PS-06 GV.SC-04"
# shellcheck disable=SC2086
$CSF intake add p.csfp --label "fixture interviews" --subjects $GAPS $MET \
  --source-date 2026-12-10 --recorded-by fixture >/dev/null || {
  echo "unassessed-not-a-gap: FIXTURE FAILED — intake add"; exit 1; }
n=0
for s in $GAPS; do
  r=$(( n % 2 )); n=$((n + 1))
  $CSF set p.csfp "$s" --current "$r" --source in-0001 --confirmed-by fixture \
    --rationale fixture >/dev/null || { echo "unassessed-not-a-gap: FIXTURE FAILED — rate $s"; exit 1; }
done
for s in $MET; do
  $CSF set p.csfp "$s" --current 3 --source in-0001 --confirmed-by fixture \
    --rationale fixture >/dev/null || { echo "unassessed-not-a-gap: FIXTURE FAILED — rate $s"; exit 1; }
done

# ---- 1. export-gaps default -----------------------------------------------------------
$CSF export-gaps p.csfp --out default.csv >/dev/null 2>&1
rows() { "$PY" -c 'import csv,sys; print(len(list(csv.DictReader(open(sys.argv[1])))))' "$1" 2>/dev/null; }
eq "export-gaps exports the 12 rated gaps and nothing else by default" "$(rows default.csv)" "12"
eq "no default row carries an unassessed note" \
   "$(grep -c 'unassessed' default.csv 2>/dev/null)" "0"

# ---- 2. --include-unassessed ----------------------------------------------------------
$CSF export-gaps p.csfp --include-unassessed --out all.csv >/dev/null 2>&1
eq "--include-unassessed adds the 92 unrated outcomes back (104 rows)" "$(rows all.csv)" "104"
eq "every unassessed row has an EMPTY current_tier, never 0" \
   "$("$PY" -c '
import csv,sys
r=[x for x in csv.DictReader(open(sys.argv[1])) if "unassessed" in x["note"]]
print(len(r), sum(1 for x in r if x["current_tier"] == ""))' all.csv 2>/dev/null)" "92 92"
eq "and a rated 0 is still written as 0" \
   "$("$PY" -c '
import csv,sys
print(sum(1 for x in csv.DictReader(open(sys.argv[1])) if x["current_tier"] == "0"))' all.csv 2>/dev/null)" "6"

# ---- 3 and 4. import-gaps -------------------------------------------------------------
$RR init r.rr --client "Unrated Outcomes Co (fictional)" --assessor fixture >/dev/null 2>&1
out=$($RR import-gaps all.csv --into r.rr --write 2>&1)
risks() { "$PY" -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["risks"]))' "$1" 2>/dev/null; }
eq "import-gaps adds the 12 rated gaps only" "$(risks r.rr)" "12"
case "$out" in
  *"92"*"unassessed"*|*"unassessed"*"92"*) ok "and says it skipped 92 unassessed rows" ;;
  *) bad "and says it skipped 92 unassessed rows" "output was: $out" ;;
esac
eq "no risk is written for a Subcategory nobody rated" \
   "$("$PY" -c '
import json,sys
rated=set(sys.argv[2].split())
print(sorted(r["csfSubcategoryId"] for r in json.load(open(sys.argv[1]))["risks"]
             if r["csfSubcategoryId"] not in rated))' r.rr "$GAPS" 2>/dev/null)" "[]"
eq "a genuinely rated 0 still says CSF rating 0 (six of them)" \
   "$("$PY" -c '
import json,sys
print(sum(1 for r in json.load(open(sys.argv[1]))["risks"] if "CSF rating 0 " in (r.get("notes") or "")))' r.rr 2>/dev/null)" "6"

# The preview path counts the same way — a preview that disagrees with --write is a second
# answer to one question.
pv=$($RR import-gaps all.csv 2>&1 >/dev/null)
case "$pv" in
  *"92"*"unassessed"*|*"unassessed"*"92"*) ok "the preview reports the same 92 skipped" ;;
  *) bad "the preview reports the same 92 skipped" "stderr was: $pv" ;;
esac

# A CSV written by the exporter BEFORE this fix: unassessed rows carry 0 plus the note.
"$PY" - all.csv legacy.csv <<'PYEOF'
import csv, sys
rows = list(csv.DictReader(open(sys.argv[1])))
for r in rows:
    if r["current_tier"] == "":
        r["current_tier"] = "0"
with open(sys.argv[2], "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
PYEOF
$RR init legacy.rr --client "Unrated Outcomes Co (fictional)" --assessor fixture >/dev/null 2>&1
$RR import-gaps legacy.csv --into legacy.rr --write >/dev/null 2>&1
eq "a pre-fix CSV (0 plus an unassessed note) is read the same way: 12 risks" "$(risks legacy.rr)" "12"
eq "and none of them says CSF rating 0 for an unrated outcome" \
   "$("$PY" -c '
import json,sys
rated=set(sys.argv[2].split())
print(sum(1 for r in json.load(open(sys.argv[1]))["risks"] if r["csfSubcategoryId"] not in rated))' legacy.rr "$GAPS" 2>/dev/null)" "0"

# ---- 5. The pack ----------------------------------------------------------------------
cat > m.json <<JSON
{"manifestVersion": 1, "client": "Unrated Outcomes Co (fictional)",
 "period": "BL-295 regression", "asOf": "2026-12-10", "audience": "board",
 "sections": [{"section": "posture", "store": "$work/p.csfp"}]}
JSON
$A assemble m.json --out pack.json >/dev/null 2>&1
fig() { "$PY" -c '
import json,sys
p=json.load(open(sys.argv[1]))
print(next((h["value"] for h in p.get("headlines") or [] if h["section"]=="posture" and h["label"]==sys.argv[2]), "absent"))' pack.json "$1" 2>/dev/null; }
eq "the pack counts outcomes short of target among assessed outcomes only" \
   "$(fig 'outcomes short of target')" "12"
eq "and states the not-yet-assessed outcomes as their own figure" \
   "$(fig 'outcomes not yet assessed')" "92"
eq "beside the assessed count" "$(fig 'outcomes assessed')" "14"
# The rendered page, not only the JSON: a figure the pack carries and the page drops is a
# figure a board never sees.
(cd "$skill/renderers" && "$PY" render_pack.py --in "$work/pack.json" --html "$work/pack.html" \
   --pptx "$work/pack.pptx" >/dev/null 2>&1)
"$PY" - "$work/pack.html" > tiles.txt 2>/dev/null <<'PYEOF'
import html, re, sys
t = html.unescape(re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="utf-8").read()))
t = re.sub(r"\s+", " ", t)
print("92 outcomes not yet assessed" in t or "92 Outcomes not yet assessed" in t,
      bool(re.search(r"\b104\b", t)))
PYEOF
eq "the rendered page states the 92 not yet assessed and never says 104" \
   "$(cat tiles.txt 2>/dev/null)" "True False"

if [ "$checks" -ne "$EXPECTED_CHECKS" ]; then
  echo "unassessed-not-a-gap: ran $checks checks, expected $EXPECTED_CHECKS — a check vanished or was added without updating EXPECTED_CHECKS"
  exit 1
fi
if [ "$fails" -gt 0 ]; then
  echo "unassessed-not-a-gap: $fails of $checks checks FAILED"; exit 1
fi
echo "unassessed-not-a-gap: all $checks checks passed"
