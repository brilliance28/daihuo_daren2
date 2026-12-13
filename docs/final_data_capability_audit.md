# 企业版 CMM_API_KEY 选品数据能力终局摸底报告

- 摸底时间：2026-12-13（GMT+8）
- 范围：当前工作台后台加密存储的企业版 `CMM_API_KEY`；只读权限和缓存核查；单一美妆商品最多 5 次已授权实测。
- 安全边界：未修改 `app/`、`tools/`、`app/seeds/`、`data/workbench.db`；未执行 git push；未保存原始响应样本；报告为本次唯一写入文件。
- Key 来源：项目 `resolve_key()` 返回“后台加密存储”。不记录、不展示密钥。

## 结论摘要

1. 当前企业版 Key 的权限接口返回 `group_id=4`，余额字段 `942` / `942.71`；API 文档版本 `2026-12-10`。
2. 五次收费数据查询全部成功，余额从 `942.71` 降至 `932.71`，实际扣除 **10.00 分**：成交画像 2 分、观众画像 1 分、商品榜 5 分、基础信息 1 分、关联视频列表 1 分。session `call_count` 从 1 增至 5；未收到提醒；请求脚本不含重试逻辑，所有请求各发一次。
3. `product_order_profile` 有成交画像对象；`product_audience_profile` 对此商品返回 `观众画像: null`；商品日榜返回 50 条；基础信息按 `商品 / 其他信息 / 蝉选信息` 分组；关联带货视频接口返回 10 条及汇总/分页对象。
4. 本地原始搜索快照只记录了 1 个商品的 4 个有效字段；本地 `chanmama_cache` 有 3 条缓存，其中 2 条商品候选池、1 条视频方法缓存，没有 `basic_*` 基础信息缓存。无法据这些缓存宣称本地已有完整基础信息原始报文。
5. **重要代码核查发现**：权限响应 `rights` 的值是权限配置对象（大量为 `{}`，少数带 `period` 等限制），不是布尔值。当前 `permissions.py:42` 将它们执行 `bool(v)`，空对象会被判为 false；因此项目权限快照可能漏记“已授权但配置对象为空”的 API。建议后续任务先修正这一点再依赖快照选择接口。
6. 实测响应为遵守范围只在终端摘要输出，没有保存完整嵌套原报文。故下文对实测响应只记录实际观察到的顶层键、值类型/数量；未观察到的嵌套键名不猜测，也未为补键名而重调收费接口。这是本报告明确的数据完整性限制。

## 1. 企业版真实权限全表（0 积分）

权限查询：`GET /v1/cmm/api/permission/list?intent=核查企业版商品、达人、视频与榜单API权限及余额`，HTTP 成功、`code=0`、`msg=success`。

- `group_id`: `4`
- `version`: `2026-12-10`
- 查询时余额：`remaining_ai_score=942`，`remaining_ai_score_decimal=942.71`
- `rights` 返回的所有条目都出现在响应中；值为权限配置对象，而非 `true/false`。以下按返回条目本身视为当前列出的权限；空配置 `{}` 表示无额外限制字段，不等于关闭。

### rights 全部返回条目及配置

