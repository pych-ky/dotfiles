---
name: verify
description: dotfiles の共通規約か実行前ガードを変えたとき、または push が agent-verify の検査で止まったときに、Claude Code・Codex・Antigravity CLI・GitHub Copilot CLI の実際のセッションで規約の読み込みとガードの動作を確かめる。
---

# 共通規約と実行前ガードの動作確認

対象のファイルは `scripts/verify.py` の `TARGETS` にある。非公開の規約も含む。

1. 規約を変えたら `~/.local/bin/link-dotfiles --agent-instructions-only` で反映する
2. ガードの判定を変えたら、変えた点の「止める例」と「通す例」を作業ツリー外のファイルに1行ずつ書く

   ```text
   deny: 止めるコマンド
   allow: 通すコマンド
   ```

   - ガードが効かなければ実際に実行されるので、実行されても害のないコマンドだけを書く
   - コマンドは編集ツールでファイルに書き、シェルの引数やヒアドキュメントに載せない
3. リポジトリのルートで実行する。4つのツールが並列で動き、30秒ほどで終わる

   ```sh
   .agents/skills/verify/scripts/verify.py                  # 規約だけを変えたとき
   .agents/skills/verify/scripts/verify.py --cases <ファイル>  # ガードの判定を変えたとき
   ```

   Codex からはサンドボックスの中で別の Codex を起動できないため、Orca のターミナルで実行する

結果の扱い:

- `ok`: 規約の `##` の見出しがすべて読み込まれ、通す例と止める例が期待どおりだった
- `failed`: 期待と違う。原因を直して、もう一度実行する
- `pending`: 利用枠切れ・未ログイン・時間切れなどで確かめられなかった。`failed` がなく、1つでも `ok` なら push は止まらない。報告に未確認のツールと理由を書き、使えるようになったら引数なしで実行すると残りだけ確かめる。`--cases` を使ったときは、同じファイルを付けて実行し直す
