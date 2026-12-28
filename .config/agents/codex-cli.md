# Codex から別の Codex CLI を起動するとき

- Codex のサンドボックス内からは、Orca のターミナルで追加の Codex CLI を起動する
- 追加の Codex もサンドボックスを有効にし、起動環境の既定モデル・推論設定を保つ
- macOS の入れ子制限（`sandbox_apply: Operation not permitted`）で止まっても、サンドボックスの無効化や同じ起動の権限昇格で迂回しない
