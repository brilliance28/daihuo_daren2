# 美妆带货智能体 v2.1 · 前后端接口契约（API Contract）

> **维护规则**：
> 1. 仅由纯后端任务或人工在后端验收后更新，前端任务只读不改。
> 2. 前端/UI 开发严格按本文档字段与错误码对接，不直接翻阅后端 `.py` 源码。

## 0. 全局约定
- **鉴权方式**：Cookie / Session（待 2A 完工后补齐具体字段与过期行为）
- **通用错误格式**：`{"detail": {"code": "ERROR_CODE", "message": "可读提示"}}`
- **关键拦截错误码**：
  - `401`：未登录或会话已失效（含密码被重置、账号被停用）
  - `403` + `MUST_CHANGE_PASSWORD`：首次登录或重置密码后强制改密拦截
  - `403`：角色无权限（如 `staff` 访问管理员接口或他人任务）

---

## 1. 任务 2A：认证、多账号 RBAC、密码重置与全局锁模型
> （待 `V2.1-2A` 完工后粘贴以下 4 组接口明细）

### 1.1 登录、退出与当前用户态（`/api/auth/...`）
- （待补齐 URL / 方法 / 入参 / 响应字段）

### 1.2 员工账号管理与一键重置密码（仅 `admin`）
- （待补齐列表、新建、启停、重置密码、个人改密接口）

### 1.3 全局锁定模型与系统配置（`/api/admin/settings`）
- （待补齐锁定开关、锁定模型配置 ID 的读写字段）

### 1.4 员工轮询与结果获取（`/api/runs/{id}/result` 与 `/board`）
- （待补齐状态枚举、结果字段、与管理员 `/api/runs/{id}` 的权限区分）

---

## 2. 任务 3A：多模型主备顺延（Failover）与类目配置
### 2.1 管理员配置与冲突
- `GET /api/admin/settings`：保留既有设置结构；新增 `failover_enabled: boolean`（默认 `false`）、`failover_model_config_ids: integer[]`（默认 `[]`，顺序即优先级）、`industry_profile: string`（默认 `beauty`）。既有 `model_lock_enabled: boolean`、`locked_model_config_id: integer|null` 不变。
- `PATCH /api/admin/settings`：上述字段可独立提交，省略不改；三个新增字段传 `null` 不改，`[]` 清空备用列表，成功返回 `{"ok":true}`。备用列表最多 4 项，重复、非正数、不存在、蝉妈妈 Key 行、Mock、空模型名或不可用密钥/缺失网关的 ID 返回 `400 INVALID_FAILOVER_MODELS`；字段类型不符或数组过长为 `422`。未注册行业返回 `400 INVALID_INDUSTRY_PROFILE`，锁定校验仍为 `400 INVALID_LOCKED_MODEL`。
- `DELETE /api/admin/llm-configs/{cfg_id}` 或 `PATCH /api/admin/llm-configs/{cfg_id}` 清空模型名：锁定中返回既有 `409 LOCKED_MODEL_IN_USE`，否则若被备用列表引用返回 `409 FAILOVER_MODEL_IN_USE`（即使关闭顺延也保护引用；先移除再操作）。设置及详细日志仅管理员可见。

### 2.2 执行规则与错误
- `POST /api/parse-request` 接受 `{"text":"…"}`；成功仍为 `{params, source, note}`。开启模型锁时只用锁定模型、保留原有本地规则降级行为。未锁定且有生效备用时，每次模型调用按主模型及备用列表顺序执行，同一配置 ID 只尝试一次；每个模型不做内部重试。**超时口径**：普通生成步骤默认遵循各模型配置自身的 `timeout_s`（长文本生成不再被固定秒数硬截断）；`parse-request` 属短响应场景，整条链（主模型与全部备用）统一按 **30 秒单次上限**执行，便于快速顺延或失败。建连或网络通信失败、超时、`429`、`5xx` 才顺延；其他错误立即停止。链路失败或链路中的模型结果无法解析时返回 `503 MODEL_FAILOVER_FAILED`，不会伪装为提取成功。
- `POST /api/runs` 的入参和异步回执 `{run_id,status,resumed}` 不变；普通生成各模型步骤使用同一配置快照，并按各自 `timeout_s` 执行（不受 `parse-request` 的 30 秒上限约束），失败时运行状态为 `failed`，不生成伪造结果。非模型步骤不顺延。锁定或没有可用备用时走既有单模型模式；运行开始后修改配置不改变本轮快照。
- `GET /api/runs/{run_id}/result` 员工精简响应仍为 `{run_id,status,duration_ms,board_available,result,error}`；失败仍使用 `RUN_FAILED`，不会返回模型配置、底层错误明细或步骤日志。

