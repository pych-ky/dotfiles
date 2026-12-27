#!/usr/bin/env bash
# Codex Custom Pets の導入

set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/setup-common.sh
source "$script_dir/../lib/setup-common.sh"

repository_dir="$HOME/ghq/github.com/pych-ky/codex-custom-pets"

setup_ensure_private_checkout "$repository_dir" 'Codex pets'

"$repository_dir/bin/install-pet" --all
