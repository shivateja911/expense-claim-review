#!/usr/bin/env python3
"""Compares saved decisions with the instructor reference answers, when that file is present.

The application never reads instructor/. This script is the only thing that does, and the
folder is left out of the submission.

  python scripts/score.py [results-folder]
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPECTED = ROOT / "instructor" / "expected.json"


def main() -> int:
    if not EXPECTED.is_file():
        print("instructor/expected.json is not present, so there is nothing to compare with. "
              "Use scripts/check_policy.py instead.")
        return 0
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "results"
    expected = {k: v for k, v in json.loads(EXPECTED.read_text()).items() if k.startswith("CLM-")}
    points = 0
    print(f"{'claim':<10}{'decision':<10}{'amount':<8}{'escalate':<10}{'flags':<7}{'policy':<7}score")
    for claim_id, want in expected.items():
        path = folder / f"{claim_id}.json"
        got = json.loads(path.read_text()) if path.is_file() else {}
        checks = [got.get("decision") in want["decision"],
                  abs(got.get("approved_amount_usd", -1) - want["approved_amount_usd"]) <= 0.01,
                  got.get("escalate_to") in want["escalate_to"],
                  bool(got) and set(want["flags_include"]) <= set(got.get("flags", [])),
                  bool(set(want["policy_refs_any"]) & set(got.get("policy_refs", [])))]
        points += sum(checks)
        marks = ["ok" if c else "FAIL" for c in checks]
        print(f"{claim_id:<10}{marks[0]:<10}{marks[1]:<8}{marks[2]:<10}{marks[3]:<7}{marks[4]:<7}{sum(checks)}/5")
    possible = 5 * len(expected)
    print(f"\n{points}/{possible} checks -> {points * 20 / possible:.1f}/20 for decision accuracy")
    return 0 if points == possible else 1


if __name__ == "__main__":
    sys.exit(main())
