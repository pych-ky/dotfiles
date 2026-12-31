#!/usr/bin/env python3
"""Bash コマンドの静的検査"""

import json
import os
import re
import shlex
import sys


class Denied(Exception):
    """deny として返す危険操作"""


CREDENTIAL_REASON = (
    "認証情報ファイルの直接読み取り・持ち出しは許可していません。"
    "ファイルの有無は test -f で、ログイン状態は gh auth status など値を表示しないコマンドで確かめてください。"
)
SECRET_OUTPUT_REASON = (
    "資格情報や秘密値を直接出力・取得する操作は許可していません。"
    "ログイン状態は gh auth status など値を表示しないコマンドで確かめ、認証は各 CLI の内部処理に任せてください。"
    "値そのものが必要なら本人に操作を頼んでください。"
)
DESTRUCTIVE_REASON = (
    "強制的な変更破棄、検証の迂回、ディスクの破壊は許可していません。"
    "git switch・git revert など変更を消さない操作を使い、検査で止まったら原因を直してください。"
    "ほかに方法がなければ、対象と失われる変更を示して本人に手動での実行を頼んでください。"
)
EXEC_OVERRIDE_REASON = (
    "保護機構や認証処理を迂回する実行設定は許可していません。"
    "今のフックと認証設定のまま実行し、止まったら表示された原因を直してください。"
    "設定の変更が必要なら本人に頼んでください。"
)
GOOGLE_MODEL_REASON = (
    "Gemini CLI への自動依頼や、Gemini のモデルを呼ぶ Google API への直接接続は禁止されています。"
    "Gemini に依頼するなら公式の Antigravity CLI（agy）を使ってください。"
)
OPENCODE_REASON = "OpenCode の直接起動は禁止です。delegate-opencode に依頼文を標準入力で渡してください。"
GHTKN_REASON = "ghtkn の exec・get・git-credential は許可していません。GitHub の操作は git と認証済みの gh を使ってください。"
PACKAGE_RUNNER_REASON = (
    "その場でパッケージを取得・実行するコマンド（npx・pnpx・pnx・bunx・npm exec・npm x・pnpm dlx・yarn dlx・bun x・各ツールの create）は、"
    "1Password の認証を求めることがあるため許可していません。端末にある既存コマンド（Markdown の検査は markdownlint-cli2）か、"
    "プロジェクトの依存を npm run・pnpm exec で使ってください。必要なら本人に手動での実行を頼んでください。"
)

