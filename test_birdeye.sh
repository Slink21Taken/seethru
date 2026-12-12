#!/usr/bin/env bash
set -euo pipefail

if [ -z "${BIRDEYE_API_KEY:-}" ] && [ -f .env ]; then
    export $(grep -v '^#' .env | grep BIRDEYE_API_KEY | xargs)
fi

ADDRESS="FdKdpz11GsTofLaNiddrhxrsE4APZYSSfLFqQ9YKpump"

curl -sS -i \
  --request GET \
  --url "https://public-api.birdeye.so/defi/v3/token/meme/detail/single?address=${ADDRESS}" \
  --header "X-API-KEY: ${BIRDEYE_API_KEY}" \
  --header "x-chain: solana"