| 模块 | 返回 API | 权限配置摘要 |
|---|---|---|
| 达人 | `author_basic_info`、`author_category_search`、`author_fans_profile`、`author_library_by_brand_name_product_name_author_name_recommend_author`、`author_library_by_custom_search_author`、`author_search`、`author_live_video_sales_data_daily_detail`、`author_live_video_sales_data_period_total`、`author_related_live_list`、`author_related_video_list_video`、`author_related_video_list_video_2`、`author_commerce_product_list`、`author_commerce_category_list`、`author_commerce_shop_list`、`author_commerce_brand_list`、`author_fans_rank_period` | `author_commerce_*`、`author_related_*`、`author_live_video_sales_data_period_total` 周期 `730` 天；自定义达人库类目等级 3；涨粉榜周期 `366` 天；其余返回空配置对象 |
| 商品 | `product_audience_profile`、`product_basic_info`、`product_category_search`、`product_key_metrics_live_video_author_sales_data_daily_detail`、`product_key_metrics_live_video_author_sales_data_period_total`、`product_library_custom_search_product`、`product_order_profile`、`product_related_commerce_author_list`、`product_related_commerce_live_list`、`product_related_commerce_video_list`、`product_search`、`product_top_selling_product_rank_period` | 画像、关键数据、关联达人/直播/视频周期均为 `1100` 天；商品榜周期 `366` 天、类目等级 3；商品库类目等级 3；其余为空配置对象 |
| 品牌 | `brand_audience_profile`、`brand_basic_info`、`brand_library_custom_search_brand`、`brand_order_profile`、`brand_related_category_list`、`brand_related_commerce_author_list`、`brand_related_product_list`、`brand_related_shop_list`、`brand_search` | 大部分周期 `730` 天；品牌库/关联类目等级 3；关联达人/店铺类目等级配置 `big,first; 3`；关联商品 `不限; 3` |
| 小店 | `shop_audience_profile`、`shop_basic_info`、`shop_key_metrics_live_video_author_sales_data_daily_detail`、`shop_key_metrics_live_video_author_sales_data_period_total`、`shop_library_custom_search_shop`、`shop_order_profile`、`shop_related_category_list`、`shop_related_commerce_author_list`、`shop_related_commerce_live_list`、`shop_related_commerce_video_list`、`shop_related_product_list`、`shop_related_product_list_2`、`shop_search` | 多数周期 `730` 天；小店库、关联类目/直播配置含 `不限` 类目等级 |
| 直播 | `live_basic_info_product_list_audience_profile`、`live_commerce_hour_rank`、`live_library_custom_search_live`、`live_live`、`live_rank_period`、`live_room_barrage_detail`、`live_search`、`live_top_selling_commerce_live_rank_rank` | 自定义直播库周期 `90` 天、类目等级 3；直播榜周期 `366` 天、类目等级 3；其余为空配置对象 |
| 视频 | `extract_video_copywriting`、`video_commerce_video_library_custom_search_top_selling_video`、`video_content_ecommerce_hotspot_rank`、`video_content_topic_hotspot_rank`、`video_detail_info`、`video_golden_three_second_rank`、`video_library_custom_search`、`video_library_custom_search_video`、`video_rank_period`、`video_realtime_platform_hotspot_rank`、`video_realtime_seeding_hotspot_rank`、`video_search`、`video_storyboard`、`video_top_selling_commerce_video_rank_period`、`video_top_selling_commerce_video_rank_period_2`、`video_trend`、`video_understanding` | 带货视频库/视频库周期 `180` 天、类目等级 3；黄金 3 秒榜及带货视频榜周期 `366` 天、类目等级 3；视频详情周期不限；热门视频榜周期 `366` 天；其余为空配置对象 |
| 品类 | `category_analysis_by_custom_product_keyword`、`category_analysis_by_product_category_name`、`category_product_attribute_analysis_by_product_attribute_keyword`、`category_top_selling_attribute_analysis_by_product_category_name` | 品类分析周期 `70` 天、类目等级 2；属性分析条目为空配置对象 |

本次权限响应未返回 false/关闭条目，因此本报告没有将某个 API 写成“未开通”。以上是权限接口返回列表，不应与项目代码实际调用范围混为一谈。

### 已接入且已实际使用 / 已开通但项目代码未接入

这里“已接入”指代码中存在执行路径，不代表本次针对每个接口都进行了实测。