# 各行は「コマンド 引数…」の正規表現で、各語に全体一致する引数がこの順に現れれば拒否する（間に他の引数があってもよい）
SECRET_OUTPUTS = r"""
    aws codeartifact get-authorization-token
    aws configure export-credentials
    aws configure get|set (?i:.*(?:secret|token|password).*)
    aws ecr|ecr-public get-login-password|get-authorization-token
    aws eks get-token
    aws iam create-access-key
    aws kms decrypt
    aws rds generate-db-auth-token
    aws s3 presign
    aws secretsmanager get-secret-value|batch-get-secret-value
    aws ssm get-parameter.* --with-decryption
    aws sso get-role-credentials
    aws sts assume-.*|get-.*-token
    (?:docker|git)-credential-.+
    gcloud auth print-access-token|print-identity-token|print-refresh-token
    gcloud secrets versions access
    gh auth status --show-token|-t
    gh auth token|git-credential
    git credential fill
    git credential-.+
    kubectl|oc config view --raw|--flatten
    kubectl|oc create token
    kubectl|oc get|describe|extract (?:.*,)?secrets?(?:[./,].*)?
    oc whoami --show-token|-t
    op item|document get
    op read|inject|run
    op signin --raw|--force|-f
    security dump-keychain
    security find-generic-password|find-internet-password -[A-Za-z]*[gw][A-Za-z]*
    terraform|terragrunt output [^-].*|-json|-raw|--json|--raw
    terraform|terragrunt show -json|--json
    terraform|terragrunt state pull|show
    uv auth token
"""
DESTRUCTIVE_OPERATIONS = r"""
    dd of=/dev/(?:r?disk|sd|nvme).*
    diskutil (?i:apfs|ap) (?i:deletecontainer|deletevolume|deletevolumegroup)
    diskutil (?i:erasedisk|erasevolume|partitiondisk|zerodisk|randomdisk|secureerase|reformat)
    git checkout|switch --force|--discard-changes|-[A-Za-z]*f[A-Za-z]*
    git clean --force|-[A-Za-z]*f[A-Za-z]*
    git commit -[A-Za-z]*n[A-Za-z]*
    git commit|merge|rebase|push --no-verify
    git push --force|--mirror|--prune|-[A-Za-z]*f[A-Za-z]*|\+.+
    git reset --hard
    git stash clear
    mkfs.*|newfs.*
"""
EXEC_OVERRIDES = r"""
    git -c|--config (?i:core\.hookspath|core\.askpass|credential\.(?:.+\.)?helper)=.*
    git config (?i:core\.hookspath|core\.askpass|credential\.(?:.+\.)?helper) [^-].*
    git config --unset|--unset-all|unset (?i:core\.hookspath)
"""
RULES = [
    (reason, line.split())
    for table, reason in (
        ("ghtkn exec|get|git-credential", GHTKN_REASON),
        (SECRET_OUTPUTS, SECRET_OUTPUT_REASON),
        (DESTRUCTIVE_OPERATIONS, DESTRUCTIVE_REASON),
        (EXEC_OVERRIDES, EXEC_OVERRIDE_REASON),
    )
    for line in table.strip().splitlines()
]

GEMINI_MODEL = r"(?:google/|publishers/google/models/)?gemini(?:-[\w.-]+)?"
GOOGLE_MODEL_URL = re.compile(r"""
    (?:https?://)? (?:[^/?\#\s@]+@)?
    (?:
        (?P<vertex>(?:[\w-]+-)?aiplatform)
      | (?:[\w-]+-)?businessaicode | aicode | cloudaicompanion
      | (?:daily-)?cloudcode-pa | generativelanguage
    )
    (?:\.(?:[\w-]+\.rep|mtls))? \.googleapis\.com\.?
    (?::[0-9]+)? (?P<target>[/?\#]\S*)?
""", re.X | re.I)
# その場でパッケージを取得・実行するコマンドと、同じ働きのサブコマンド（値を取るオプションの値はサブコマンドと見なさない）
PACKAGE_RUNNERS = {"bunx", "npx", "pnpx", "pnx"}
PACKAGE_RUNNER_SUBCOMMANDS = {
    "bun": {"create", "x"},
    "npm": {"create", "exec", "x"},
    "pnpm": {"create", "dlx"},
    "yarn": {"create", "dlx"},
}
PACKAGE_MANAGER_VALUE_OPTIONS = {"-C", "-F", "-w", "--cwd", "--dir", "--filter", "--prefix", "--workspace"}
HTTP_CLIENTS = {"curl", "http", "https", "wget", "xh", "xhs"}
HTTP_DATA_OPTIONS = {
    "-d", "-e", "-H", "-o", "-w", "--data", "--data-ascii", "--data-binary", "--data-raw",
    "--data-urlencode", "--header", "--json", "--output", "--post-data", "--referer", "--write-out",
}
ORCA_LAUNCH_COMMANDS = {
    ("agent", "launch"), ("automations", "create"), ("automations", "edit"),
    ("orchestration", "worker-start"), ("worktree", "create"),
}
RUNNER_VALUE_OPTIONS = {
    "caffeinate": {"-t", "-w"},
    "env": {"-C", "-u", "--chdir", "--unset"},
    "exec": {"-a"},
    "nice": {"-n", "--adjustment"},
    "sudo": {"-g", "-u", "--group", "--user"},
    "timeout": {"-k", "-s", "--kill-after", "--signal"},
    "xargs": {"-E", "-I", "-L", "-n", "-P", "-s"},
}

