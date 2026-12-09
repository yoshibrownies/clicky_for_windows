"""Read-only check: is the live Clicky worth driving? Run: .venv/Scripts/python <this file> [--repo <main checkout>]
Prints one line per check and exits 1 if the app isn't running a current build. Touches nothing and reads no secrets."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--repo", default=r"C:\Users\yoshi\Downloads\clicky-windows", help="the main checkout Clicky runs from")
repo = Path(parser.parse_args().repo)
bad = 0


def report(ok: bool, text: str) -> None:
    global bad
    bad += 0 if ok else 1
    print(("OK    " if ok else "FAIL  ") + text)


processes = subprocess.run(
    ["powershell", "-NoProfile", "-Command",
     "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | Where-Object { $_.CommandLine -like '*-m clicky*' } "
     "| ForEach-Object { \"$($_.ProcessId)\" }"],
    capture_output=True, text=True,
).stdout.split()  # fmt: skip
report(1 <= len(processes) <= 2, f"Clicky processes running: {processes or 'none'} (1, or 2 when the venv launcher stands in front of the app; more means a stray copy)")

lock = Path(os.environ.get("TEMP", "")) / "clicky.lock"
report(lock.exists(), f"single-instance lock file present: {lock}")

log = Path(os.environ.get("LOCALAPPDATA", "")) / "Clicky" / "clicky.log"
started = ""
if log.exists():
    lines = [line for line in log.read_text(encoding="utf-8", errors="replace").splitlines() if "Clicky started" in line]
    started = lines[-1] if lines else ""
report(bool(started), f"last start line in {log}: {re.sub(r", worker [^,]*", "", started)[:200] or 'none'}")

head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
branch = subprocess.run(["git", "-C", str(repo), "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
report(bool(head) and head in started, f"running build matches {branch}@{head} (restart with Restart-Clicky.bat if not)")

models = Path(os.environ.get("LOCALAPPDATA", "")) / "Clicky" / "models"
report(models.exists() and any(models.iterdir()), f"Kokoro voice model present in {models}")
print("(The Worker URL and any settings file are never read by this check.)")
sys.exit(1 if bad else 0)