| 组别 | 项目现状 |
|---|---|
| 已接入且已使用 | `product_library_custom_search_product`：实时商品池 `_fetch_live()`；`product_category_search`：类目 ID 解析；`product_basic_info`：`fetch_basic_info()`；`product_related_commerce_video_list`：视频增强链路 `videos.py`；视频库/榜单/详情相关：`videos.py` 已有视频搜索、详情与素材链路。`product_top_selling_video_product_rank_period` 在项目有能力探测与条件分支，但本次返回权限表没有这条 API，不能视作当前 Key 已授权。 |
| 已开通但项目代码尚未接入（重点商品） | `product_order_profile`、`product_audience_profile`、`product_top_selling_product_rank_period`（商品热销榜；代码有排名配置名但实时 `_fetch_live()` 当前不直接调用它，走商品搜索/排序）、`product_hot_promotion_product_rank_period`、`product_top_selling_live_product_rank_period`、`product_key_metrics_live_video_author_sales_data_daily_detail`、`product_key_metrics_live_video_author_sales_data_period_total`、`product_related_commerce_author_list`、`product_related_commerce_live_list`、`product_search`。 |
| 已开通但项目代码尚未接入（达人） | `author_basic_info`、`author_category_search`、`author_fans_profile`、`author_library_by_brand_name_product_name_author_name_recommend_author`、`author_library_by_custom_search_author`、`author_search`、`author_live_video_sales_data_daily_detail`、`author_live_video_sales_data_period_total`、`author_related_live_list`、`author_related_video_list_video`、`author_related_video_list_video_2`、`author_commerce_product_list`、`author_commerce_category_list`、`author_commerce_shop_list`、`author_commerce_brand_list`、`author_fans_rank_period`。 |
| 已开通但项目代码尚未接入（视频） | `video_library_custom_search`、`video_library_custom_search_video`、`video_top_selling_commerce_video_rank_period`、`video_top_selling_commerce_video_rank_period_2`、`video_rank_period`、`video_trend`、`video_realtime_platform_hotspot_rank`、`video_realtime_seeding_hotspot_rank`、`video_content_ecommerce_hotspot_rank`、`video_content_topic_hotspot_rank`、`video_storyboard`、`extract_video_copywriting`、`video_search`、`video_golden_three_second_rank` 等独立模块未全部接入工作台选品链；具体现有调用仍以 `videos.py` 中的搜索/详情/关联视频为限。 |
| 已开通但项目代码尚未接入（品牌/小店/直播/品类） | 权限表中返回的 `brand_*`、`shop_*`、`live_*`、`category_*` 条目均未作为工作台选品主流程调用，不能因有 Key 权限就视为产品已集成。 |
| 未开通 | 本次权限响应无显式关闭条目，故没有可据实列出的未开通接口。 |

## 2. 本地原始报文与缓存字段核查（0 积分）

### 可用本地落盘报文

- `data/last_raw_search_products.json` 存在，时间 `2026-12-12T17:36:23.194826+08:00`，API 为 `product_library_custom_search_product`，原始条数 1。
- 其唯一原始对象实际包含键：`商品的标题`、`蝉选佣金比例`、`周期内销售额`、`抖音商品地址`，另有脱敏占位键 `api_key: "***"`。
- 这份报文中未出现价格、券后价、库存、到期时间、体验分、店铺、主图、类目等字段。该样本太小，只能证明这一次响应未返回，不能概括所有响应。

### 本地 `chanmama_cache`

以只读 SQLite URI 打开数据库，未执行写入。`chanmama_cache` 有 3 条记录：2 条商品候选池（各 12 条），1 条 `vmethod_*` 视频/方法缓存。商品对象保存的是已归一化字段（包括标题、品牌/店铺的空值或已有值、价格、公开佣金、销售区间、链接等），不是完整接口响应。没有 `basic_*` 缓存记录，也没有可供二次核验的 `product_basic_info` 完整原始响应。

### 代码映射与潜在漏读风险

- `client.py` 搜索结果映射已经读取商品标题、价格、品牌、类目路径/ID、店铺名、主图、销量/销售额、公开佣金、`jx_status`、`activity_cos_ratio_trans` / `jx_cos_ratio`、体验分、好评率、券、库存、`高佣活动到期时间` / 剩余天数等；但原始落盘样本没有这些键，因而不能证明这些字段实际会返回。
- `fetch_basic_info()` 已从分组对象 `商品`、`其他信息`、`蝉选信息` 中读取售价、类目、店铺评分、优惠券、蝉选佣金、`jx_status`、`activity_cos_ratio_trans`、商品链接等；完整实测中只保留了外层键名和子对象字段数，没有留存子键集合，不能据这次摘要核对每一个实际键名是否映射正确。
- 搜索快照原始报文没有商品基础售价/券后价、库存、活动到期时间、体验分；具体属于接口确实没返回，还是这个搜索样本的查询条件/该商品数据不含该项，不能扩大解释为“接口绝对不提供”。

## 3. 未接入核心接口单次封口实测

统一使用本地商品缓存中的美妆商品 ID（报告中脱敏为 `P8VayEg1…G1lwA`），日期窗口按离线文档与当前日取近 30 个完整日（2026-11-13 至 2026-12-12）。所有调用只发一次，未重试。session 仅用于计次核验。