# 認証情報の保管先（小文字化した絶対パスのどの階層にあっても一致）
CREDENTIAL_PATH = re.compile(r"""/(?:
    \.env[^/]* | secrets | credentials
  | \.ssh(?!/[^/]*\.(?:pub|crt|cer)$) | \.gnupg | library/keychains
  | \.aws(?:$|/(?:credentials[^/]*|login|sso|cli)) | \.azure | \.config/gcloud
  | gcloud/(?:application_default_credentials\.json|credentials\.db|access_tokens\.db)[^/]*
  | \.kube/config[^/]* | gh/hosts\.yml[^/]* | \.docker/config\.json | (?:containers|\.?composer)/auth\.json
  | \.ocm\.json | ocm/ocm\.json[^/]* | helm/(?:repositories\.yaml|registry/config\.json)[^/]*
  | \.terraform\.d/credentials\.tfrc\.json | \.terraformrc | [^/]*\.tfstate[^/]* | \.vault-token
  | \.?cargo/credentials\.toml | pypoetry/auth\.toml | \.bundle/config | pip\.conf
  | \.git-credentials | \.netrc | \.pgpass | \.?pg_service\.conf | \.pypirc | \.curlrc | \.wgetrc
  | \.(?:zsh|bash)_(?:history|sessions) | fish_history
  | \.claude/(?:\.credentials\.json|shell-snapshots|backups) | \.claude\.json(?:\.backup)?
  | \.gemini/(?:oauth_creds\.json|mcp-oauth-tokens\.json|antigravity(?:-cli)?/mcp_oauth_tokens\.json)
  | \.codex(?:-account-[^/]+)?/(?:auth\.json|\.credentials\.json|shell_snapshots)
  | orca/codex-(?:runtime-home|accounts/[^/]+)
    /(?:home/auth|system-default-auth|system-default-runtime-logout|shared-runtime-auth-provenance)\.json
  | \.hermes/(?:profiles/[^/]+/)?(?:
        (?:\.anthropic_oauth\.json|auth\.json|auth\.lock|auth/google_oauth\.json
          |cache/bws_cache(?:\.enc)?\.json|config\.yaml|webhook_subscriptions\.json)[^/]*
      | backups | browser[-_]profiles? | mcp-tokens | state-snapshots | vault
    )
  | hermes-snap-[^/]+\.sh(?:\.tmp\.[^/]+)?
  | id_(?:rsa|dsa|ecdsa|ed25519)(?![^/]*\.pub$)[^/]*
  | [^/]*\.(?:p12|pfx|p8|ppk|key|pem|der|keystore|jks|kdbx)
  | [^/]*(?:service[-_]account|client[-_]secret|application_default_credentials)[^/]*\.json
)(?=/|$)""", re.X)
SECRET_WORDS = re.compile(
    r"(?:^|_)(?:TOKENS?|SECRETS?|PASSWORD|PASSWD|CREDENTIALS?|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY)(?:_|$)"
)
HOME_VARIABLES = {"HOME": "~", "CODEX_HOME": "~/.codex", "HERMES_HOME": "~/.hermes"}

