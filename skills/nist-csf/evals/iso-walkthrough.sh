#!/usr/bin/env bash
# ISO/IEC 27001:2022 certification walkthrough — `crosswalk walkthrough` and
# render_iso_walkthrough.py — on the fictional Fernbrook stores the short report is built from.
# Darren, 2026-12-14: "I need to be able to pivot and walk through ISO certification" with a
# company he is interviewing with or onboarding to. This is the page he walks them through.
#
# The properties, each in the direction that would fail if the rule broke:
#
#   1. NINE STEPS, FIXED ORDER, EVERY CLAUSE ONCE. Each of the 26 management clauses sits in
#      exactly one step; none is dropped and none is shown twice. The renderer refuses a
#      walkthrough that breaks this rather than draw a page with a hole in it.
#   2. ONE SET OF NUMBERS. Every clause's evidence word and toolkit-record phrase is the one
#      `crosswalk clauses` writes, and the SoA step's counts are the ones `crosswalk soa`
#      prints. The walkthrough derives nothing of its own.
#   3. NOT LOOKING IS NOT FINDING NOTHING. A register that was not given reads "not checked".
#   4. NO READINESS CLAIM. No percentage, no score, and no met, compliant, ready or certified.
#      The disclaimer is on the page.
#   5. Read-only; only the ISO 27001 lens has a certification walkthrough.
set -u

PY="${PY:-$(command -v python3)}"
here="$(cd "$(dirname "$0")" && pwd)"
skill="$(cd "$here/.." && pwd)"
repo="$(cd "$skill/../.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