### 2.3 管理员模型观测
- `GET /api/runs/{run_id}` 的每条 `steps[]` 新增 `model_calls: object[]`。历史记录及不调用模型的步骤返回 `[]`；并行模板步可有多条记录，按调用完成顺序记录。`GET /api/admin/audit-log` 中 `action=parse_request_model` 的 `detail` 是同结构单条对象的 JSON 字符串。
- 每条记录：`actual_model: string|null`、`actual_model_config_id: integer|null`、`actual_provider: string|null`（未成功时为 `null`）；`failover_used: boolean`、`failover_count: integer`（实际切换次数）、`failover_reasons: {model_config_id: integer|null, reason: string}[]`（按失败尝试排序，含最后一次失败）。原因包括 `CONNECTION_ERROR`、`TIMEOUT`、`HTTP_429`、`HTTP_5xx`（如 `HTTP_501`）、`MODEL_REQUEST_FAILED`、`INVALID_MODEL_RESPONSE`；不记录密钥或供应商响应正文。SQLite 启动时幂等补齐步骤观测字段，不回填历史模型。

### 2.4 行业 Profile
- 在后端启动时注册 `IndustryProfile`，通过 `industry_profile` 选择。配置包含类目 ID、检索词、细分词及同义词、默认价格、视频包含/排除规则、行业红线词库入口。默认 `beauty` 沿用原映射和可编辑数据库词库；其他行业的词库作为补充，仍需通过原有合规终检。新增行业配置无需修改解析、类目检索、视频过滤和词库调度流程。

---

## 3. 包 2：候选商品字段状态、来源与人工核对清单
### `GET /api/chanmama/candidates` 与生成结果中的商品对象
既有平铺字段保持不变，候选商品增量提供：
- `field_meta: object`：字段名映射到 `{"value": any|null, "status": enum, "source": string}`，包含 `actual_price` 与 `filing_no`；实际到手价只由 `actual_price` 决定，日常价/优惠券不替代它。体验分完整性要求综合分及商品、商家、物流三项拆分分齐备。
- `status` 固定枚举：`returned`（接口返回）、`not_returned`（接口未返回）、`verified_external`（详情页/其他来源人工核实）、`unverified`（仍未核实）。`not_returned` 与 `unverified` 时 `value` 必须为 `null`；真实数值 `0` 是有效返回值。
- `source` 示例：`chanxuan_api`、`chanmama_api`、`detail_page`、`manual_verify`、`none`。详情页或人工核实值不得标记为货盘接口来源。
- `detail_url: string`：仅包含真实来源提供的 HTTP(S) 商品详情直链；没有时为空字符串，不得据商品 ID 拼接。
- `manual_checklist: object[]`：每个候选均包含五个固定 `item`：实际到手价及优惠条件、当前库存、活动佣金有效期及适用性、商品备案/资质信息、商品/商家/物流体验分及拆分项；每项结构为 `{"item": string, "value": any|null, "status": enum, "source": string, "detail_url": string}`。

- 双佣金增量字段：`public_commission_rate`（常规公开佣金比例）、`public_commission_amount`（公开佣金单件金额，单位元，严禁当比例）、`jx_status`、`is_chanxuan_high_commission`、`activity_commission_rate`、`activity_commission_source`、`commission_gap_percentage_points`、`commission_gap_risk_level`、`commission_gap_risk_notice`。活动到期仍由 `high_commission_expiry` / `high_commission_days_remaining` 表达，并沿用 `field_meta` 状态/来源。双佣金落差仅在两种比例均有效时计算；差额 ≥20 个百分点为 high、≥10 且 <20 为 medium、<10 为 low。high 级且有效期未知时提示活动到期回落风险。`jx_status=2`（含字符串 `"2"`）表示蝉选高佣；搜索字段 `jx_cos_ratio`，详情/关联字段 `activity_cos_ratio_trans`，详情/关联值优先，来源写入 `activity_commission_source`。比例字段无 `%` 时：0 保持 0%，(0,1) 按小数换算为百分数，1–100 按百分数读取，其他值缺失。
- 活动到手价/券后价为合规限制数据，接口不对外提供；接口简介不描述价格返回。统一标为 `not_returned` 并通过真实商品直链人工核对。`40400` 对应 `product_library_custom_search_product` 关联调用；`product_basic_info` 查无匹配返回“成功但没有匹配商品”。

缺失字段不得推定、换算或填默认占位值；旧版平铺属性及响应字段向后兼容。看板仅在真实直链有效时生成链接，否则显示不可跳转提示。该契约不改变常规佣金准入口径；活动高佣仅作风险提示与辅助信息，不可替代常规率过门槛或抬高排序。

---

