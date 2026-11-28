#!/bin/bash
# Produces every deliverable that needs the model. Needs ANTHROPIC_API_KEY in .env.
set -uo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
echo "== Offline tests";            "$PY" -m pytest -q tests || exit 1
echo "== Ten sample claims";        "$PY" -m claimreviewer seed
"$PY" -m claimreviewer batch --all --only CLM-3001 CLM-3002 CLM-3003 CLM-3004 CLM-3005 CLM-3006 CLM-3007 CLM-3008 CLM-3009 CLM-3010 --export results || exit 1
echo "== Policy checks on results"; "$PY" scripts/check_policy.py results
echo "== Reference comparison";     "$PY" scripts/score.py results
echo "== Session evidence";         scripts/record_evidence.sh CLM-3002
echo "== Unseen claims";            "$PY" scripts/check_policy.py --heldout
