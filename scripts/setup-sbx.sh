#!/usr/bin/env bash
# Docker Sandboxes（sbx）のサインインとネットワークポリシーの初期設定

set -euo pipefail

if ! command -v sbx >/dev/null 2>&1; then
  printf 'skipped: sbx is not installed\n'
  exit 3
fi

# 自己診断から指定した検査の結果を取得
# 不合格の検査が1つでもあると終了コードが 1 になるため無視する
check_status() {
  { sbx diagnose --json || true; } | jq -r --arg id "$1" '.checks[] | select(.id == $id) | .status'
}

# 停止中は認証とポリシーの検査が skip になるため、先に sandboxd を起動する
sbx daemon start --detach >/dev/null

if [[ "$(check_status authentication)" != pass ]]; then
  if [[ ! -t 0 || ! -t 1 ]]; then
    printf 'skipped: sbx sign-in (run ./scripts/setup-sbx.sh in a terminal)\n'
    exit 3
  fi
  sbx login
fi

if [[ "$(check_status global-network-policy)" != pass ]]; then
  sbx policy init balanced >/dev/null
  printf 'changed: initialized sbx network policy: balanced\n'
fi
