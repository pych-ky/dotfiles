# dotfiles

macOS・シェル・開発ツール・AI エージェントの個人用設定。

## 一括セットアップ

- 対話可能なローカル端末と `sudo` 権限が必要
- スクリプトには `sudo` を付けない

```sh
git clone https://github.com/pych-ky/dotfiles.git &&
  cd dotfiles &&
  ./bootstrap.sh
```

多くの設定はリンクされ、リポジトリの編集がそのまま実環境へ反映される。
macOS 設定の一部は再ログイン後に反映される。
一括セットアップが完了したら[手動セットアップ](#手動セットアップ)へ進む。

## 手動セットアップ

### macOS のシステム設定

- システム設定 > プライバシーとセキュリティ
  - 必要なアプリにフルディスクアクセス・アクセシビリティ・入力監視を許可
  - ログイン項目の登録には、オートメーションで System Events を許可
- システム設定 > 一般 > ログイン項目と拡張機能
  - 「ログイン時に開く」: Stats の登録を確認
  - 「アプリのバックグラウンドでのアクティビティ」: Karabiner・Logi Options+・Logitech Inc をオン
  - 拡張機能 > Driver Extensions: Karabiner DriverKit VirtualHIDDevice をオン
- システム設定 > メニューバー: アプリの表示を許可
- メニューバーの日本語入力メニュー > ユーザ辞書を編集
  - `しかく` → `■` / `ほし` → `★` / `やじるし` → `→` / `かっこ` → `「」` を登録

### Aqua Voice

- 初回起動時にログインし、マイク・アクセシビリティの利用を許可する
- 「設定 > キーバインド」の「音声入力」に左 Control＋左 Option、「ハンズフリーで音声入力」に `F13` を割り当てる
- 「設定 > 一般 > フローティングバーを表示」をオフにする
- 「設定 > オーディオ > サウンド > バックグラウンドオーディオをミュート」をオフにする
- 「設定 > 音声入力 > ディープコンテキスト」をオンにする

### Muse

[公式配布](https://ai.meta.com/muse/download/)からダウンロードし、`Muse.app` を `/Applications` に配置する。
Homebrew 版は署名付き URL に対応できず無効化されている。

### Zoom

「設定 > キーボード ショートカット」で「ミーティング内チャットパネルの表示/非表示」に `⌘+F12` を割り当てる。

3440×1440 の画面で共有範囲を Rectangle の「右 2/3」に合わせるには、Zoom を終了してから実行する。

```sh
defaults write ZoomChat AS -dict-add lastsharerect '1149,0,2290,1345'
```

### Logi Options+

1. マウスの共通設定で、既定の「戻る」に `End`、「進む」に `Home` を割り当てる
2. Orca のアプリ別設定で「戻る」に「末尾に移動」(`Ctrl+End` → `Cmd+↓`)、「進む」に「先頭に移動」(`Ctrl+Home` → `Cmd+↑`) のマクロを追加する
3. 各マクロの各キー操作直前に `21ms` の待機を入れる

### Raycast

- Raycast 側の起動キーは初回設定で「Replace Spotlight」を選んで ⌘ Space にする（実際の起動は Karabiner の `Cmd+Space -> Raycast` が受け持つ）
  - 設定画面の録音欄で ⌘ Space を押すと、Karabiner が Space を横取りし、左 ⌘ の単押しとして登録される

### キーボード

- 外付けキーボードは Mac モードを使う

#### Keychron K8 Pro のレイアウト

1. USB 接続し、本体を Cable・Mac モードにする
2. [VIA](https://usevia.app/) の Save + Load で[レイアウト](macos/keychron_k8_pro_ansi_rgb.layout.json)を読み込む
   - 機種定義が必要なら、[Keychron 公式配布](https://www.keychron.com/pages/firmware-and-json-files-of-the-keychron-qmk-k-pro-and-k-max-series-keyboards)の K8 Pro ANSI RGB v1.7 を使う
3. Karabiner の Keychron 機器設定で Simple Modifications を空にする
4. 左 Ctrl 位置でのコピー、かな・英数、F13、Fn 音量操作を確認する

### Claude Code のブラウザ連携

#### Claude in Chrome

1. Edge で Chrome ウェブストアから [Claude 拡張機能](https://chromewebstore.google.com/detail/claude/fcoeoabgfenejglbffodgkkbkcdhcgfn) を追加し、Claude Code と同じアカウント・組織でログインする
2. Claude Code で `/chrome` を実行し、既定で有効にする項目を選ぶ
   - 初回に拡張機能が検出されなければ Edge を再起動する

#### Playwright MCP（Chrome 明示時用）

- Chrome 用は `claude mcp add --scope user playwright-chrome -- /opt/homebrew/bin/playwright-mcp --cdp-endpoint=chrome` で登録する
- Chrome を使う場合は `chrome://inspect/#remote-debugging` で「Allow remote debugging for this browser instance」を有効にする
- 接続時にブラウザの確認ダイアログが表示されたら、接続を許可する

### GitHub Copilot CLI の Playwright MCP

- Chrome 用は `copilot mcp add playwright-chrome --env PLAYWRIGHT_MCP_OUTPUT_DIR=/private/tmp/playwright-mcp --env PLAYWRIGHT_MCP_OUTPUT_MAX_SIZE=52428800 -- /opt/homebrew/bin/playwright-mcp --cdp-endpoint=chrome` で登録する

### Playwright 拡張機能接続

ログイン済みの Edge を、リモートデバッグの許可画面を出さず、前面にも出さずに裏側のタブで操作する MCP。
Antigravity CLI と Codex には一括セットアップで登録される。
キーチェーンに接続用のトークンを登録するまでは起動しない。

1. Edge で Chrome ウェブストアから [Playwright Extension](https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm) を追加する
2. ツールバーの拡張機能のアイコンを押して開く画面に表示される `PLAYWRIGHT_MCP_EXTENSION_TOKEN=…` のうち、`=` のあとの値だけをコピーする
3. 次のコマンドを実行し、入力を求められたらコピーした値を貼り付ける

```sh
security add-generic-password -s playwright-mcp-extension-token -a "$USER" -w
```

拡張機能を入れ直したときや「Rotate token」でトークンを変えたときは、`-U` を付けて登録し直す。

- Claude Code は `claude mcp add --scope user playwright-extension -- "$HOME/.local/bin/start-playwright-extension-mcp"` で登録する
- GitHub Copilot CLI は `copilot mcp add playwright-extension --env PLAYWRIGHT_MCP_OUTPUT_DIR=/private/tmp/playwright-mcp --env PLAYWRIGHT_MCP_OUTPUT_MAX_SIZE=52428800 -- "$HOME/.local/bin/start-playwright-extension-mcp"` で登録する
  - 起動時の通信タイムアウトで `playwright-extension` などのユーザー設定 MCP サーバーがブロックされたときは、通信回復後に同じセッションで `/mcp reload` を実行すると復旧する
  - OS の自動プロキシ設定（PAC）経由でタイムアウトする場合は、環境変数 `COPILOT_SYSTEM_PROXY=0` で自動適用を無効化できる（明示的な `HTTP_PROXY`・`HTTPS_PROXY` は引き続き有効）

## 個別セットアップ

### Homebrew パッケージ

Brewfile にある未導入のパッケージを導入する。

```sh
brew bundle --no-upgrade --file=macos/Brewfile
```

導入済みパッケージも更新する。

```sh
brew bundle upgrade --file=macos/Brewfile
```

### シンボリックリンク

まず配置内容を確認する。

```sh
./scripts/link-dotfiles.sh --dry-run
```

差異があれば、端末の変更をリポジトリや `~/.zshrc.local` などへ取り込んでから配置する。

```sh
./scripts/link-dotfiles.sh
```

### 共通設定

反映したい設定に対応するスクリプトを実行する。

- Git は `./scripts/setup-git.sh`
- macOS は `./scripts/setup-macos.sh`。電源管理も反映する場合は事前に `sudo -v` で認証する
- Typeless は `./scripts/setup-typeless.sh`
- Orca は `./scripts/setup-orca.sh`
- メニューバーは `./scripts/setup-menubar.sh`
- Codex Custom Pets は `./scripts/setup-pets.sh`
- Agent Skills は `./scripts/setup-skills.sh`
- Cua Driver は `./scripts/setup-cua-driver.sh`

Codex Custom Pets と Agent Skills のセットアップでは、対象リポジトリが未取得の場合だけ clone する。
既存の clone を更新する手順は各リポジトリの README を参照する。 [Codex Custom Pets](https://github.com/pych-ky/codex-custom-pets#readme)・[Agent Skills](https://github.com/pych-ky/agent-skills#readme)

### Node の CLI 復元

- Node の導入・更新時に CLI の復元が失敗した場合は、原因を解消して `mise install node` を再実行する

## 設定の管理

勤務先固有の情報・設定は公開側に置かず、必要なものだけ `dotfiles-private` で管理する。

### 文章ルールと ChatGPT のカスタム指示

- 推敲ルールは[共通本文](etc/ai-instructions/japanese-writing.md)で変更し、各ツールの常時適用される指示と [ChatGPT 用本文](etc/chatgpt/custom-instructions.txt)へ反映する
- ChatGPT 用本文は全文を「設定 > パーソナライズ > ChatGPT のカスタム指示」に貼り付けて保存し、開き直して一致を確認する
- アプリ側で変更した場合は、共通ルールの変更を共通本文へ、それ以外を ChatGPT 用本文へ取り込む

### コピーする設定

Codex Browser Use・Codex CLI と Orca のプロファイル・Orca キー設定・Computer Use 常時許可一覧はリンクせずコピーする。

- アプリ側の変更は、共通化する分だけ次回セットアップ前にリポジトリへ取り込む
- Orca キー設定の反映後は、Orca のキーボード設定で再読み込みするか再起動する

### Claude Code

共通設定は `etc/claude-code/settings.json`。

- 変更後は `./scripts/link-dotfiles.sh --claude-settings-only` を実行し、Claude Code を再起動する
- 端末・Orca ペインでは `claude` 関数が `--settings` で共通設定を渡す
  - `--settings` を渡さずに起動するには `command claude` を使う
- IDE 拡張・Desktop 向けの `/Library/Application Support/ClaudeCode/managed-settings.json` は、組織配布があればそちらが優先される
- `~/.claude/settings.json` は Git 管理外で、Orca フック・プラグイン・`/model` の保存先
- Orca は設定を同期するため、専用ファイルを dotfiles へリンクせず、共通設定も重複させない

### Codex の設定

共通の既定値・権限は `etc/codex/config.toml`。

- 既定モデルの変更後は `./scripts/setup-codex.sh` で通常アプリ・Orca のモデル保存値を揃える
- シェル関数を経由しない CLI には `--no-daemon --profile cli` を付ける
- Orca のターミナルは起動引数でモデルを指定するため、セッション中のモデル切替は次の起動に持ち越されない
  - 既定モデルを変えるときは `macos/orca.json` の `agentDefaultArgs.codex`・`agentLaunchChoices.codex`・`nativeChatSessionOptions.codex` を揃える
  - 変更後は Orca を終了してから `./scripts/setup-orca.sh` を実行する
- Codex 画面・Chrome / Edge 拡張はアプリが管理する端末固有の `~/.codex/config.toml` を共有する
  - Orca の通常の `config.toml` も同じ内容に同期されるため、Orca 専用の設定には使わない
- 権限の変更後は、新規タスクで「保護付きフルアクセス」が選ばれていることを確認する
  - 既存タスクは旧承認方式を引き継ぐ
- 組み込みの「フルアクセス」を選び直すと承認方式が `never` に戻る

### Antigravity CLI

`./scripts/link-dotfiles.sh` でモデル、サンドボックス、実行前ガード、終了時の差分検査、利用枠表示と MCP の設定を反映する。
既定モデルを変えるときは `.gemini/antigravity-cli/settings.json` と Orca の起動引数（`macos/orca.json`）を揃える。
Linear は初回に本人が `agy` の `/mcp` で `linear` を選び、`Authenticate` からログインする。

### GitHub Copilot CLI

単体で起動したときの既定モデルと推論量は `.copilot/settings.json` で指定する。
`/config model` で選んだ既定モデルは `~/.copilot/settings.json` にだけ保存され、`./scripts/link-dotfiles.sh` を実行するとこのファイルの値に戻る。

- 既定モデルや推論量を変えるときは、`macos/orca.json` の `agentDefaultArgs.copilot`・`agentLaunchChoices.copilot` も揃え、`./scripts/setup-orca.sh` を実行する
- Orca のチャットは `copilot --acp` で起動し、`.copilot/settings.json` のモデルを使わない

### Hermes Agent

- 更新は `hermes update` で行う
- Homebrew 版は[公式サポート対象外](https://hermes-agent.nousresearch.com/docs/getting-started/platform-support)のため使わない
- 端末へ適用する設定は dotfiles に置き、会話・スケジュール参照用の personal-ai-assistant には置かない
- 設定は `./scripts/setup-hermes.sh` で適用する。変更時は編集して再実行する
- `~/.hermes/config.yaml` はリンクせず、認証情報・会話履歴・自動生成状態も Git 管理外にする
- 認証は `hermes auth add openai-codex --type oauth --browser` で ChatGPT にログインする
  - 既存の Codex・Claude Code の認証は共有されない
- 初回起動時と変更時に `.hermes/hooks/pre-tool-guard.sh` の実行を承認し、`hermes hooks doctor` で確認する
  - 未承認の hook は実行されない

ローカル実行は OS の隔離環境ではなく、ガードは直接記述された既知の危険操作を静的に検査する。
動的に組み立てたパス、`execute_code` などインタプリタへ渡すコード、起動済みプロセスへ送る標準入力、外部 CLI 内部の処理は追跡しない。
フックはプロセスの作業ディレクトリを基準にするため、`terminal` の `cd` やセッションの作業場所変更後は相対パスがずれ、見逃し・誤拒否が起こりうる。
手動承認は危険パターンに一致したコマンドが対象で、チェックポイントも shell による全変更の復旧を保証しない。

### Cua Driver

- 初回の権限付与は通常のターミナルで `./scripts/setup-cua-driver.sh` を実行し、macOS のアクセシビリティ・画面収録を許可する
- 更新は `cua-driver update --apply` で行う
- 登録先の反映方法
  - Codex（`etc/codex/config.toml`）・Antigravity CLI（`.gemini/config/mcp_config.json`）は `./scripts/link-dotfiles.sh`
  - Hermes Agent は `./scripts/setup-hermes.sh`
  - Claude Code・GitHub Copilot CLI とスキルパックは `./scripts/setup-cua-driver.sh`
