#!/usr/bin/env bash
# Run the section-5 test on the in-region harness VM, then pull the results
# CSVs/JSONs back into the local results/ folder automatically.
#
#   ./scripts/run_remote_test.sh http://<dispatcher-ip>:8000 [extra run_test args]
set -euo pipefail

DISPATCHER="${1:?usage: run_remote_test.sh <dispatcher_url> [extra args]}"
shift || true
ZONE="${ZONE:-us-central1-a}"
cd "$(dirname "$0")/.."

gcloud compute ssh vocobase-harness --zone "$ZONE" --command \
  "cd ~/harness && ~/.local/bin/uv run run_test.py --dispatcher $DISPATCHER $*"

mkdir -p results
gcloud compute scp "vocobase-harness:~/results/burst-*" results/ --zone "$ZONE"
echo
echo "results synced to ./results/:"
ls -t results/ | head -4
