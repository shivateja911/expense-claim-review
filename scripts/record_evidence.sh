#!/bin/bash
# Records the session evidence: review -> follow-up -> application fully stopped -> second follow-up.
# Every command is a separate process, so nothing is held in memory between them.
# Usage: scripts/record_evidence.sh [CLAIM_ID]
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
CLAIM="${1:-CLM-3002}"
OUT=evidence/session_transcript.txt
mkdir -p evidence

run() {
  printf '\n$ python -m claimreviewer'
  printf ' %q' "$@"
  printf '\n'
  "$PY" -m claimreviewer "$@" 2>&1
}

{
  echo "Session evidence for $CLAIM, recorded $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  echo "===== 1. Review ====="
  run seed
  run review "$CLAIM"
  echo; echo "===== 2. First follow-up ====="
  run ask "$CLAIM" "Why was the approved amount different from the amount claimed? Show the figures."
  echo; echo "===== 3. Application stopped ====="
  echo "Running claimreviewer processes: $(pgrep -f 'claimreviewer' | wc -l | tr -d ' ')"
  echo "Session saved on disk:"; grep -E '"(claim_id|session_id)"' "sessions/$CLAIM.json" | head -2
  echo; echo "===== 4. Started again: second follow-up ====="
  run ask "$CLAIM" "Which claim have we been discussing, what did you decide, and what happens next?"
  run show "$CLAIM"
} | tee "$OUT"

"$PY" -m claimreviewer trace "$CLAIM" --out "evidence/tool_trace_$CLAIM.txt" >/dev/null
echo; echo "Wrote $OUT and evidence/tool_trace_$CLAIM.txt"
