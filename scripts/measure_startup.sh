#!/usr/bin/env bash
# Measure the bot's startup breakdown locally, 3 runs, results to results/.
# Run 1 is the true cold start (no .pyc cache); runs 2-3 show the warm-cache
# path the container image gets via build-time bytecode compilation.
set -euo pipefail
cd "$(dirname "$0")/../bot"
OUT="../results/startup-local.jsonl"
: > "$OUT"

for run in 1 2 3; do
  if [ "$run" = 1 ]; then
    find .venv -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
    find .venv -name '*.pyc' -delete 2>/dev/null || true
    echo "run 1: cleared bytecode cache (true cold start)"
  fi
  BOT_EXEC_TS="$(python3 -c 'import time; print(time.time())')" \
    EXIT_AFTER_CALL=0 nohup uv run bot.py >"/tmp/warmbot-run$run.log" 2>&1 &
  for i in $(seq 1 120); do
    code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:7861/ready || echo 000)
    [ "$code" = "200" ] && break
    sleep 1
  done
  curl -s http://127.0.0.1:7861/status | tee -a "$OUT"
  echo >> "$OUT"
  lsof -ti:7860 -ti:7861 2>/dev/null | sort -u | xargs kill 2>/dev/null || true
  sleep 2
  echo "run $run done"
done
echo "wrote $OUT"
