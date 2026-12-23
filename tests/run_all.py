#!/usr/bin/env python3
"""試験をまとめて流す. Home Assistant は要らない(代わりの部品で置き換える).

実行: python3 tests/run_all.py
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "custom_components" / "panasonic_washer"
TESTS = ["test_profile.py", "test_remote.py", "test_auth_code.py", "test_all_models.py"]

failed = []
for name in TESTS:
    proc = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).parent / name), str(PKG)],
        capture_output=True, text=True,
    )
    ok = proc.returncode == 0
    passed = sum(1 for line in proc.stdout.splitlines() if line.startswith("ok"))
    print(f"{'PASS' if ok else 'FAIL'} {name} ({passed} checks)")
    if not ok:
        failed.append(name)
        print(proc.stdout[-3000:], proc.stderr[-3000:])
sys.exit(1 if failed else 0)