| 序号 | 接口 | 参数概述 | 返回状态与实际观察到的结构 | 余额变化 | 单次耗分 |
|---:|---|---|---|---:|---:|
| 1 | `product_order_profile` | `product_id` | `code=0`；data 顶层键 `成交画像`，其值为 dict，含 5 个键（此处未保存键名） | 942.71 → 940.71 | 2 |
| 2 | `product_audience_profile` | `promotion_id` | `code=0`；data 顶层键 `观众画像`，值为 `null` | 940.71 → 939.71 | 1 |
| 3 | `product_top_selling_product_rank_period` | `day_type=day`、`day=2026-12-12`、`category_id=护肤品`、`page=1` | `code=0`；data 顶层键 `list`（50 条）和 `分页信息`（dict，4 键；未保存键名） | 939.71 → 934.71 | 5 |
| 4 | `product_basic_info` | `promotion_id` | `code=0`；data 顶层分组键 `商品`（17 键）、`其他信息`（6 键）、`蝉选信息`（1 键）；子键名未留存 | 934.71 → 933.71 | 1 |
| 5 | `product_related_commerce_video_list` | `promotion_id`、`start_date=2026-11-13`、`end_date=2026-12-12`、`page=1` | `code=0`；data 顶层键 `分页信息`（dict）、`带货视频列表`（10 条）、`数据汇总`（dict）；子键名未留存 | 933.71 → 932.71 | 1 |

- 实耗：**10.00 分**（整数余额从 942 到 932；精确余额从 942.71 到 932.71）。
- 服务器计次：本任务 session `call_count=5`，每个成功查询计一次。
- `product_order_profile` 的实测证明成交画像对象可返回；由于本次没有保存“成交画像”内的键名和值，不能在报告中断言该商品具体返回了性别、年龄或地域分布的哪些维度。
- `product_audience_profile` 对同一个商品返回 `null`，此次未返回任何画像维度；不能据一个商品断言该 API 总是不提供观众画像。
- 日榜接口的官方周期枚举见下一节；本轮只实测 `day` 一种。

## 《智选工作台选品数据终局能力矩阵表》

状态定义严格使用用户指定的三种标签。这里的“已接入可用”仅指项目有自动调用/展示路径；“企业版有接口可补接”表示权限表列出接口且项目代码未接入对应能力。若本次接口实测返回缺值，则明确限定为“本次商品/请求未返回”，不写成接口绝对不提供。

| # | 达人选品需求 | 终局结论 | 证据 / 边界 |
|---:|---|---|---|
| 1 | 商品基础信息（标题、品牌、店铺、三级类目 ID、主图、抖音商品链接） | **已接入可用** | 商品库与 `product_basic_info` 已接入；基础信息实测返回 `商品/其他信息/蝉选信息` 分组。标题/链接可从商品库路径取得。主图、品牌、店铺、三级类目实际是否完整，仍以单商品响应的具体字段为准；本次响应子键未留存，不能将空值说成接口绝对不提供。 |
| 2 | 真实售价 / 日常价 / 券后到手价 | **企业版有接口可补接（附接口名+单次耗分）** | `product_basic_info` 已接入但映射仍需按完整原始字段核验；本次实际耗 1 分。历史商品搜索有价格映射但 raw 样本未返回价格；完整基础信息响应摘要未留子键。本轮证据不足以判定券后价/日常价在 API 中是否提供。 |
| 3 | 常规公开佣金率 vs 蝉选高佣率 / 活动高佣率 / 单件佣金金额 | **已接入可用** | 商品列表映射 `佣金比例`、公开佣金与蝉选/活动佣金字段；已有单品佣金字段消费路径。实际搜索原始样本返回 `蝉选佣金比例=30.00`；蝉选此前工具样本也显示双佣率/金额字段，但不是本轮 CMM 接口证据。CMM 商品基础信息本轮耗 1 分，外层含 `蝉选信息`，其内真实子键未留存。 |
| 4 | 蝉选高佣标识（`jx_status`）与高佣活动到期时间 | **企业版有接口可补接（附接口名+单次耗分）** | `product_basic_info` 本次 1 分，外层有 `蝉选信息`，但未保留 `jx_status` 子键值；现有搜索映射读取 `jx_status`、活动佣金字段与“高佣活动到期时间”中文候选键。本地原始搜索样本没有到期字段。是否在基础响应中返回需完整报文核验。 |
| 5 | 销量 / 销售额及实际支持的榜单周期（日/周/月/季/半年/年/大促） | **已接入可用** | 商品搜索与视频/销售指标路径已接入，商品官方日榜本次成功、50 条，耗 5 分；本地 `_fetch_live()` 不直接调用该商品日榜端点。离线文档 `product_top_selling_product_rank_period` 支持 `day/week/month/season/half_year/year`；大促通过 `week + big_promotion=1` 且仅支持系统提供的大促窗口。不能把文档枚举等同于六种周期都已逐一线上实测。视频商品榜文档只列 `day/week/month`，且权限响应未列出其 API。 |
| 6 | 成交渠道结构（短视频 / 直播 / 商品卡销售额与占比） | **企业版有接口可补接（附接口名+单次耗分）** | `product_key_metrics_live_video_author_sales_data_period_total`（权限周期 1100 天）与 daily detail 可返回商品/销售/直播/视频/达人关键数据；当前主流程未接入。权限接口为 0 分，单次耗分未实测，报告不猜价格。 |
| 7 | 单品成交画像（买家年龄、性别、地域/所在地分布） | **企业版有接口可补接（附接口名+单次耗分）** | `product_order_profile` 已实测成功，返回 `成交画像` dict、5 个字段；本次耗 2 分。实测键名/示例值未留存，因此只能确认画像对象可取，不能把年龄/性别/地域每项都标为实测可见。 |
| 8 | 商品合规与口碑（美妆备案号、好评率、商品/商家/物流体验分、总库存、优惠券） | **企业版有接口可补接（附接口名+单次耗分）** | `product_basic_info` 本次 1 分、外层 3 个分组；已有映射尝试读备案、评分、券、库存等候选键，但 raw 子键未留存；搜索 raw 未含这些字段。当前“已标未返回”与“API 不提供”不能混为一谈。先补接/核实原始子字段比断言接口不提供更准确。 |
| 9 | 关联带货达人与对标达人筛选（含粉丝体量分层） | **企业版有接口可补接（附接口名+单次耗分）** | 商品关联达人 `product_related_commerce_author_list` 已开通但选品工作台没有接入；达人自定义库 `author_library_by_custom_search_author` 与商品推荐达人接口也在权限表。单次耗分未实测。 |
| 10 | 同款带货视频与独立爆款视频（播放链接、点赞评论、销量、脚本文案、评论热词、小蓝词、封面） | **已接入可用** | 商品关联视频 `product_related_commerce_video_list` 本次成功返回 10 条、耗 1 分；工作台已有相关带货视频/视频详情部分链路。独立热门视频、评论热词、小蓝词、脚本文案等是不同视频 API/字段链路，非本次关联视频接口一次性全部验证；若要求一站完整，还需补齐 `video_detail_info`、评论/脚本/小蓝词处理。 |

