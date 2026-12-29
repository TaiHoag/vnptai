#!/usr/bin/env bash
# Runs the full check in order and stops at the first gate that is not met:
#   unit tests -> doctor -> 6 graded examples -> 14 stratified public tasks -> reports
# Usage, inside WSL:  bash scripts/run_pipeline.sh [examples|stratified|all]
# Options (environment): N_EXAMPLES=2  N_STRATIFIED=1  MIN_PASS=5  MIN_CONFIRMED=11
set -uo pipefail
cd "$(dirname "$0")/.."

STAGE="${1:-all}"
N_EXAMPLES="${N_EXAMPLES:-2}"
N_STRATIFIED="${N_STRATIFIED:-1}"
MIN_PASS="${MIN_PASS:-5}"
MIN_CONFIRMED="${MIN_CONFIRMED:-11}"
AGENT="vnpt_harness.agent:VNPTTrack2Agent"
PY=.venv/bin/python
TAG="v$($PY -c 'import vnpt_harness as h; print(h.__version__.replace(".", ""))')_$(date +%m%d_%H%M)"
REPORTS="jobs/_reports"
TRACK2=.venv/bin/track2

STRATIFIED=(
  d6.duyet-nghi-phep.s0100 d1.duyet-phieu-chi-gui.s0104 d5.don-hang-b2b.s0104 d5.doi-chieu-ba-ben.s0100
  d1.cap-nhat-gia-hang-loat.s0101 d6.ap-dung-ma-giam-gia.s0107 d6.cong-tac-phi.s0100 d2.bang-cong-luong.s0100
  d2.dien-gia-tri.s0100 d3.khoi-phuc-sao-luu.s0100 d3.ra-soat-du-lieu-ca-nhan.s0100 d4.tong-theo-cua-hang.s0104
  d2.duyet-chi-quy.s0100 d4.xem-bao-cao.s0100
)

say() { printf '\n=== %s\n' "$*"; }
stop() { say "STOPPED: $*"; exit 1; }

[ -x "$TRACK2" ] || stop "kit/.venv is missing; follow kit/README.md, steps 1-2"
case "$STAGE" in examples|stratified|all) ;; *) stop "unknown stage '$STAGE'";; esac
mkdir -p "$REPORTS"

say "1/4 unit tests"
$PY -m unittest discover -s tests 2>&1 | tail -4
[ "${PIPESTATUS[0]}" -eq 0 ] || stop "unit tests failed"

say "2/4 track2 doctor"
$TRACK2 doctor || stop "doctor found a problem; fix it before spending tokens"

report() { # job, extra eval_report arguments...
  local job="$1"; shift
  $PY scripts/eval_report.py "jobs/$job" --append-ledger ../EVAL_LEDGER.md "$@" | tee "$REPORTS/$job.txt"
  return "${PIPESTATUS[0]}"
}

if [ "$STAGE" != "stratified" ]; then
  JOB="examples_$TAG"
  say "3/4 graded examples -> jobs/$JOB"
  $TRACK2 run -p tasks/examples --agent-import-path "$AGENT" -n "$N_EXAMPLES" --job-name "$JOB"
  report "$JOB" --min-pass "$MIN_PASS" || stop "examples gate not met; the stratified run was not started"
fi

if [ "$STAGE" != "examples" ]; then
  JOB="stratified_$TAG"
  say "4/4 stratified public tasks -> jobs/$JOB (about 2 hours)"
  INCLUDE=(); for t in "${STRATIFIED[@]}"; do INCLUDE+=(-i "$t"); done
  $TRACK2 run -p tasks/public --agent-import-path "$AGENT" -n "$N_STRATIFIED" --job-name "$JOB" "${INCLUDE[@]}"
  report "$JOB" --min-confirmed "$MIN_CONFIRMED"; GATE=$?
  if [ -d jobs/stratified_pilot_v6_1 ]; then
    $PY scripts/eval_report.py --baseline jobs/stratified_pilot_v6_1 --candidate "jobs/$JOB" | tee "$REPORTS/$JOB.vs_v66.txt"
  fi
  [ "$GATE" -eq 0 ] || stop "stratified gate not met; do not start the 100-task batch yet"
  say "ALL GATES MET. Commit the code, then: $TRACK2 batch run --batch-id b0002 --agent-import-path $AGENT -n 2"
fi
say "Reports: kit/$REPORTS"
