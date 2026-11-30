---
trigger: always_on
description: orca コマンドをサンドボックスの外で実行する
---

# orca コマンドの実行

- `orca` コマンドは最初からサンドボックスの外（`BypassSandbox`）で実行する
  - サンドボックスの中では Orca の実行情報を読めず、`runtime_access_denied`（EPERM）で失敗する
