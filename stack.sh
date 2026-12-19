#!/bin/bash
# Usage: ./stack.sh deploy|test|web|delete   (emulator only; refuses any other account)
set -euo pipefail
cd "$(dirname "$0")"
. "$HOME/.aws/emulator/9297.env"
STACK=agentcore-poc
[ "$(aws sts get-caller-identity --query Account --output text)" = 000000000000 ] ||
  { echo "Not the emulator. Run ./emulator.sh start first." >&2; exit 1; }

deploy() {
  aws cloudformation deploy --stack-name $STACK --template-file poc-stack.yaml \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset "$@"
}
status() {   # prints nothing when the stack does not exist; fails on any other error
  local out
  if out=$(aws cloudformation describe-stacks --stack-name $STACK --query 'Stacks[0].StackStatus' --output text 2>&1); then
    echo "$out"
  elif [[ $out != *"does not exist"* ]]; then
    echo "$out" >&2; return 1
  fi
}
delete_stack() {
  local s
  aws cloudformation delete-stack --stack-name $STACK
  for _ in $(seq 120); do
    s=$(status)
    case "$s" in "") return 0 ;; DELETE_FAILED) break ;; esac
    sleep 1
  done
  echo "stack was not deleted: $s" >&2; return 1
}
bucket() {
  aws cloudformation describe-stacks --stack-name $STACK --output text \
    --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue"
}

case "${1:-}" in
  deploy)
    # A stack whose first create failed cannot be updated, only deleted.
    current=$(status)
    if [ "$current" = ROLLBACK_COMPLETE ]; then
      delete_stack
      current=
    fi
    # First time only: create everything but the Runtime, so the code has a bucket to go to.
    [ -n "$current" ] || deploy
    # The name contains a hash of every agent file, so changed code or markdown updates the Runtime.
    tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
    key=$(.venv/bin/python build_agent.py "$tmp")
    aws s3 cp --only-show-errors "$tmp/$key" "s3://$(bucket)/$key"
    deploy --parameter-overrides "AgentKey=$key"
    aws cloudformation describe-stacks --stack-name $STACK --output table \
      --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' ;;
  test) .venv/bin/python test_stack.py ;;
  web) exec .venv/bin/python web.py ;;
  delete)
    aws s3 rm --only-show-errors --recursive "s3://$(bucket)"   # a bucket must be empty to be deleted
    delete_stack
    echo deleted ;;
  *) echo "usage: $0 deploy|test|web|delete" >&2; exit 2 ;;
esac
