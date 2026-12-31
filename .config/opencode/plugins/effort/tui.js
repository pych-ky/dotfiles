// OpenCode のターミナル画面での推論レベルの選択
import { createEffect, createRoot } from "solid-js"
import { highestEffort } from "./effort.js"

export default {
  id: "effort",
  // 画面の終了時に監視を解除できるようにする
  setup({ ui }) {
    return createRoot((dispose) => {
      // モデルを切り替えたときも手動の選択を優先する
      createEffect(() => {
        const model = ui.model.current()
        if (model?.providerID !== "opencode-go" || model.variant) return
        const level = highestEffort(ui.model.variant.list())
        if (level) ui.model.variant.set(level)
      })
      return dispose
    })
  },
}
