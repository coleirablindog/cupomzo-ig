#!/usr/bin/env python3
"""Writes status/status.json (public, no secrets): last run per job, ok/fail, outputs, consecutive failures.
python3 health.py <job> <ok|fail> [detail]"""
import os, sys, json, datetime
HERE = os.path.dirname(os.path.abspath(__file__)); P = os.path.join(HERE, "status", "status.json")
job, res = sys.argv[1], sys.argv[2]; detail = " ".join(sys.argv[3:])[:500]
st = json.load(open(P)) if os.path.exists(P) else {}
now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).isoformat(timespec="seconds")
j = st.get(job, {"consecutive_failures": 0})
j.update(last_run=now, last_result=res, detail=detail, dry_run=os.environ.get("DRY_RUN", "true"),
         run_url=f"https://github.com/{os.environ.get('GITHUB_REPOSITORY','')}/actions/runs/{os.environ.get('GITHUB_RUN_ID','')}")
j["consecutive_failures"] = 0 if res == "ok" else j.get("consecutive_failures", 0) + 1
if res == "ok": j["last_ok"] = now
if os.path.exists("posts.txt") and job == "post": j["last_outputs"] = open("posts.txt").read().split()
st[job] = j; st["updated"] = now
os.makedirs(os.path.dirname(P), exist_ok=True); json.dump(st, open(P, "w"), ensure_ascii=False, indent=1)
print(json.dumps(j, ensure_ascii=False))
