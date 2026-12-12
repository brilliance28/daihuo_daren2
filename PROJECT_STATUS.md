# 项目总账（PROJECT_STATUS）

> 永久锚点｜建立于 2026-12-12（任务 0C）。本文件为项目状态总入口；所有数值以 `docs/0B_data_contract.md` 实测为准，选品规则以 `docs/selection_logic_v2.md` 为唯一真相源。

## 永久锚点

| 锚点              | 内容                                                                                                              |
| --------------- | --------------------------------------------------------------------------------------------------------------- |
| GitHub 最新代码基线   | `brilliance28/daihuo_daren` @ `6ec5b01`（双栏登录页 / V3 视觉 / 7 尺寸 `app_icon.ico`；离线冒烟 36/38 PASS，`step5` 44/44 PASS） |
| 蝉妈妈 API 最新实测余额  | `946.03` 分（2026-12-12 任务 0B 补查实测；3 次免费 `product_category_search`，0 消耗）                                          |
| Google 云盘源码协同目录 | `美妆达人智能体`                                                                                                       |
| 选品唯一真相源         | `docs/selection_logic_v2.md`（全仓库仅此一份；旧版/含 45–55 天备货期表述已废弃）                                                      |
| 双端数据契约          | `docs/0B_data_contract.md`                                                                                      |

## 本机 WorkBuddy Skills 清单与分工红线（3 个）

1. **蝉妈妈数据 skill（`cmm-api`）**：离线文档优先；收费接口 `max_retries=0`，**严禁自动重试**；`product_category_search` 为免费接口（0 积分）。
2. **蝉选 skill（`cx-douyin-selection-master` / 连接器 `chanxuan-douyin-selection`）**：OAuth MCP，**不消耗蝉妈妈积分**；仅用于运营侧单品快查/加橱窗，不进多用户后端主链路。
3. **`gemini-neon-expert`**：复杂前端 UI 改造**必须经本机 `agy` CLI 执行**，外层模型严禁代写前端代码；纯后端/文档/常规命令**严禁调用 Neon**。

## 当前进度总账

- **已完成**：`1 / 2A / 0A / 5A-1 / 0B / 0C`
- **下一项顺位 `#3`**：`3B-1`（标准 29 类目树 + 达人模糊解析 + 大类包含门禁 + 本地商品池缓存重构）
- **完整后续顺位**：`3B-1 → 3A → 5A-2 → 3B-2 → 4A → 1B → 5B → 6 → 7`

## 变更与推库约束

- 任务 0C 为**纯文档整理**：仅改动 Markdown 文档；未改 `app/`、`tools/`、前端页面或 `data/workbench.db`；未调用任何蝉妈妈/蝉选在线接口；**未执行 `git push`**（推库由用户在本地 PowerShell 核对后手动执行）。
