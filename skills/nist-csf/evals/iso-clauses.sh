#!/usr/bin/env bash
# ISO/IEC 27001:2022 management clauses 4 to 10 — `crosswalk clauses` — on the fictional
# Fernbrook stores the short report is built from (Darren, 2026-12-14: the clauses belong in the
# workflow, because an ISO certification conversation walks through them first).
#
# The properties, each in the direction that would fail if the rule broke:
#
#   1. One row per management clause (26), in catalogue order, under a fixed header; no Annex A
#      control appears (those are the SoA's).
#   2. NO NORMATIVE TEXT. Every cell is the catalogue's own ID or CAC label, a word from the
#      lens's closed evidence vocabulary, a CSF ID, an intake ID, a toolkit-record phrase of a
#      fixed shape, or the disclaimer.
#   3. COUNTS, NOT CLAIMS. A clause's toolkit records say how many records a register holds
#      ("risk-register: 12 risks"), "none recorded", "not checked" when the register was not
#      given, or "no toolkit record: evidence directly". Never met, covered, compliant or ready.
#   4. Read-only; an existing --out is never overwritten; only the ISO 27001 lens has clauses.
set -u

PY="${PY:-$(command -v python3)}"
here="$(cd "$(dirname "$0")" && pwd)"
skill="$(cd "$here/.." && pwd)"
repo="$(cd "$skill/../.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

