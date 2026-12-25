# Bash ログインシェル設定

. "$HOME/.bashrc"

# 非対話ログインでもプロジェクトの指定版を選ぶ
[[ $- == *i* ]] || eval "$(mise activate bash --shims)"
