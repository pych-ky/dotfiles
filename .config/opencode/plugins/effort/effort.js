// OpenCode のサーバーと画面で共有する推論レベルの優先順
const levels = ["max", "xhigh", "high", "medium", "low", "minimal", "thinking"]

// モデルが対応する最も高い推論レベルを選ぶ
export function highestEffort(variants) {
  return levels.find((level) => variants.includes(level))
}
