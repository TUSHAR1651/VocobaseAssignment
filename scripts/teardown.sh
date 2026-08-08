#!/usr/bin/env bash
# Billing safety: destroy EVERYTHING this project created, then tell the
# human to double-check with their own eyes.
set -euo pipefail
cd "$(dirname "$0")/../infra"

terraform destroy -auto-approve

cat <<'EOF'

Terraform reports everything destroyed. Now VERIFY by eye — this is the step
that prevents surprise bills:

  1. https://console.cloud.google.com/compute/instances -> must be EMPTY
  2. https://console.cloud.google.com/networking/firewalls/list -> no vocobase-* rules
  3. Billing -> Reports -> spend should flatline from now
  (Free-trial safety net: GCP cannot charge you unless you explicitly
   upgrade to a paid account — but verify anyway.)

EOF