# 本文を出力・複製・送信するコマンド
PATTERN_FIRST = {"awk", "egrep", "fgrep", "gawk", "grep", "gsed", "jq", "mawk", "nawk", "rg", "sed", "yq"}
COPIERS = {"cp", "rsync", "scp"}
READERS = PATTERN_FIRST | COPIERS | set("""
    base32 base64 cat comm curl cut dd diff head hexdump less
    more nl od paste sort strings tail tar uniq xxd
""".split())
# 引数を子コマンドとして起動するコマンドと、-- の後ろを子コマンドとして起動するコマンド
RUNNERS = set("arch builtin caffeinate command coproc env exec nice nohup sudo time timeout xargs".split())
DELEGATORS = {"docker", "kubectl", "mise", "npm", "npx", "oc", "pnpm", "yarn"}
SHELLS = {"bash", "dash", "ksh", "sh", "zsh"}
KEYWORDS = {"!", "do", "elif", "else", "if", "then", "until", "while", "{"}

ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
# ${NAME:+…} は値を出力しない
EXPANSION = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)(?![A-Za-z0-9_])(?!:?\+)")
HEREDOC = re.compile(
    r"((?<!<)<<-?[ \t]*(['\"]?)([^\s'\"<>|&;()]+)\2)([^\n]*)\n(.*?)^[ \t]*\3[ \t]*$", re.S | re.M
)
TOKEN = re.compile(r"""
    (?P<blank>[ \t\r]+)
  | (?P<continuation>\\\n)
  | (?P<comment>(?<![^\s;&|()<>])\#[^\n]*)
  | (?P<single>'[^']*')
  | (?P<escape>\\.)
  | (?P<operator>
        (?:(?<![^\s;&|()<>])\d+(?=[<>]))?(?:<<<|<<-?|[<>]&|&>>?|>>|>\||<>|[<>])
      | \|\||&&|;;|[;&|()\n]
    )
  | (?P<plain>`[^`]*`|.)
""", re.X | re.S)


def expand(value):
    """~ とホームを指す変数を展開"""
    return os.path.expanduser(re.sub(
        r"\$(?:(\w+)|\{(\w+)\})",
        lambda match: HOME_VARIABLES.get(match[1] or match[2], match[0]),
        value,
    ))


def expand_braces(value):
    """{a,b} の書き方を展開したパスを順に返す"""
    # jq --argjson などのオブジェクトを展開すると、配列の長さに応じて組み合わせが急増する
    match = re.search(r'\{(?!\s*"[^"]*"\s*:)([^{}]*,[^{}]*)\}', value)
    if not match:
        yield value
        return
    for part in match[1].split(","):
        yield from expand_braces(value[:match.start()] + part + value[match.end():])


def credential_path(value, cwd):
    """認証情報を指すパスか判定（本文は読まず、symlink の解決先も対象）"""
    if not value:
        return False
    paths = (os.path.join(cwd, expand(path)) for path in expand_braces(value))
    return any(
        CREDENTIAL_PATH.search(spelling.casefold())
        for path in paths
        for spelling in (os.path.normpath(path), os.path.realpath(path))
    )


def secret_name(name):
    """変数名・設定キーが秘密値を表すか判定（パスを指す名前は除く）"""
    name = name.upper()
    return bool(SECRET_WORDS.search(name)) and not name.endswith(("_DIR", "_FILE", "_PATH"))


def in_order(patterns, args):
    """各正規表現に全体一致する引数が、この順に現れるか判定"""
    remaining = iter(args)
    return all(any(re.fullmatch(pattern, arg) for arg in remaining) for pattern in patterns)


def option_values(args, names):
    """指定されたオプションの値を取り出す"""
    for index, arg in enumerate(args):
        if arg == "--":
            break
        option, equals, value = arg.partition("=")
        if option in names:
            if equals:
                yield value
            elif index + 1 < len(args):
                yield args[index + 1]


