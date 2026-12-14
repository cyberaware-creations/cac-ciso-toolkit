#!/usr/bin/env bash
# BL-294. The short report — a diagnostic for a client, or a 90-day plan for a new employer —
# rendered from the same assembled pack as the full board pack, on the fictional Fernbrook
# example in examples/brief/.
#
# The properties, each in the direction that would fail if the rule broke:
#
#   1. It renders, and the mode sets the title (diagnostic / new-role).
#   2. Every capped list holds its cap AND says how many it left out — decisions (3), risks
#      above appetite (5), escalations (6) — exercised by overfilling a copy of the pack.
#   3. A plan item that cites nothing, or cites an ID the pack does not hold, is REFUSED:
#      exit 1, and no report is written. So is one with no owner or no effort in person-days.
#   3b. The plan is sized by CAPACITY, not by item count (Darren, 2026-12-14). A phase may hold
#      any number of items; an owner planned beyond the person-days declared for that phase is
#      FLAGGED on the page with both numbers, not refused; and a phase with no declared capacity
#      says it cannot be checked.
#   4. An unrated outcome is never counted as a gap (BL-295): 12 short of target, 92 not yet
#      assessed shown on their own, and 104 nowhere.
#   5. The certification section prints no percentage and never says "compliant"; a target
#      with no crosswalk lens gets the one-line "assess directly" statement.
#   6. A section with no translation is omitted with "Not yet written", never placeholder prose.
#   7. The example says it is fictional. A pack assembled without `mode` is refused.
#   8. The manifest refuses a `mode` it does not know, a certification framework outside the
#      list, and a certification target with no `source` (who committed it, to whom) — the
#      refusal names the field, so it is the guard speaking and not a missing file.
set -u

PY="${PY:-$(command -v python3)}"
here="$(cd "$(dirname "$0")" && pwd)"
skill="$(cd "$here/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

EXPECTED_CHECKS=25
checks=0
fails=0
ok()  { checks=$((checks + 1)); printf '  ok    %s\n' "$1"; }
bad() { checks=$((checks + 1)); fails=$((fails + 1)); printf '  FAIL  %s\n         %s\n' "$1" "$2"; }
eq()  { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected [$3], got [$2]"; fi; }

A="$skill/scripts/assemble_pack.py"
R="$skill/renderers/render_short_report.py"
X="$skill/examples/brief"
echo "short-report: $($PY -V 2>&1)"

"$PY" "$A" assemble "$X/brief.manifest.json" --out "$work/pack.json" >/dev/null 2>&1 || {
  echo "short-report: FIXTURE FAILED — the example pack did not assemble"; exit 1; }

# A pack variant: edit a copy of pack.json with one Python expression over `p`.
variant() { "$PY" - "$work/pack.json" "$work/$1.json" "$2" <<'PYEOF'
import json, sys
p = json.load(open(sys.argv[1], encoding="utf-8"))
exec(sys.argv[3])
json.dump(p, open(sys.argv[2], "w", encoding="utf-8"))
PYEOF
}
render() { "$PY" "$R" --in "$work/$1.json" --html "$work/$1.html" >/dev/null 2>"$work/$1.err"; echo $?; }
text() { "$PY" -c '
import html, re, sys
t = open(sys.argv[1], encoding="utf-8").read()
print(re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))))' "$work/$1.html" 2>/dev/null; }

# ---- 1. renders; mode sets the title ---------------------------------------------------
cp "$work/pack.json" "$work/base.json"
eq "the example renders" "$(render base)" "0"
T=$(text base)
case "$T" in *"Security diagnostic"*) ok "diagnostic mode is titled Security diagnostic" ;;
  *) bad "diagnostic mode is titled Security diagnostic" "title missing" ;; esac
variant role 'p["brief"]["mode"] = "new-role"'; render role >/dev/null
case "$(text role)" in *"First 90 days"*) ok "new-role mode is titled First 90 days" ;;
  *) bad "new-role mode is titled First 90 days" "title missing" ;; esac

# ---- 2. caps, and the count of what was left out ---------------------------------------
variant caps '
p["decisions"] = [{"text": "Decide item %d." % i, "sections": ["risk"]} for i in range(5)]
risk = [s for s in p["sections"] if s["section"] == "risk"][0]
risk["items"]["risks"] = {"R-%03d" % i: "Risk sentence %d, so a consequence." % i for i in range(1, 9)}
p["brief"]["overAppetite"] = ["R-%03d" % i for i in range(1, 9)]
e = [x for x in p["escalations"] if x["section"] == "vendor"][0]
p["escalations"] += [dict(e, subjectRef="VA-%03d" % (10 + i)) for i in range(5)]'
render caps >/dev/null
C=$(text caps)
eq "decisions are capped at 3" "$(grep -o 'Decide item [0-9]' "$work/caps.html" | wc -l | tr -d ' ')" "3"
case "$C" in *"and 2 more, in the full board pack"*) ok "...and the report says 2 more are in the full pack" ;;
  *) bad "...and the report says 2 more are in the full pack" "no count of the rest" ;; esac
eq "risks above appetite are capped at 5" "$(grep -o 'Risk sentence [0-9]' "$work/caps.html" | wc -l | tr -d ' ')" "5"
eq "escalations are capped at 6, with the rest counted" \
   "$(grep -o '<tr><td class="id">' "$work/caps.html" | wc -l | tr -d ' ') $(grep -o 'and 4 more, in the full board pack' "$work/caps.html" | wc -l | tr -d ' ')" "6 1"