EXPECTED_CHECKS=15
checks=0
fails=0
ok()  { checks=$((checks + 1)); printf '  ok    %s\n' "$1"; }
bad() { checks=$((checks + 1)); fails=$((fails + 1)); printf '  FAIL  %s\n         %s\n' "$1" "$2"; }
eq()  { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected [$3], got [$2]"; fi; }

E="$skill/scripts/profile_analysis.py"
CAT="$skill/references/crosswalks/iso-27001-2022.catalog.json"
X="$repo/skills/board-pack/examples/brief"
echo "iso-clauses: $($PY -V 2>&1)"
for f in posture.csfp risks.rr policies.pol exceptions.exc vendors.vnd context.biz; do cp "$X/$f" "$work/"; done
sum() { "$PY" -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"; }
before=$(sum "$work/posture.csfp")

"$PY" "$E" crosswalk clauses "$work/posture.csfp" --lens iso-27001-2022 --out "$work/cl.csv" \
  --risk "$work/risks.rr" --policy "$work/policies.pol" --exceptions "$work/exceptions.exc" \
  --vendor "$work/vendors.vnd" --context "$work/context.biz" >"$work/cl.out" 2>"$work/cl.err"
eq "the Fernbrook clause checklist is written (exit 0)" "$?" "0"
"$PY" "$E" crosswalk clauses "$work/posture.csfp" --lens iso-27001-2022 --out "$work/bare.csv" >/dev/null 2>&1

"$PY" - "$work/cl.csv" "$work/bare.csv" "$CAT" >"$work/facts" 2>&1 <<'PYEOF'
import csv, json, re, sys
rows = list(csv.reader(open(sys.argv[1], encoding="utf-8", newline="")))
bare = {r[0]: r for r in csv.reader(open(sys.argv[2], encoding="utf-8", newline=""))}
cat = json.load(open(sys.argv[3], encoding="utf-8"))
clauses = [c for c in cat["controls"] if c["groupingId"] == "CL"]
label = {c["id"]: c["label"] for c in cat["controls"]}
header, body = rows[0], rows[1:]
by = {r[0]: r for r in body}
DISC = "Derived from your NIST CSF assessment — not an audit or certification."
vocab = {"strong", "moderate", "weak", "minimal", "withheld", "not yet rated",
         "not reached by CSF: assess directly", "CSF Category level only: assess directly"}
rec = re.compile(r"(no toolkit record: evidence directly"
                 r"|([a-z-]+: (\d+ [a-z ]+|none recorded|not checked))(; [a-z-]+: (\d+ [a-z ]+|none recorded|not checked))*)")
stray = []
for r in body:
    cid, lab, ev, subs, intake, recs, basis = r
    if label.get(cid) != lab: stray.append(("label", cid))
    if ev not in vocab: stray.append(("status", cid, ev))
    if not rec.fullmatch(recs): stray.append(("records", cid, recs))
    if basis != DISC: stray.append(("basis", cid))
    for s in filter(None, subs.split(";")):
        if not re.fullmatch(r"[A-Z]{2}\.[A-Z]{2}-\d{2}", s): stray.append(("csf", cid, s))
    for s in filter(None, intake.split(";")):
        if not re.fullmatch(r"in-\d{4,}", s): stray.append(("intake", cid, s))
print("header", ",".join(header))
print("rows", len(body))
print("order", "same" if [r[0] for r in body] == [c["id"] for c in clauses] else "different")
print("stray", len(stray), stray[:3])
print("c612", by.get("Clause 6.1.2", [""] * 7)[5])
print("c613", by.get("Clause 6.1.3", [""] * 7)[5])
print("c91", by.get("Clause 9.1", [""] * 7)[5])
print("c92", by.get("Clause 9.2", [""] * 7)[5])
print("bare612", bare.get("Clause 6.1.2", [""] * 7)[5])
PYEOF
fact() { sed -n "s/^$1 //p" "$work/facts"; }

eq "the header is fixed" "$(fact header)" \
   "controlId,cacLabel,evidenceStatus,csfSubcategories,intakeSources,toolkitRecords,basis"
eq "one row per management clause (26), no Annex A rows" "$(fact rows)" "26"
eq "rows are in catalogue order" "$(fact order)" "same"
eq "every cell is a catalogue ID or label, a vocabulary word or phrase, an ID, or the disclaimer" "$(fact stray)" "0 []"
eq "risk assessment (6.1.2) counts the risk register's records" "$(fact c612)" "risk-register: 12 risks"
eq "risk treatment (6.1.3) counts risks and exceptions" "$(fact c613)" \
   "risk-register: 12 risks; exceptions-register: 1 exceptions and acceptances"
eq "a register that was not given says not checked (metrics, 9.1)" "$(fact c91)" "metrics-register: not checked"
eq "a clause no register holds says evidence directly (internal audit, 9.2)" "$(fact c92)" "no toolkit record: evidence directly"
eq "with no registers given, every mapped clause says not checked" "$(fact bare612)" "risk-register: not checked"
if grep -qiwE '%|percent|compliant|compliance|met|covered|satisfied|ready|conforms?' "$work/cl.csv" "$work/cl.out"; then
  bad "no percentage and no met, covered, compliant or ready" "$(grep -oiwE '%|percent|compliant|compliance|met|covered|satisfied|ready|conforms?' "$work/cl.csv" "$work/cl.out" | head -3)"
else ok "no percentage and no met, covered, compliant or ready"; fi
eq "the store is byte-identical afterwards" "$(sum "$work/posture.csfp")" "$before"
echo "controlId,note" > "$work/started.csv"; echo "Clause 9.2,audit booked" >> "$work/started.csv"
"$PY" "$E" crosswalk clauses "$work/posture.csfp" --lens iso-27001-2022 --out "$work/started.csv" >/dev/null 2>&1
eq "an existing --out file is refused and left as it was" "$? $(tail -1 "$work/started.csv")" "1 Clause 9.2,audit booked"
"$PY" "$E" crosswalk clauses "$work/posture.csfp" --lens 800-53-r5 --out "$work/x.csv" >/dev/null 2>&1
eq "a lens with no ISO management clauses is refused" "$?$([ -e "$work/x.csv" ] && echo ' written')" "1"
"$PY" "$E" crosswalk clauses "$work/posture.csfp" --lens iso-27001-2022 --out "$work/y.csv" --risk "$work/policies.pol" >/dev/null 2>&1
eq "a store of the wrong register is refused" "$?$([ -e "$work/y.csv" ] && echo ' written')" "1"

if [ "$checks" -ne "$EXPECTED_CHECKS" ]; then
  echo "iso-clauses: ran $checks checks, expected $EXPECTED_CHECKS"; exit 1
fi
if [ "$fails" -gt 0 ]; then echo "iso-clauses: $fails of $checks checks FAILED"; exit 1; fi
echo "iso-clauses: all $checks checks passed"
