#!/bin/sh
# Stamp true process-start time so the bot can report exec->interpreter cost.
set -e
export BOT_EXEC_TS="$(date +%s.%N)"
exec /app/.venv/bin/python bot.py --host 0.0.0.0 --port "${RUNNER_PORT:-7860}" -t webrtc