## 榜单周期：文档声明与代码实际差异

| 接口 | 文档支持周期 | 大促 | 本轮线上验证 |
|---|---|---|---|
| `product_top_selling_product_rank_period` 商品热销榜 | `day` / `week` / `month` / `season` / `half_year` / `year` | `week` 配合 `big_promotion=1`，仅限蝉妈妈系统提供的大促窗口 | 只成功测了 `day`（5 分）；其他周期未测 |
| `product_top_selling_video_product_rank_period` 视频商品榜 | `day` / `week` / `month` | 文档未声明季、半年、年、大促 | 本次权限响应未列该接口；不应宣称当前企业版 Key 可用 |
| 直播商品榜 `product_top_selling_live_product_rank_period` | `day` / `week` / `month` | 未声明 | 已列权限，未实测 |
| 热推商品榜 `product_hot_promotion_product_rank_period` | `day` / `week` / `month` | 未声明 | 离线文档如此，未实测 |

## 本次范围外明确未做

- 未对季榜、半年榜、年榜、大促逐个发起查询；不会为“验证周期”增加收费调用。
- 未重新调用商品搜索、详情、成交画像、视频详情或评论接口，不对原始请求补重试。
- 未查询达人、直播间、评论原文或视频脚本的个体数据。
- 未写任何接口原始响应样本到 `data/samples/`，避免意外保存较大的商品/达人明细。

- 3B-2 可据此优先补接成交画像、用户场景渠道结构、官方日/周/月等榜单与商品关联达人接口；但自动调用前应修正 `permissions.py` 对空 dict 权限的误判，并将权限快照按当前 Key 重新刷新。

- 实测前余额：`942.71`（接口整数显示 `942`）
- 实测后余额：`932.71`（接口整数显示 `932`）
- 总实耗：**10.00 分**
- 成功收费请求：5 次；每 API 一次、无重试；session `call_count=5`
- 本次按要求唯一文件交付：`docs/final_data_capability_audit.md`
- `git status --short`：报告写入前为空；报告写入后应仅新增 `docs/final_data_capability_audit.md`