def google_model_command(command, args):
    """Gemini CLI の自動呼び出し・Google API への直接接続に使う既知のコマンドか判定"""
    if args in (["--help"], ["-h"], ["--version"]):
        return False
    if command in {"gemini", "gemini-cli"}:
        return args != ["-v"]
    if command in {"bunx", "npx", "pnpx"} or command == "npm" and args[:1] in (["exec"], ["x"]):
        return any(re.fullmatch(r"@google/gemini-cli(?:@[^\s]+)?", arg.removeprefix("--package=")) for arg in args)
    if command in HTTP_CLIENTS:
        for previous, arg in zip([command, *args], args):
            if previous in HTTP_DATA_OPTIONS:
                continue
            url = GOOGLE_MODEL_URL.fullmatch(arg.removeprefix("--url="))
            if url and (
                not url["vertex"]
                or re.search(rf"/models/{GEMINI_MODEL}(?:[:/?#]|$)", url["target"] or "", re.I)
                or any(re.search(rf'"model"\s*:\s*"{GEMINI_MODEL}"', value, re.I) for value in args)
            ):
                return True
        return False
    if command == "orca" and tuple(args[:2]) in ORCA_LAUNCH_COMMANDS:
        subcommand, args = args[:2], args[2:]
        agents = [value for value in option_values(args, {"--agent", "--provider"}) if value != "bot"]
        if "gemini" in agents:
            return True
        if agents in (["copilot"], ["antigravity"]):
            return False
        models = list(option_values(args, {"--model"}))
        if subcommand[0] == "automations":
            for extra in option_values(args, {"--extra-agent-args"}):
                models.extend(option_values(shlex.split(extra), {"-m", "--model"}))
        # 既存 Bot では、起動先の指定がなければモデル名だけで GitHub Copilot と区別できない
        return any(
            (agents or "/" in value) and re.fullmatch(rf"{GEMINI_MODEL}(?::[\w.-]+)?", value, re.I)
            for value in models
        )
    if command not in {"claude", "codex", "codexx"}:
        return False
    if any(re.fullmatch(GEMINI_MODEL, value, re.I) for value in option_values(args, {"-m", "--model", "--fallback-model"})):
        return True
    return command in {"codex", "codexx"} and any(
        key.strip() in {"model", "model_provider"} and re.fullmatch(GEMINI_MODEL, value.strip().strip("\"'"), re.I)
        for key, _, value in (arg.partition("=") for arg in option_values(args, {"-c", "--config"}))
    )


def package_runner(command, args):
    """その場でパッケージを取得・実行するコマンドか判定（サブコマンドは最初の位置引数で見る）"""
    if command in PACKAGE_RUNNERS:
        return True
    subcommands = PACKAGE_RUNNER_SUBCOMMANDS.get(command, ())
    for option, arg in zip([command, *args], args):
        if not arg.startswith("-") and option not in PACKAGE_MANAGER_VALUE_OPTIONS:
            return arg in subcommands
    return False


