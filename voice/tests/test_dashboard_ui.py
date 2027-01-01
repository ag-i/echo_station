#!/usr/bin/env python3
"""The dashboard's Calls and Now tabs, run for real against a fake DOM (dashboard_ui_smoke.js).  Needs node; skipped without it.
Run: .venv/bin/python tests/test_dashboard_ui.py"""
import os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
node = shutil.which("node")
if not node:
    print("skip: node is not installed"); sys.exit(0)
rc = 0
for smoke in ("dashboard_ui_smoke.js", "dashboard_now_smoke.js", "dashboard_views_smoke.js"):   # Calls, Now (network play), and all 9 views
    r = subprocess.run([node, os.path.join(HERE, smoke)], capture_output=True, text=True, timeout=60)
    print(r.stdout.rstrip()); sys.stderr.write(r.stderr)
    rc = rc or r.returncode
sys.exit(rc)
