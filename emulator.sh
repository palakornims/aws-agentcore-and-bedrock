#!/bin/bash
# Usage: ./emulator.sh start|stop   (state is in memory only; stop wipes it)
set -euo pipefail
dir="$HOME/.aws/emulator/9297"
case "${1:-}" in
  start)
    mkdir -p "$dir"
    cat > "$dir.env" <<'ENV'
export AWS_ENDPOINT_URL=https://127.0.0.1:9297
export AWS_SHARED_CREDENTIALS_FILE=$HOME/.aws/emulator/9297/emulator_credentials
export AWS_CONFIG_FILE=$HOME/.aws/emulator/9297/config
export AWS_CA_BUNDLE=$HOME/.aws/emulator/9297/ca.pem
export AWS_EC2_METADATA_DISABLED=true
export AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1 AWS_PAGER=""
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE AWS_DEFAULT_PROFILE \
  AWS_WEB_IDENTITY_TOKEN_FILE AWS_ROLE_ARN AWS_ROLE_SESSION_NAME AWS_CONTAINER_CREDENTIALS_RELATIVE_URI \
  AWS_CONTAINER_CREDENTIALS_FULL_URI AWS_CONTAINER_AUTHORIZATION_TOKEN
ENV
    docker build -q -t aws-emulator "$(dirname "$0")" >/dev/null
    docker network create aws-emulator >/dev/null 2>&1 || true
    docker run -d --rm --name aws-emulator --network aws-emulator \
      --cap-drop ALL --security-opt no-new-privileges --read-only \
      -p 127.0.0.1:9297:9297 -e EMULATOR_TELEMETRY=off \
      -p 127.0.0.1:9400-9409:9400-9409 -e EMULATOR_LISTENER_PORT_RANGE=9400-9409 \
      -v "$dir:/home/emulator/.aws/emulator/9297" aws-emulator >/dev/null
    for _ in $(seq 60); do
      curl -sf --cacert "$dir/ca.pem" https://127.0.0.1:9297/__admin/health >/dev/null && { echo ready; exit 0; }
      sleep 0.5
    done
    echo "emulator did not become healthy" >&2; docker logs aws-emulator >&2; exit 1 ;;
  stop) docker stop aws-emulator ;;
  *) echo "usage: $0 start|stop" >&2; exit 2 ;;
esac
