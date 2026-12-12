#!/usr/bin/env bash
# Agent Skills の導入

set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/setup-common.sh
source "$script_dir/../lib/setup-common.sh"

repository_dir="$HOME/ghq/github.com/pych-ky/agent-skills"

setup_ensure_private_checkout "$repository_dir" \
  https://github.com/pych-ky/agent-skills.git 'Agent Skills' || {
    [[ $? == 3 ]] || exit 1
    [[ "${DOTFILES_BOOTSTRAP:-0}" != 1 ]] || exit 3
    exit 0
  }

"$repository_dir/setup.sh"
python3 "$script_dir/external-skills.py" install yomiyasu pstack orca find-skills
