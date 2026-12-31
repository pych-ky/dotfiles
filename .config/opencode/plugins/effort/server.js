// OpenCode Go のモデルごとの推論設定
import { highestEffort } from "./effort.js"

export default {
  id: "effort",
  // サーバー側でモデルの既定値を設定
  async setup(ctx) {
    // モデル一覧の更新時に利用可能な推論レベルを選び直す
    await ctx.model.transform((editor) => {
      for (const model of editor.list("opencode-go")) {
        const level = highestEffort(model.variants.map((variant) => variant.id))
        if (!level) continue
        const variant = model.variants.find((variant) => variant.id === level)
        // モデルによって推論の強さを渡す項目が異なる
        editor.update(model.providerID, model.id, (draft) => {
          draft.settings = { ...draft.settings, ...variant.settings }
        })
      }
    })
  },
}
