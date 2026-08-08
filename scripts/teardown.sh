#!/usr/bin/env bash
# Billing safety: destroy EVERYTHING this project created, then tell the
# human to double-check with their own eyes.
set -euo pipefail
cd "$(dirname "$0")/../infra"

terraform destroy -auto-approve

cat <<'EOF'

Terraform reports everything destroyed. Now VERIFY by eye — this is the step
that prevents surprise bills:

  1. https://cloud.digitalocean.com/droplets     -> must be EMPTY
  2. https://cloud.digitalocean.com/networking/firewalls -> no vocobase firewall
  3. Billing page -> usage should stop accruing from now

EOF
