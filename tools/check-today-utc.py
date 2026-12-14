#!/usr/bin/env python3
"""CAC-TZ-1: every engine's default "today" is the UTC date, never the machine's local date.

Darren's decision of 2026-12-14 (BL-298): the base time is UTC, so records agree across time
zones, and every engine says so the same way. Before it, four engines (exceptions-register,
incident-materiality, metrics-register, policy-register) and the policy-register renderer took
`date.today()`, the LOCAL date, while risk-register, nist-csf, business-context and the rest
used UTC. Two registers run on one laptop at 19:30 Pacific disagreed about what day it was.

How it tests: each engine's own default-today function is called in a child process whose TZ is
chosen, at run time, so that the local date and the UTC date DIFFER right now (UTC+14 when it is
10:00 UTC or later, UTC-12 before then). A local-date engine therefore always fails, whatever
hour CI runs. A run where the two zones would agree is impossible by construction, and the check
also asserts the child really saw a different local date, so it cannot pass vacuously.

Usage: tools/check-today-utc.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (label, file, expression run with the module imported as `m`). Each names the function the
# engine actually uses for its default, so a new site that bypasses it is the next thing to add.
SITES = (
    ("exceptions-register _today", "skills/exceptions-register/scripts/exceptions_register.py",
     "m._today(types.SimpleNamespace(today=None))"),
    ("incident-materiality _today", "skills/incident-materiality/scripts/incident_analysis.py",
     "m._today(types.SimpleNamespace(today=None))"),
    ("metrics-register _today", "skills/metrics-register/scripts/metrics_analysis.py",
     "m._today(types.SimpleNamespace(today=None))"),
    ("policy-register _today", "skills/policy-register/scripts/policy_register.py",
     "m._today(types.SimpleNamespace(today=None))"),
    ("policy-register renderer default", "skills/policy-register/renderers/_common.py",
     "m.utc_today()"),
    # The engines that were already UTC, pinned so they stay that way.
    ("risk-register renderer _today_utc", "skills/risk-register/renderers/_common.py",
     "m._today_utc()"),
    ("nist-csf _today", "skills/nist-csf/scripts/profile_analysis.py", "m._today()"),
    ("business-context utc_today", "skills/business-context/scripts/business_context.py",
     "m.utc_today()"),
)

CHILD = r"""
import importlib.util, json, sys, time, types
from datetime import date
time.tzset()
path, expr = sys.argv[1], sys.argv[2]
sys.path.insert(0, __import__("os").path.dirname(path))
spec = importlib.util.spec_from_file_location("engine_under_test", path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
print(json.dumps({"local": date.today().isoformat(), "got": str(eval(expr))[:10]}))
"""


def differing_tz(now: datetime) -> str:
    # POSIX sign is inverted: Etc/GMT-14 is UTC+14, Etc/GMT+12 is UTC-12.
    return "Etc/GMT-14" if now.hour >= 10 else "Etc/GMT+12"


def main() -> int:
    now = datetime.now(timezone.utc)
    utc = now.date().isoformat()
    tz = differing_tz(now)
    print(f"check-today-utc (CAC-TZ-1): UTC date {utc}, testing under TZ={tz}")
    fails = 0
    for label, rel, expr in SITES:
        r = subprocess.run([sys.executable, "-c", CHILD, os.path.join(REPO, rel), expr],
                           capture_output=True, text=True, env=dict(os.environ, TZ=tz))
        if r.returncode != 0:
            fails += 1
            print(f"  FAIL  {label}: could not call it\n        {r.stderr.strip()[-300:]}")
            continue
        res = json.loads(r.stdout.strip().splitlines()[-1])
        if res["local"] == utc:
            fails += 1
            print(f"  FAIL  {label}: vacuous run, local date {res['local']} equals UTC")
        elif res["got"] != utc:
            fails += 1
            print(f"  FAIL  {label}: defaults to {res['got']} (local), not {utc} (UTC)")
        else:
            print(f"  ok    {label}: {res['got']} (local was {res['local']})")
    if fails:
        print(f"check-today-utc: {fails} of {len(SITES)} sites FAILED")
        return 1
    print(f"check-today-utc: all {len(SITES)} sites default to the UTC date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