def check_common(argv, cwd):
    """秘密の取得・重大な破壊・保護機構の迂回・その場でのパッケージ取得にあたるコマンドを拒否"""
    command, args = os.path.basename(argv[0]).casefold(), argv[1:]
    # 除外指定（--exclude の値・! で始まる glob）、ファイルの絞り込み条件（--include・rg の glob と type）の値と数値は読み取り対象ではない
    operands = [
        arg for option, arg in zip(argv, args)
        if arg and not arg.startswith(("-", "!")) and not arg.isdigit() and not option.startswith("--exclude")
        and option != "--include"
        and not (command == "rg" and option in {"-g", "--glob", "--iglob", "-G", "--glob-not", "-t", "--type", "-T", "--type-not"})
    ]
    # help・版数の表示は実行を伴わない（-- より後ろは子コマンドの引数）
    if not {"--help", "--version"} & set(args[:args.index("--")] if "--" in args else args):
        for reason, (name, *patterns) in RULES:
            if re.fullmatch(name, command) and in_order(patterns, args):
                raise Denied(reason)
        if command == "printenv" and (not operands or any(map(secret_name, operands))) or (
            command == "env" and all(arg.startswith("-") or "=" in arg for arg in args)
        ):
            raise Denied(
                "環境変数の一括出力・秘密値の表示は許可していません。必要な変数だけを printenv PATH のように名前で指定し、"
                '秘密値は設定の有無だけを test -n "$変数名" で確かめてください。'
            )
        if package_runner(command, args):
            raise Denied(PACKAGE_RUNNER_REASON)
    if command == "rm" and in_order([r"--recursive|-[A-Za-z]*[rR][A-Za-z]*"], args):
        for target in args:
            path = os.path.realpath(os.path.join(cwd, expand(target)))
            if re.sub(r"/\*$", "", path) in {"", "/", os.path.realpath(expand("~"))}:
                raise Denied("ルート・ホーム全体の再帰削除は許可していません。消す対象のフォルダを具体的なパスで指定してください。")
    if command in READERS:
        if command in PATTERN_FIRST:
            # -e の値はパターン。-e も -f（パターン・プログラムのファイル）もなければ、最初の位置引数がパターン・プログラム
            patterns = [arg for option, arg in zip(argv, args) if option in {"-e", "--expression", "--regexp"}]
            first = 0 if patterns or {"-f", "--file", "--from-file"} & set(args) else 1
            operands = [operand for operand in operands if operand not in patterns][first:]
        if command in COPIERS:
            operands = operands[:-1]
        if command == "dd":
            operands = [arg.partition("=")[2] for arg in args if arg.startswith("if=")]
        if command == "curl":
            # --upload-file の値と、-T・file://・@・< に続くファイルは、本文を送信・出力する（URL 中とパスの途中の @・< は除く）
            operands = [arg for option, arg in zip(argv, args) if option in {"-T", "--upload-file"}] + [
                arg[mark.end():].partition(";")[0]
                for arg in args if not re.match(r"(?!file:)[a-z]+://", arg)
                for mark in re.finditer(r"^-T|^file://|(?:^|[=;])[^/=;@<]*[@<]", arg)
            ]
        if any(credential_path(operand, cwd) for operand in operands):
            raise Denied(CREDENTIAL_REASON)


def check(argv, cwd, reject_google_models, apply_common_rules):
    """単純コマンドと、引数から実行するシェルコードを検査"""
    command, args = os.path.basename(argv[0]).casefold(), argv[1:]
    if reject_google_models and command == "opencode":
        raise Denied(OPENCODE_REASON)
    if reject_google_models and google_model_command(command, args):
        raise Denied(GOOGLE_MODEL_REASON)
    if apply_common_rules:
        check_common(argv, cwd)
    if reject_google_models and command == "orca":
        shell_options = {
            ("terminal", "create"): {"--command"}, ("terminal", "split"): {"--command"},
            ("terminal", "send"): {"--text"},
            ("automations", "create"): {"--precheck"}, ("automations", "edit"): {"--precheck"},
        }
        for code in option_values(args[2:], shell_options.get(tuple(args[:2]), ())):
            scan(code, cwd, apply_common_rules=False)
    if command in SHELLS:
        for index, arg in enumerate(args[:-1]):
            if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", arg):
                scan(args[index + 1], cwd, reject_google_models=reject_google_models, apply_common_rules=apply_common_rules)
    if command == "eval":
        scan(" ".join(args), cwd, reject_google_models=reject_google_models, apply_common_rules=apply_common_rules)
    if command in DELEGATORS and "--" in args[:-1]:
        runs_command = (
            command in {"kubectl", "mise", "npm", "oc", "pnpm", "yarn"} and args[:1] == ["exec"]
        ) or command == "npx" and args[:1] == ["--"]
        if apply_common_rules or runs_command:
            inspect(args[args.index("--") + 1:], cwd, reject_google_models and runs_command, apply_common_rules)


def wrapped_command_index(argv):
    """ラッパーに続く実行コマンドの位置を求め、子コマンドの引数は飛ばす"""
    index = 0
    while index < len(argv):
        runner = os.path.basename(argv[index])
        if runner not in RUNNERS or runner == "command" and argv[index + 1:index + 2] in (["-v"], ["-V"]):
            break
        index += 1
        while index < len(argv) and (argv[index].startswith("-") or ASSIGNMENT.match(argv[index])):
            option = argv[index]
            index += 2 if option in RUNNER_VALUE_OPTIONS.get(runner, ()) else 1
            if option == "--":
                break
        if runner == "timeout":
            index += 1
    return index


