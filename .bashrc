# Bash 対話シェル設定

eval "$(/opt/homebrew/bin/brew shellenv bash)"

# PATH 優先順: ~/.local/bin → Homebrew Git → libpq → OrbStack
for dir in "$HOME/.orbstack/bin" "$HOMEBREW_PREFIX/opt/libpq/bin" "$HOMEBREW_PREFIX/opt/git/bin" "$HOME/.local/bin"; do
  [ -d "$dir" ] || continue
  # 引き継いだ PATH の後ろにあっても先頭へ移す
  PATH=":$PATH:"
  PATH="$dir${PATH//:$dir:/:}"
  PATH="${PATH%:}"
done
unset dir

eval "$(mise activate bash)"

. "$HOME/.shell/functions/aws.sh"

. "$HOME/.shell/functions/git-worktree.sh"
. "$HOME/.shell/functions/ghq.sh"
. "$HOME/.shell/functions/codex.sh"
. "$HOME/.shell/functions/claude.sh"

[[ $- == *i* ]] && eval "$(fzf --bash)"

. "$HOME/.aws/load-active-profile.sh"

# 組織設定・ツールの自動追記はローカル設定へ
# shellcheck source=/dev/null
[ -r "$HOME/.bashrc.local" ] && . "$HOME/.bashrc.local"
