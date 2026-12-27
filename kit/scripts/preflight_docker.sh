#!/usr/bin/env bash
set -euo pipefail

echo "[preflight_docker] Checking Docker daemon responsiveness..."
timeout 15 docker info >/dev/null

IMG=$(docker images --format '{{.Repository}}:{{.Tag}}' | grep -v '<none>' | head -n 1 || true)
if [[ -z "${IMG}" ]]; then
  echo "[preflight_docker] ERROR: No local tagged Docker image found for liveness check." >&2
  exit 1
fi

echo "[preflight_docker] Verifying container create+exec using local image: ${IMG}"
timeout 20 docker run --rm --entrypoint "" "${IMG}" true
echo "[preflight_docker] OK: Docker daemon and container exec are healthy."