## 3.1 包 4：生效筛选条件及来源追溯
`GET /api/parse-request`（现有解析响应 `{params, source, note}` 保持兼容）新增可选解析槽位：`filter_min_commission`（常规公开佣金率最低百分比）、`filter_min_sales`（近 7 日销售额门槛，元）、`selection_scenario`（场景文本）。既有 `filter_price_range`、`category`、`filter_efficacy` 槽位沿用。

生成结果 `selection.effective_conditions` 为槽位到 `{value, source}` 的映射，覆盖 `price_range`、`category`、`efficacy`、`min_commission`、`min_sales`、`scenario`。`source` 枚举为 `user_override`、`meeting_baseline`、`system_default`、`unspecified`，优先级依次递减。`MEETING_BASELINE` 未核实槽位保持 `null`；系统既有门槛来源标记为 `system_default`，不得描述为会议决议。未指定条件的 `value` 为 `null`。

价格带只有在 `actual_price` 已返回或人工核实后方可用于自动比较；`not_returned`/`unverified` 不据此淘汰候选。佣金准入使用常规公开佣金比例，历史夹具缺双佣金字段时兼容原旧佣金字段；销量条件以近 7 日销售额字段核实。未返回的价格、库存、活动有效期及体验分拆分项不得自动淘汰。

---

## 3.2 包 6：两阶段人工定品
- `POST /api/runs` 新增可选 `selection_mode`：`single_stage`（默认、旧链路不变）或 `two_stage`（仅 `query_scope=selection`，其他组合或无效模式为 `422`）；异步回执仍为 `{run_id,status:"running",resumed:false}`。
- 两阶段：`running`（程序初筛，无模型调用）→ `awaiting_confirmation` → `running`（锁定商品后生成）→ `success` / `validation_failed` / `failed`。无达标品走 `no_qualified_product`，不暂停。待确认可跨服务重启；生成进程意外退出不自动重派。
- `GET /api/runs/{run_id}/result` 顶层字段不变。待确认时 `board_available=false`，`result.selection` 含 `plan`、`plan_notice`、`effective_conditions`、`candidates`；每个候选携带包 2/5 商品字段和本轮唯一字符串 `candidate_id`。成功后 `result.selection` 返回确认标识、主推、备选与条件。管理员列表和详情透出新状态，内部检查点不公开。
- `POST /api/runs/{run_id}/confirm-selection`：请求 `{candidate_id: string, verified_fields?: object}`，核实项可省略或传 `{}`。仅任务所有者可确认（管理员也不能代确认），原子锁定同一 `run_id`；`202` 回执 `{run_id,status:"running",resumed:true}`。阶段二不重拉货盘或自动选品；仅用本地商品/视频证据，缺失降级。模型配置在阶段二启动时统一读取一次。
- `verified_fields` 白名单：`actual_price`（非负数字，最多两位小数）、`total_stock`（非负整数）、`high_commission_expiry`（`YYYY-MM-DD`）、`filing_no` / `coupon_activity`（非空有界文本）、`shop_score` / `product_score` / `merchant_score` / `logistics_score`（0–5 数字）。仅已提供的字段更新为 `verified_external` / `manual_verify`，缺失不推断。分角价精确保留在核对资料和看板，不代入旧整数脚本报价。
- 失败：`404 RUN_NOT_FOUND`、`403 RUN_NOT_OWNED`（未登录/改密沿用现有鉴权）、`422 INVALID_VERIFIED_FIELDS` 或结构校验失败、`409 RUN_NOT_AWAITING_CONFIRMATION` / `INVALID_SELECTION_CANDIDATE` / `SELECTION_OUTSIDE_PRICE_RANGE` / `SELECTION_ADMISSION_BLOCKED`、`503 RUN_DISPATCH_FAILED`。未通过候选、价格带或准入复核时不改状态或检查点，可在同一池重新确认。
- `POST /api/runs/{run_id}/retry` 对两阶段返回 `409 TWO_STAGE_RETRY_DISABLED`。`GET /api/runs/{run_id}/board` 仅在两阶段状态 `success` 且存在看板时返回 HTML，否则返回 `404 BOARD_NOT_AVAILABLE`；员工轮询不交付未通过终检的全案，旧模式保持原行为。

---

## 4. 任务 4A：剪映工程包一键导出
> （待 `V2.1-4A` 完工后由后端任务自动补齐）

### V2.1-4A 已交付：下载剪映工程包

