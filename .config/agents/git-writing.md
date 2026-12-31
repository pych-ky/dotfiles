# Git の命名と PR 本文

- 命名前に直近・類似の履歴を調べる。自動生成名や本人が不適切とした旧名は使わず参考にもしない。本人の指示とリポジトリ規約を優先する
- `~/.local/state/dotfiles/allow-ai-coauthor` がある間は、本人所有のリポジトリに限り、変更を共同で作った AI の `Co-authored-by` を付けてもよい。作者・コミッターは本人のままにする
- ほかの持ち主では形式・言語・語彙・文体・粒度、PR のタイトル・本文の言語・表記・テンプレートを既存に合わせる。ユーザー所有では規約に合う例だけ参考にし、PR タイトル・本文は簡潔な日本語にする
- PR 本文の作成・更新では、リポジトリのテンプレートと必須項目を守り、変更の目的・要点、レビューで確認してほしい点、検証結果と未確認事項に絞る。試行錯誤の経緯は省き、長い plan やログは要約して詳細を折りたたむ
- ユーザー所有の作業ブランチは短い英語で、機能追加 `feature`、不具合 `bugfix`、本番緊急 `hotfix`、リリース準備 `release`、文書・依存・設定等の保守 `chore` を選ぶ
- ユーザー所有では [Conventional Branch 1.1.0](https://conventionalbranch.org/v1.1.0/spec.json) と [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/) に従う。ブランチは `python3 ~/.config/agents/check-git-name.py branch <名前>`、コミット（squash・merge 含む）は同じスクリプトの `commit <件名>` で検査する
