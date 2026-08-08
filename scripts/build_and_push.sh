#!/usr/bin/env bash
# Build both images for linux/amd64 and push to GHCR.
# Prereq: docker login ghcr.io -u <user> --password-stdin  (PAT with write:packages)
set -euo pipefail

GH_USER="${1:?usage: build_and_push.sh <github-username>}"
cd "$(dirname "$0")/.."

docker buildx build --platform linux/amd64 \
  -t "ghcr.io/${GH_USER}/vocobase-bot:latest" --push bot

docker buildx build --platform linux/amd64 \
  -t "ghcr.io/${GH_USER}/vocobase-dispatcher:latest" --push dispatcher

cat <<EOF

Pushed:
  ghcr.io/${GH_USER}/vocobase-bot:latest
  ghcr.io/${GH_USER}/vocobase-dispatcher:latest

Now either make both packages PUBLIC (github.com -> your profile -> Packages ->
package -> Package settings -> Change visibility), or set ghcr_user/ghcr_token
in infra/terraform.tfvars so the droplets can pull them.
EOF