# ---- 3. claim discipline on the plan ---------------------------------------------------
variant uncited 'p["brief"]["plan"]["items"][0]["cites"] = []'
eq "a plan item that cites nothing is refused (exit 1)" "$(render uncited)" "1"
eq "...and no report is written" "$([ -e "$work/uncited.html" ] && echo written || echo none)" "none"
variant phantom 'p["brief"]["plan"]["items"][1]["cites"] = ["R-999"]'
eq "a plan item citing an ID the pack does not hold is refused" "$(render phantom)" "1"
variant noowner 'p["brief"]["plan"]["items"][0].pop("owner")'
eq "a plan item with no owner is refused" "$(render noowner)" "1"
variant noeffort 'p["brief"]["plan"]["items"][0]["effortDays"] = 0'
eq "a plan item with no effort in person-days is refused" "$(render noeffort)" "1"

# ---- 3b. capacity, not count -------------------------------------------------------------
variant crowded 'p["brief"]["plan"]["items"] += [dict(p["brief"]["plan"]["items"][0]) for _ in range(3)]'
eq "a phase with more than four items renders (no fixed count)" "$(render crowded)" "0"
variant over '
items = p["brief"]["plan"]["items"]
items += [dict(items[0], owner="Fractional CISO (fictional)", effortDays=20)]
p["brief"]["plan"]["capacity"]["30"]["Fractional CISO (fictional)"] = 5'
render over >/dev/null
case "$(text over)" in
  *"Over capacity: Fractional CISO (fictional) has "*" person-days planned and 5 available"*)
    ok "an owner planned beyond the phase's capacity is flagged with both numbers" ;;
  *) bad "an owner planned beyond the phase's capacity is flagged with both numbers" "no over-capacity line" ;;
esac
variant nocap 'p["brief"]["plan"].pop("capacity")'
render nocap >/dev/null
eq "a phase with no declared capacity says it cannot be checked (all three)" \
   "$(grep -o 'No capacity declared for this phase' "$work/nocap.html" | wc -l | tr -d ' ')" "3"

# ---- 4. unrated is not a gap -----------------------------------------------------------
case "$T" in
  *"12 of those, short of target"*"92 outcomes are not yet assessed"*) ok "12 short of target among assessed; 92 not yet assessed, on their own" ;;
  *) bad "12 short of target among assessed; 92 not yet assessed, on their own" "figures not as expected" ;;
esac
if echo "$T" | grep -qw 104; then bad "104 appears nowhere" "the old flooded count is on the page"
else ok "104 appears nowhere"; fi

# ---- 5. certification section: no percentage, no "compliant", no-lens line -------------
CERT=$(echo "$T" | sed -n 's/.*Certification path\(.*\)30 \/ 60 \/ 90.*/\1/p')
if [ -n "$CERT" ] && ! echo "$CERT" | grep -qiE '%|percent|compliant|ready\b'; then
  ok "the certification section has no percentage, no 'compliant', no 'ready'"
else
  bad "the certification section has no percentage, no 'compliant', no 'ready'" "section: ${CERT:-(absent)}"
fi
case "$CERT" in
  *"SOC 2"*"No CSF crosswalk for this framework yet. Readiness must be assessed directly."*)
    ok "a target with no lens gets the assess-directly line" ;;
  *) bad "a target with no lens gets the assess-directly line" "not found" ;;
esac

# ---- 6. no translation, no prose -------------------------------------------------------
variant bare '
for s in p["sections"]:
    s["executiveSummary"] = None
    s["items"] = {k: {} for k in s["items"]}
p["throughLine"] = None
p["decisions"] = []'
render bare >/dev/null
eq "untranslated sections say Not yet written (in brief, decisions, risks)" \
   "$(grep -o 'Not yet written' "$work/bare.html" | wc -l | tr -d ' ')" "3"

# ---- 7. fictional label; mode required -------------------------------------------------
case "$T" in *"(fictional)"*) ok "the example says it is fictional" ;;
  *) bad "the example says it is fictional" "no fictional label" ;; esac
variant nomode 'p.pop("brief")'
eq "a pack assembled without mode is refused" "$(render nomode)" "1"

# ---- 8. manifest refusals ---------------------------------------------------------------
# A variant manifest is written beside the example (paths in it are relative), assembled, and
# removed. The refusal must exit 1 AND name the field it refused on.
mvariant() { "$PY" - "$X/brief.manifest.json" "$X/.variant-$1.manifest.json" "$2" <<'PYEOF'
import json, sys
m = json.load(open(sys.argv[1], encoding="utf-8"))
exec(sys.argv[3])
json.dump(m, open(sys.argv[2], "w", encoding="utf-8"))
PYEOF
}
massemble() {
  "$PY" "$A" assemble "$X/.variant-$1.manifest.json" --out "$work/m-$1.json" >/dev/null 2>"$work/m-$1.err"
  rc=$?; rm -f "$X/.variant-$1.manifest.json"
  if grep -q "$2" "$work/m-$1.err"; then echo "$rc named"; else echo "$rc unnamed"; fi
}
mvariant badmode 'm["mode"] = "quarterly"'
eq "a mode the manifest does not know is refused, naming mode" "$(massemble badmode 'mode must be one of')" "1 named"
mvariant badfw 'm["certifications"][0]["framework"] = "iso-27001-2013"'
eq "an unknown certification framework is refused, naming the field" \
   "$(massemble badfw 'certifications\[0\].framework must be one of')" "1 named"
mvariant nosource 'm["certifications"][1].pop("source")'
eq "a certification target with no source is refused, naming the field" \
   "$(massemble nosource "certifications\[1\] has no 'source'")" "1 named"

if [ "$checks" -ne "$EXPECTED_CHECKS" ]; then
  echo "short-report: ran $checks checks, expected $EXPECTED_CHECKS"; exit 1
fi
if [ "$fails" -gt 0 ]; then echo "short-report: $fails of $checks checks FAILED"; exit 1; fi
echo "short-report: all $checks checks passed"