EXPECTED_CHECKS=14
checks=0
fails=0
ok()  { checks=$((checks + 1)); printf '  ok    %s\n' "$1"; }
bad() { checks=$((checks + 1)); fails=$((fails + 1)); printf '  FAIL  %s\n         %s\n' "$1" "$2"; }
eq()  { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected [$3], got [$2]"; fi; }

E="$skill/scripts/profile_analysis.py"
R="$skill/renderers/render_iso_walkthrough.py"
CAT="$skill/references/crosswalks/iso-27001-2022.catalog.json"
X="$repo/skills/board-pack/examples/brief"
echo "iso-walkthrough: $($PY -V 2>&1)"
for f in posture.csfp risks.rr policies.pol exceptions.exc vendors.vnd context.biz; do cp "$X/$f" "$work/"; done
sum() { "$PY" -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"; }
before=$(sum "$work/posture.csfp")
REGS=(--risk "$work/risks.rr" --policy "$work/policies.pol" --exceptions "$work/exceptions.exc"
      --vendor "$work/vendors.vnd" --context "$work/context.biz")

"$PY" "$E" crosswalk walkthrough "$work/posture.csfp" --lens iso-27001-2022 \
  --out "$work/walk.json" "${REGS[@]}" >"$work/walk.out" 2>"$work/walk.err"
eq "the Fernbrook walkthrough is written (exit 0)" "$?" "0"
"$PY" "$E" crosswalk clauses "$work/posture.csfp" --lens iso-27001-2022 --out "$work/cl.csv" \
  "${REGS[@]}" >/dev/null 2>&1
"$PY" "$E" crosswalk soa "$work/posture.csfp" --lens iso-27001-2022 --out "$work/soa.csv" >/dev/null 2>&1
"$PY" "$R" --in "$work/walk.json" --out "$work/walk.html" --offline >"$work/r.out" 2>&1
eq "the walkthrough page renders (exit 0)" "$?" "0"

"$PY" - "$work/walk.json" "$work/cl.csv" "$work/soa.csv" "$CAT" "$work/walk.html" >"$work/facts" 2>&1 <<'PYEOF'
import csv, json, sys
w = json.load(open(sys.argv[1], encoding="utf-8"))
cl = {r[0]: r for r in list(csv.reader(open(sys.argv[2], encoding="utf-8", newline="")))[1:]}
soa = list(csv.reader(open(sys.argv[3], encoding="utf-8", newline="")))[1:]
cat = json.load(open(sys.argv[4], encoding="utf-8"))
page = open(sys.argv[5], encoding="utf-8").read()
clauses = [c["id"] for c in cat["controls"] if c["groupingId"] == "CL"]
steps = w.get("steps", [])
print("order", ",".join(s["id"] for s in steps))
seen = [c["id"] for s in steps for c in s.get("clauses", [])]
print("once", "yes" if sorted(seen) == sorted(clauses) and len(seen) == len(set(seen)) else
      f"no {len(seen)} {sorted(set(clauses) - set(seen))[:3]}")
diff = [c["id"] for s in steps for c in s.get("clauses", [])
        if cl.get(c["id"], [None] * 7)[2] != c.get("evidenceStatus")
        or cl.get(c["id"], [None] * 7)[5] != c.get("toolkitRecords")]
print("same", len(diff), diff[:3])
banded = sum(1 for r in soa if r[4] in ("strong", "moderate", "weak", "minimal"))
want = {"controls": len(soa), "banded": banded,
        "withheld": sum(1 for r in soa if r[4] == "withheld"),
        "notYetRated": sum(1 for r in soa if r[4] == "not yet rated"),
        "assessDirectly": sum(1 for r in soa if r[4].endswith("assess directly"))}
got = next((s.get("soa") for s in steps if s["id"] == "soa"), None)
print("soa", "same" if got == want else f"got {got} want {want}")
direct = sum(1 for r in cl.values() if r[5] == "no toolkit record: evidence directly")
print("direct", "same" if (w.get("summary") or {}).get("noToolkitRecord") == direct else
      f"got {(w.get('summary') or {}).get('noToolkitRecord')} want {direct}")
print("ids", "all" if all(page.count(f">{c}<") == 1 for c in clauses) else
      [c for c in clauses if page.count(f">{c}<") != 1][:3])
print("c91", "yes" if "metrics-register: not checked" in page else "no")
print("disc", "yes" if "not an audit or certification" in page else "no")
print("name", "yes" if "Fernbrook" in page else "no")
w2 = json.loads(json.dumps(w))
for s in w2["steps"]:
    if s["id"] == "review":
        s["clauses"] = s["clauses"][1:]
json.dump(w2, open(sys.argv[1] + ".hole.json", "w", encoding="utf-8"))
PYEOF
fact() { sed -n "s/^$1 //p" "$work/facts"; }

eq "nine steps in the fixed walkthrough order" "$(fact order)" \
   "scope,leadership,risk,soa,objectives,support,review,improvement,audit"
eq "every management clause appears in exactly one step" "$(fact once)" "yes"
eq "each clause carries the evidence word and records phrase crosswalk clauses writes" "$(fact same)" "0 []"
eq "the SoA step's counts are the ones crosswalk soa writes" "$(fact soa)" "same"
eq "the clauses with no toolkit record are counted as crosswalk clauses counts them" "$(fact direct)" "same"
eq "the page shows every clause ID exactly once" "$(fact ids)" "all"
eq "a register that was not given reads not checked on the page (metrics, 9.1)" "$(fact c91)" "yes"
eq "the page carries the disclaimer and the fictional organisation's name" "$(fact disc) $(fact name)" "yes yes"
if [ ! -s "$work/walk.html" ] || [ ! -s "$work/walk.json" ]; then
  bad "no percentage, score, or met, compliant, ready or certified" "nothing was written to read"
elif grep -qiwE '%|percent|score|compliant|compliance|met|covered|satisfied|ready|readiness|certified|conforms?' \
     "$work/walk.html" "$work/walk.json" "$work/walk.out"; then
  bad "no percentage, score, or met, compliant, ready or certified" \
      "$(grep -oiwE '%|percent|score|compliant|compliance|met|covered|satisfied|ready|readiness|certified|conforms?' \
         "$work/walk.html" "$work/walk.json" "$work/walk.out" | sort -u | head -4 | tr '\n' ' ')"
else ok "no percentage, score, or met, compliant, ready or certified"; fi
"$PY" "$R" --in "$work/walk.json.hole.json" --out "$work/hole.html" --offline >/dev/null 2>&1
eq "the renderer refuses a walkthrough with a clause missing" "$?$([ -e "$work/hole.html" ] && echo ' written')" "1"
eq "the store is byte-identical afterwards" "$(sum "$work/posture.csfp")" "$before"
"$PY" "$E" crosswalk walkthrough "$work/posture.csfp" --lens cis-8.1 --out "$work/x.json" >/dev/null 2>"$work/x.err"
eq "a lens with no ISO certification walkthrough is refused" \
   "$?$([ -e "$work/x.json" ] && echo ' written') $(grep -c 'has no certification walkthrough' "$work/x.err")" "1 1"

if [ "$checks" -ne "$EXPECTED_CHECKS" ]; then
  echo "iso-walkthrough: ran $checks checks, expected $EXPECTED_CHECKS"; exit 1
fi
if [ "$fails" -gt 0 ]; then echo "iso-walkthrough: $fails of $checks checks FAILED"; exit 1; fi
echo "iso-walkthrough: all $checks checks passed"