def inspect(argv, cwd, reject_google_models, apply_common_rules):
    """単純コマンドと、ラッパーが起動する子コマンドを検査"""
    # command -v・-V は子コマンドを起動しない
    runs = os.path.basename(argv[0]) in RUNNERS and argv[:2] not in (["command", "-v"], ["command", "-V"])
    command_index = wrapped_command_index(argv) if reject_google_models and runs else 0
    for index in range(len(argv) if runs else 1):
        google_model_check = reject_google_models and index == command_index
        if google_model_check or apply_common_rules:
            check(argv[index:], cwd, google_model_check, apply_common_rules)


def quote_end(text, start):
    """二重引用を閉じる " の位置（中のコマンド置換は対応する ) まで飛ばし、閉じていなければ末尾）"""
    while start < len(text) and text[start] != '"':
        if text.startswith("$(", start):
            start = closing(text, start + 2)
        else:
            start += 2 if text[start] == "\\" else 1
    return start


def closing(text, start):
    """$( に対応する ) の次の位置（引用内の括弧は数えず、閉じていなければ末尾）"""
    depth = 1
    while start < len(text) and depth:
        char = text[start]
        if char == '"':
            start = quote_end(text, start + 1) + 1
        elif char == "'":
            start = text.find("'", start + 1) + 1 or len(text)
        else:
            depth += (char == "(") - (char == ")")
            start += 2 if char == "\\" else 1
    return start


def live_part(body):
    """二重引用・未引用 heredoc の本文のうち、シェルが展開する部分（\\$ と \\` は展開しない）"""
    return re.sub(r"\\(.)", lambda match: "" if match[1] in "$`" else match[0], body, flags=re.S)


def substitutions(live):
    """シェルが展開する部分に含まれるコマンド置換の本文"""
    bodies, start = re.findall(r"`([^`]*)`", live), live.find("$(")
    while start >= 0:
        end = closing(live, start + 2)
        bodies.append(live[start + 2:end].removesuffix(")"))
        start = live.find("$(", end)
    return bodies


def tokenize(text):
    """演算子（文字列）と語（引用を解除した値, シェルが展開する部分）に分割"""
    tokens, value, live, index = [], None, "", 0
    while index < len(text):
        match = TOKEN.match(text, index)
        kind, piece = match.lastgroup, match.group()
        # 二重引用と引用外のコマンド置換は、対応する終わりまでを語の一部とする
        if piece == '"':
            kind, piece = "double", text[index:quote_end(text, index + 1) + 1]
        elif text.startswith("$(", index):
            piece = text[index:closing(text, index + 2)]
        index += len(piece)
        if kind in {"blank", "comment", "operator"}:
            if value is not None:
                tokens.append((value, live))
                value, live = None, ""
            if kind == "operator":
                # リダイレクトの fd 番号は除く
                tokens.append(piece.lstrip("0123456789"))
        elif kind != "continuation":
            value = value or ""
            if kind == "single":
                value += piece[1:-1]
            elif kind == "double":
                body = piece[1:].removesuffix('"')
                value += re.sub(r"\\([$`\"\\])", r"\1", body)
                live += live_part(body)
            elif kind == "escape":
                value += piece[1]
            else:
                value += piece
                live += piece
    return tokens + ([(value, live)] if value is not None else [])


def strip_heredoc(match):
    """終端を引用した heredoc の本文はデータとして除き、未引用の本文は同じコマンドの語（NUL と16進）に置き換える"""
    if match[2]:
        return match[1] + match[4]
    return f"{match[1]} <<<\0{live_part(match[5]).encode('utf-8', 'surrogatepass').hex()}{match[4]}"


