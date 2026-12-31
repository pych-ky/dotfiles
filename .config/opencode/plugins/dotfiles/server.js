// OpenCode のシェル・ファイル操作・外部ツールの実行前検査
import { execFileSync } from "node:child_process"
import { lstatSync, readFileSync, realpathSync } from "node:fs"
import { homedir } from "node:os"
import { basename, dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const dir = dirname(realpathSync(fileURLToPath(import.meta.url)))
const repo = resolve(dir, "../../../..")
const hooks = join(repo, ".claude/hooks")
const data = realpathSync(join(process.env.XDG_DATA_HOME || join(homedir(), ".local/share"), "opencode"))
const protectedPaths = readFileSync(join(repo, ".gemini/antigravity-cli/denied-paths"), "utf8")
  .trim().split("\n").map((path) => join(homedir(), path))
protectedPaths.push(data, join(homedir(), ".local/share/opencode-delegate"))

// 未作成の部分だけを実在する親に足す。リンク切れは作成先を確定できない
function destination(path) {
  try {
    return realpathSync.native(path)
  } catch (error) {
    if (error.code !== "ENOENT" || dirname(path) === path ||
        lstatSync(path, { throwIfNoEntry: false })) throw error
    return join(destination(dirname(path)), basename(path))
  }
}

// 共通フックが拒否した理由を OpenCode に伝える
function check(hook, tool_name, tool_input, cwd) {
  const output = execFileSync("/opt/homebrew/bin/python3.14", ["-I", join(hooks, hook + ".py")], {
    input: JSON.stringify({ tool_name, tool_input, cwd }),
    encoding: "utf8",
    timeout: 15000,
  })
  if (output) throw new Error(JSON.parse(output).hookSpecificOutput.permissionDecisionReason)
}

export default {
  id: "dotfiles",
  // 作業フォルダごとに検査を登録
  async setup(ctx) {
    const cwd = realpathSync(ctx.location.directory)
    // 実行前にコマンドを検査し、書き込み先を制限したシェルに渡す
    await ctx.shell.hook("create.before", (event) => {
      if (process.env.OPENCODE_DELEGATE === "web") throw new Error("Web search only")
      const input = { command: event.command }
      check("pre-bash-guard", "Bash", input, event.cwd)
      check("pre-gh-pr-check", "Bash", input, event.cwd)
      event.shell = join(dir, "bash")
      event.env.OPENCODE_WORKSPACE = cwd
    })

    // edit は write と複数ファイルの patch も含む
    await ctx.permission.hook("evaluate", (event) => {
      if (event.action !== "read" && event.action !== "edit") return
      try {
        const paths = []
        for (const resource of event.resources) {
          const target = destination(resolve(cwd, resource))
          paths.push(resource, target)
          if (target !== cwd && !target.startsWith(cwd + "/")) {
            throw new Error("Outside the workspace")
          }
          if (protectedPaths.some((root) => target === root || target.startsWith(root + "/")) ||
              /\/(opencode\/service\.json|\.npmrc|\.yarnrc\.yml|\.bunfig\.toml)$/i.test(target)) {
            throw new Error("Protected application data or credentials")
          }
          if (event.action === "edit" && /\/(?:\.config\/(?:opencode|agents)|\.claude\/hooks|\.local\/bin\/(?:opencode|delegate-opencode)|etc\/(?:codex|claude-code)|\.gemini\/antigravity-cli|opencode-exclude\.txt)(?:\/|$)/i.test(target)) {
            throw new Error("Protected OpenCode configuration or hooks")
          }
        }
        check("pre-bash-guard", "Read", { paths }, cwd)
      } catch (error) {
        event.effect = "deny"
        event.message = error.message
      }
    })

    // MCP ツールの実行前に投稿先と本文を検査
    await ctx.tool.hook("execute.before", ({ tool, input }) => {
      if (tool.includes("_")) check("pre-mcp-post-check", "mcp_" + tool, input, cwd)
    })
  },
}
