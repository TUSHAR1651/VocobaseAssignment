#!/usr/bin/env bash
# Build both images for linux/amd64 and push to GCP Artifact Registry.
# Prereqs: gcloud auth login done; the AR repo exists (terraform apply creates
# it, or: gcloud artifacts repositories create vocobase --repository-format=docker --location=$REGION)
set -euo pipefail

PROJECT="${1:?usage: build_and_push.sh <gcp-project-id> [region]}"
REGION="${2:-us-central1}"
HOST="${REGION}-docker.pkg.dev"
PREFIX="${HOST}/${PROJECT}/vocobase"

gcloud auth configure-docker "$HOST" --quiet
cd "$(dirname "$0")/.."

docker buildx build --platform linux/amd64 -t "${PREFIX}/bot:latest" --push bot
docker buildx build --platform linux/amd64 -t "${PREFIX}/dispatcher:latest" --push dispatcher

cat <<EOF

Pushed:
  ${PREFIX}/bot:latest
  ${PREFIX}/dispatcher:latest

These paths go in infra/terraform.tfvars (bot_image / dispatcher_image).
EOF