def scan(text, cwd, *, reject_google_models=True, apply_common_rules=True):
    """シェルコードを単純コマンドへ分けて検査（変数値・関数・実行結果は推論しない）"""
    argv, lives, redirect, outer, piped = [], [], None, [], False
    for token in tokenize(HEREDOC.sub(strip_heredoc, text)) + ["\n"]:
        if isinstance(token, tuple):
            value, live = token
            # 未引用の heredoc の本文は、シェルが展開する部分として検査
            if value.startswith("\0"):
                live = bytes.fromhex(value[1:]).decode("utf-8", "surrogatepass")
            lives.append(live)
            if apply_common_rules and redirect in {"<", "<>"} and credential_path(value, cwd):
                raise Denied(CREDENTIAL_REASON)
            if apply_common_rules and redirect and ">" in redirect and re.match(r"/dev/(?:r?disk|sd|nvme)", value):
                raise Denied(DESTRUCTIVE_REASON)
            if redirect is None:
                argv.append(value)
            redirect = None
        elif "<" in token or ">" in token:
            redirect = token
        else:
            while argv and (argv[0] in KEYWORDS or ASSIGNMENT.match(argv[0])):
                del argv[0]
            names = []
            for live in lives:
                # コマンド置換の本文は別のシェルコードとして検査し、変数の展開は置換の外だけを見る
                for body in substitutions(live):
                    scan(body, cwd, reject_google_models=reject_google_models, apply_common_rules=apply_common_rules)
                    live = live.replace(body, "")
                if apply_common_rules:
                    names += EXPANSION.findall(live)
            # test は値を出力しない
            if argv[:1] not in (["test"], ["["], ["[["]) and any(map(secret_name, names)):
                raise Denied(
                    '秘密値を持つ環境変数の明示展開は許可していません。設定の有無は test -n "$変数名" で確かめ、'
                    "認証が必要な通信は gh など認証済みの CLI を使ってください。"
                )
            if argv:
                inspect(argv, cwd, reject_google_models, apply_common_rules)
            # 後続の相対パスを移動先で解決する（パイプ・バックグラウンドの cd と、存在しない移動先は親に及ばない）
            if argv[:1] == ["cd"] and token not in {"|", "&"} and not piped:
                target = os.path.join(cwd, expand(argv[-1] if len(argv) > 1 else "~"))
                cwd = target if os.path.isdir(target) else cwd
            # サブシェルを抜けたら作業場所を戻す
            if token == "(":
                outer.append(cwd)
            elif token == ")" and outer:
                cwd = outer.pop()
            argv, lives, redirect, piped = [], [], None, token == "|"


def check_read(tool_input, cwd):
    """読み取り・検索に指定されたパスと検索の glob を検査（指定したフォルダの中に混じるファイルは見ない）"""
    paths = tool_input.get("paths")
    for path in [tool_input.get("path"), *(paths if isinstance(paths, list) else [paths])]:
        if credential_path(path, cwd):
            raise Denied(CREDENTIAL_REASON)
    # ! で始まる glob は除外指定。作業フォルダの名前で通常の glob を止めないよう、glob だけで判定する
    glob = tool_input.get("glob") or ""
    if not glob.startswith("!") and credential_path(glob, "/"):
        raise Denied(CREDENTIAL_REASON)


def main():
    """Bash・Monitor と、GitHub Copilot CLI の読み取り（view）・検索（grep）の入力の検査と deny 出力"""
    try:
        event = json.load(sys.stdin)
        if event["tool_name"] in {"Read", "Grep"}:
            check_read(event["tool_input"], event.get("cwd") or os.getcwd())
        if event["tool_name"] not in {"Bash", "Monitor"}:
            return 0
        tool_input = event["tool_input"]
        # Monitor の WebSocket 監視はコマンドを実行しない
        if event["tool_name"] != "Monitor" or "command" in tool_input or "ws" not in tool_input:
            scan(tool_input["command"], event.get("cwd") or os.getcwd())
    except Denied as error:
        json.dump({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": str(error),
        }}, sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
    except Exception:
        print("pre-bash-guard: 入力を安全に解析できませんでした。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
