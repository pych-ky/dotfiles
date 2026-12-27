#!/usr/bin/env bash
# Agent Skills の導入

set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/setup-common.sh
source "$script_dir/../lib/setup-common.sh"

repository_dir="$HOME/ghq/github.com/pych-ky/agent-skills"

setup_ensure_private_checkout "$repository_dir" 'Agent Skills'

"$repository_dir/setup.sh"
"$repository_dir/routines/sync.sh"
python3 "$script_dir/external-skills.py" install yomiyasu pstack orca find-skills
