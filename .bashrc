# Bash 対話シェル設定

eval "$(/opt/homebrew/bin/brew shellenv bash)"

# PATH 優先順: ~/.local/bin → Homebrew Git → OrbStack
for dir in "$HOME/.orbstack/bin" "$HOMEBREW_PREFIX/opt/git/bin" "$HOME/.local/bin"; do
  [ -d "$dir" ] || continue
  # 引き継いだ PATH の後ろにあっても先頭へ移す
  PATH=":$PATH:"
  PATH="$dir${PATH//:$dir:/:}"
  PATH="${PATH%:}"
done
unset dir

eval "$(mise activate bash)"

. "$HOME/.shell/functions/claude.sh"
. "$HOME/.shell/functions/codex.sh"
. "$HOME/.shell/functions/ghq.sh"

[[ $- == *i* ]] && eval "$(fzf --bash)"

# 組織設定・ツールの自動追記はローカル設定へ
# shellcheck source=/dev/null
[ -r "$HOME/.bashrc.local" ] && . "$HOME/.bashrc.local"
