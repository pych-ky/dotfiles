# Codex CLI プロファイル設定

# ブラウザ拡張と CLI のモデル設定を分離し、手打ちでは Orca の既定アカウントを外す
codex() {
  local arg pending_value="" subcommand="" profile="" has_profile=0 expect_profile=0
  local -a embedded_args=(--no-daemon)
  local -a cmd=(command codex)
  for arg in "$@"; do
    if [ "$expect_profile" = 1 ]; then
      profile="$arg"
      expect_profile=0
      continue
    fi
    case "$arg" in
    --) break ;;
    --no-daemon | --remote | --remote=*) embedded_args=() ;;
    --profile | -p)
      has_profile=1
      expect_profile=1
      ;;
    --profile=* | -p=*)
      has_profile=1
      profile="${arg#*=}"
      ;;
    -p?*)
      has_profile=1
      profile="${arg#-p}"
      ;;
    esac
  done

  # Orca が自動設定した CODEX_HOME は、Orca 起動（--profile orca）以外では外す
  if [[ "$profile" != orca && -n "${ORCA_CODEX_HOME:-}" && "${CODEX_HOME:-}" == "$ORCA_CODEX_HOME" ]]; then
    cmd=(command env -u CODEX_HOME -u ORCA_CODEX_HOME codex)
  fi

  if [ "$has_profile" = 1 ]; then
    "${cmd[@]}" "${embedded_args[@]}" "$@"
    return $?
  fi

  for arg in "$@"; do
    case "$pending_value" in
    images)
      # 空白区切りの画像値は次のオプションまで続く
      [[ "$arg" == -* ]] || continue
      pending_value=""
      ;;
    single)
      pending_value=""
      continue
      ;;
    esac
    case "$arg" in
    --) break ;;
    -i | --image) pending_value=images ;;
    -c | --config | --enable | --disable | --remote | --remote-auth-token-env | --env | -m | --model | --local-provider | -s | --sandbox | -C | --cd | --add-dir | -a | --ask-for-approval)
      pending_value=single
      ;;
    -*) ;;
    *)
      subcommand="$arg"
      break
      ;;
    esac
  done

  case "$subcommand" in
  agents | login | logout | plugin | app-server | remote-control | app | completion | update | doctor | features | help | debug | exec-server | migrate-rollouts | migrate-nfs-db | queue | archive | delete | unarchive)
    "${cmd[@]}" "$@"
    ;;
  *) "${cmd[@]}" "${embedded_args[@]}" --profile cli "$@" ;;
  esac
}