- `GET /api/runs/{run_id}/jianying-pack`（路由相对路径 `/runs/{run_id}/jianying-pack`）。路径 `run_id` 为整数；可选查询参数 `plan=A|B|C|all`，区分大小写，省略为 `A`。无请求体。沿用 Bearer 登录和改密要求，仅记录所有者或管理员可下载。
- `200 application/zip`：响应体为 ZIP 二进制，`Content-Disposition: attachment` 提供 ASCII 回退名和 RFC 5987 中文 `filename*`，`X-Content-Type-Options: nosniff`。单方案为对应 `A/`、`B/` 或 `C/`，`all` 同时含三个目录；不依赖看板 HTML。
- 每目录含 `draft_content.json`（1080×1920、30fps、58,000,000 微秒，主视频占位、口播、花字、音效标记四轨）、`draft_meta_info.json`（草稿 ID、名称、创建/修改时间、时长、画幅、帧率）、`subtitles.srt`（UTF-8 终稿口播）、`timeline_manifest.json`（`plan`、`primary`、`segments`、`shots`、`frames`、`material_rows`、`material_note`、`jianying`、`export`、`fallbacks`、`missing_lines` 等）、`README.md`（替换和核对指引）。不包含实际媒体，不承诺所有客户端版本直接打开。
- 分段边界为 0/3/15/35/50/58 秒，`start`、`duration` 单位为微秒。剪辑清单缺项生成占位骨架；缺少可识别的终稿台词时保留时间槽，SRT 跳过该段（全部缺失时为空），不借用变体。无有效正价显示「待核对（接口未返回）」。
- 错误：`401` 未登录或会话无效；`403 MUST_CHANGE_PASSWORD` 需先改密；`404 RUN_NOT_FOUND` 记录不存在或不可见；`404 JIANYING_PACK_NOT_AVAILABLE` 两阶段运行状态不是 `success`；`422` 路径或查询参数校验失败。

### 阶段 4：全案局部改稿

`POST /api/runs/{run_id}/partial-edit`，路径 `run_id` 为整数。沿用 Bearer 登录和改密要求。管理员可修改任意成功全案，员工仅可修改本人记录。同步返回，不创建新任务，不重跑选品、查询蝉妈妈或下载媒体。模型遵循全局锁和主备顺延，可能消耗模型 Token。

请求 `application/json`：`{"target":"template_a","instruction":"开头改成早晨出门场景","section":"开头钩子"}`。

- `target` 必填，`template_a` / `template_b` / `template_c` / `script` 分别对应 `outputs.edit_list_A` / `edit_list_B` / `edit_list_C` / `script_final`，每次只能提交一个目标。
- `instruction` 必填字符串，去除首尾空白后 2–500 字。`section` 可选字符串，默认 `null`，向模型指定修改段落，返回的仍是完整目标正文。
- 仅使用原锁定商品快照，未核实价格不可推算。净化后复查残留极限词、医疗及其他硬红线，复检价格、品名、五段时间轴和可解析性，再生成完整交付和看板。失败不写回原全案。

`200 application/json`：`run_id: int`、`target: string`、`section: string|null`、`updated_text: string`（净化后的完整目标）、`issues: string[]`（通过时为空）、`repairs: string[]`（本次修价）、`wording_fixes: object[]`（本次措辞修改，含 `where/from/to`）、`board_available: true`、`edit_history_count: int`、`edit_record: object`。

- `edit_record` 同步追加至 `result.extras.partial_edits[]`：`edited_at`（UTC ISO 8601）、`user_id`（实际操作者）、`target`、`section`、`instruction`、`model_used`（实际生效模型名）、`tokens`、`before_len`、`after_len`、`repairs`、`wording_fixes`。不返回密钥、网关或模型尝试日志。
- 同一 `run_id` 上原子更新 `runs.result_json` 与 `runs.total_tokens`，状态保持 `success`。后续 `GET /api/runs/{run_id}/board` 读取新看板；`GET /api/runs/{run_id}/jianying-pack?plan=A` 读取新交付。只改方案 A 时更新 A 画面、花字或音效，SRT 不变；修改终稿台词会同步影响各方案共用的 SRT 和口播轨，不改三套剪辑原文。

错误：
- `401` 登录失效，`403 MUST_CHANGE_PASSWORD` 须改密；沿用 `_owned_run` 的 `403` 他人记录、`404` 记录不存在（字符串 `detail`）。路径或请求体错误沿用框架 `422` 校验列表。
- 以下业务错误均为 `{"detail":{"code":"…","message":"…"}}`，两类终检异常额外返回对应列表：
  - `400 PARTIAL_EDIT_TARGET_NOT_FOUND` 缺少指定正文；`409 PARTIAL_EDIT_NOT_READY` 非成功状态、缺少有效全案或主推快照。
  - `422 PARTIAL_EDIT_REDLINE_BLOCKED`，`detail.hits: string[]` 为去重命中词；`422 PARTIAL_EDIT_VALIDATION_FAILED`，`detail.issues: string[]` 为复检问题。
  - `409 PARTIAL_EDIT_CONFLICT` 写入前版本已变化，请刷新后再提交；`503 MODEL_FAILOVER_FAILED` 模型不可用；`500 PARTIAL_EDIT_RENDER_FAILED` 看板生成失败。