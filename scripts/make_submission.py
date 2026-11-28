#!/usr/bin/env python3
"""Zips the deliverables into dist/. Leaves out instructor/, secrets and runtime state."""
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INCLUDE = ["claimreviewer", "data", "scripts", "tests", "results", "evidence",
           "README.md", "reflection.md", "problem-statement.md", "requirements.txt",
           ".env.example", ".gitignore"]
SKIP = {"__pycache__", ".DS_Store", ".pytest_cache"}
SECRET = re.compile(rb"sk-ant-[A-Za-z0-9_\-]{20,}")
# The template must stay blank, whatever the key looks like.
FILLED_TEMPLATE = re.compile(r"^[ \t]*#?[ \t]*\w*(KEY|TOKEN|SECRET)[ \t]*=[ \t]*\S", re.M)


def main() -> int:
    files = []
    for name in INCLUDE:
        path = ROOT / name
        found = [path] if path.is_file() else sorted(path.rglob("*")) if path.is_dir() else []
        files += [f for f in found if f.is_file() and not f.is_symlink() and not SKIP & set(f.parts)]
    leaks = [f for f in files if SECRET.search(f.read_bytes())]
    template = ROOT / ".env.example"
    if FILLED_TEMPLATE.search(template.read_text()) and template not in leaks:
        leaks.append(template)
    if leaks:
        print("STOPPED: something that looks like an API key is in:", *leaks, sep="\n  ")
        return 1
    results = list((ROOT / "results").glob("CLM-30*.json"))
    if len(results) < 10:
        print(f"WARNING: results/ has {len(results)} of 10 sample decisions.")
    if not (ROOT / "evidence" / "session_transcript.txt").is_file():
        print("WARNING: evidence/session_transcript.txt is missing.")
    target = ROOT / "dist" / "expense-claim-reviewer.zip"
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, path.relative_to(ROOT))
        for folder in ("inbox", "outbox", "sessions", "logs"):
            archive.writestr(f"{folder}/.gitkeep", "")
    print(f"Wrote {target} ({len(files)} files). instructor/ and .env are not included.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
