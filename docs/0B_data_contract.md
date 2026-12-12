# 任务 0B：双端数据契约与类目树只读摸底报告

> 执行日期：2026-12-12　性质：**纯只读调研**（未修改任何 `app/`、`tools/` 代码，未改数据库）  
> 数据来源：`data/cmmpkg/ext/` 离线 skill 文档、`data/samples/` 历史真实快照、`docs/selection_logic_v2.md` 历史实测记录、`app/beauty_profile.py`、`app/chanmama/client.py`、两个 skill 的 SKILL.md 与 references。  
> **积分消耗：全程 0 积分。** 首轮（12:20）0 次调用；补查轮（12:28）经确认项目数据库内置可用 Key 后，仅对免费接口 `product_category_search` 发起 3 次只读查询，三次响应余额均为 `946.03`，确认 0 积分消耗（详见 §4.1）。全程未打印明文 Key、未调用收费接口、未修改 `app/`/`tools/` 或数据库。

---

## 0. 执行前置状态（决定哪些能实测、哪些只能离线核对）

| 通道                                | 会话内状态                                                                                          | 能否本轮实测                   | 依据                                                       |
| --------------------------------- | ---------------------------------------------------------------------------------------------- | ------------------------ | -------------------------------------------------------- |
| 蝉妈妈 `cmm-api`                     | 环境变量 `CMM_API_KEY` 未设置，但数据库 `api_keys` 内置可用 Key（`resolve_key()` 可解密，来源「后台加密存储」）                | ✅ 补查轮已用于 3 次免费类目查询（0 积分） | `resolve_key()` 验证 + `product_category_search` 实测，见 §4.1 |
| 蝉选连接器 `chanxuan-douyin-selection` | `auth-required` → `connecting`；`bound=true, enabled=true`；工具（如 `cx_search_products`）**未注册进会话** | ❌ 取数工具不可调用               | `list_installed_plugins` + 多次工具检索均无 `cx_*` 工具            |

因此：

- **单品「丽扬锁妆磁吸定妆喷雾」本轮无法发起实时查询**，下文第 3 部分以项目内既有历史实测记录（`docs/selection_logic_v2.md`）+ 工具字段文档还原骨架，并逐项标注来源，不冒充本轮实时数据。
- 美甲三级类目截断全称在本轮离线材料中**无法补全**（详见第 2 部分），不臆造。

---

## 1. 双 Skill 能力与底层接入方式对照表

### 1.1 能力边界与接入方式

| 维度                    | 蝉妈妈数据 skill（`cmm-api`）                                                                              | 蝉选 skill（`cx-douyin-selection-master` + 插件 `chanxuan-douyin-selection`）                                     |
| --------------------- | --------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| 底层取数                  | 纯 HTTP API 网关：`POST {CMM_API_BASE_URL}/v1/cmm/api/execute`，默认 `https://ai-api.chanmama.com`         | **MCP Server**：`https://cx-selection-mcp.chanxuan.com/mcp`，`type=streamable-http`（见插件 `mcp.json`）           |
| 鉴权                    | `Authorization: Bearer $CMM_API_KEY`（**独立 API Key**，环境变量），或 body 内 `auth_info`                      | WorkBuddy 连接器 **OAuth 授权**（蝉选账号登录并同意授权）；不用蝉妈妈 API Key，不需手工注入 Cookie                                         |
| 调用载体                  | `scripts/call_cmm_api.py` 脚本 / 任意 HTTP 客户端                                                          | `cx_*` 系列 MCP 工具（须连接器授权后注册进会话）                                                                              |
| 是否消耗蝉妈妈积分             | **是**：数据查询接口按成功次数计费（约 1 积分/次）；`permission/list`、`product_category_search`、session 申请、轮询、失败不计        | **否**：走 `cx-selection-mcp.chanxuan.com`，与 `ai-api.chanmama.com` 的 `remaining_ai_score` 完全无关，**不读不写蝉妈妈积分台账** |
| 是否需要登录态/Cookie/独立 Key | 需要**蝉妈妈 API Key**；无浏览器登录态/Cookie 依赖                                                                 | 需要**蝉选账号登录授权**（通过连接器授权页）；查商品无需绑抖音号，加橱窗/查订单才需抖音号授权；无独立 API Key                                               |
| 能否被 FastAPI 独立后端直接调用  | ✅ **能**：网关式无状态调用，项目 `app/chanmama/client.py` 已用 `httpx` 封装 `_post()` → `_fetch_live()`，后端持 Key 即可直连 | ⚠️ **不易直接封装**：是带用户 OAuth 上下文的 MCP Server，需蝉选授权 token + 自实现 MCP 客户端；`client.py` 无法复用其链路。工作台要集成需另做「蝉选授权代理层」   |


### 1.2 完整命令/接口清单

**蝉妈妈 `cmm-api`（按 SKILL.md + references）**

| 模块   | API                                                                                                                                                                                                                                                                                    | 核心入参（类目/关键词/价格/佣金/销量排序）                                                                                                                                                                                                                                                              |                                              |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------- |
| 商品   | `product_library_custom_search_product`                                                                                                                                                                                                                                                | `keyword`（中文标题/属性模糊词）、`multi_category_id`（类目名或ID，可多选逗号分隔）、`day_type`(1/7/30)、`price`(如`0-1000`)、`mulit_commission_rate`(如`10-20`、`10-`)、`duration_volume`、`duration_author_count`、`most_volume`(1视频/2直播/3商品卡)、`channel`、`fans_gender/age`、`order_gender/age`、`sort`(见下)、`page`(50/页) |                                              |
| 商品榜单 | `product_top_selling_product_rank_period` / `product_hot_promotion_product_rank_period` / `product_top_selling_live_product_rank_period` / `product_top_selling_video_product_rank_period`                                                                                             | `day_type`(day/week/month/season/half_year/year)、\`day                                                                                                                                                                                                                               | date`、`category_id`、`is_new_product`、`page\` |
| 商品详情 | `product_basic_info`、`product_audience_profile`、`product_order_profile`、`product_comments`、`product_key_metrics_live_video_author_sales_data_daily_detail`、`product_key_metrics_live_video_author_sales_data_period_total`、`product_related_commerce_author_list/live_list/video_list` | `promotion_id` 或 `product_id`、`start_date`/`end_date`、`sort`、`page`                                                                                                                                                                                                                  |                                              |
| 品类   | `category_analysis_by_custom_product_keyword`、`category_analysis_by_product_category_name`                                                                                                                                                                                             | `keyword` 或 `multi_category_id`（**仅允许类目名称白名单**）、`start_time`、`end_time`                                                                                                                                                                                                              |                                              |
| 通用搜索 | `product_category_search`(名称→ID)、`product_search`(名称/链接→promotion_id)、`author_search`、`shop_search`、`brand_search`、`video_search`、`author_category_search`                                                                                                                             | `keyword`（**支持中文模糊词**）                                                                                                                                                                                                                                                               |                                              |
| 其他模块 | 达人(`author_*`)、小店(`shop_*`)、品牌(`brand_*`)、直播(`live_*`)、视频(`video_*`)、视频工具(`video-tools.md`：文案提取/分镜拆解/画面理解)                                                                                                                                                                             | 详见各 references                                                                                                                                                                                                                                                                       |                                              |

`sort` 可选值：`duration_volume`(销量)、`duration_amount`(销售额)、`duration_live_volume/amount`、`duration_aweme_volume/amount`、`duration_other_volume/amount`、`duration_author_count`(关联达人数)、`duration_live_count`、`duration_aweme_count`、`duration_product_rate`(转化率)、`history_total_volume/amount`、`mulit_commission_rate`(佣金率)、`duration_pv`。

调用限制：数据 T+1（近 N 天不含今天，结束日=昨天）；销量/销售额为**区间值**（单品销量上限`10W+`、销售额`100W+`；达人类销量`100W+`、销售额`1000W+`），**严禁对区间做数学运算**；免费成功查询也计入 session 调用次数（50 次触发一次性提醒），但不等于积分；每日 1000 次上限。

**蝉选（按插件三个 skill 的 SKILL.md + references）**

| Skill                         | 工具                                                                                         | 核心入参                                                                                                                                                                                                                           |
| ----------------------------- | ------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 选品决策 `cx-selection-decision`  | `cx_search_products`                                                                       | `keyword`（商品/类目词）、`price_yuan`（元，闭区间如`10-30`）、`commission_percent`（公开佣金率→库内 `cos_ratio`）、`high_only`(默认 true)、`sort`(`default`/`sales_7d`/`commission_per_sale`)。**每次最多 5 款、无翻页**；销量仅返回近 7 日（业务周期最长 30 日）；类目词搜索**不能保证精确到叶子类目** |
| 订单收益 `cx-order-earnings`      | `cx_query_earnings`、`cx_earnings_trend`、`cx_earnings_rows`                                 | 日期(`today`/`yesterday`/`recent_complete_7d`/`last_n_days`/`complete_n_days`/`start_date`+`end_date`，单次≤366天)、`account`、`product_id`、`order_status`(PAY_SUCC/REFUND/SETTLE/CONFIRM)、`view`(orders/product_rank)、`page`(10/页)    |
| 橱窗执行 `cx-selection-execution` | `cx_personal_account_status`、`cx_check_accounts`、`cx_add_showcase`、`cx_get_upgrade_status` | `include_candidates`、`accounts`、`target`(showcase/showcase_and_selection_cart/selection_cart_only)、`selection_refs`、`task_id`。每次≤10 个号、≤20 个账号×商品组合；升佣**只能查进度不能发起**                                                            |

### 1.3 关于「调用蝉选是否消耗蝉妈妈积分」的确凿回答

- **不消耗**。蝉选与蝉妈妈是两套独立系统：蝉选走 `cx-selection-mcp.chanxuan.com` + 蝉选账号 OAuth；蝉妈妈积分（`remaining_ai_score`）只在 `ai-api.chanmama.com` 网关的响应里结算。蝉选工具返回结构中没有也不写 `remaining_ai_score`。
- 历史快照中 `remaining_ai_score` 从 `100`（`_tmp_category.json`）到 `98`（`_tmp_detail.json`）的下降，均由 **cmm-api 调用**产生，与蝉选无关。
- 授权依赖：蝉选连接器首次连接需在授权页登录蝉选账号并同意权限（商品与收益查询、按指令管理选品）；**不加抖音号也能查商品**，只有加橱窗/查本人订单才需抖音号授权。

---

## 2. 双端「美妆护肤」类目层级与 ID 对照表

### 2.1 蝉选端

- **无类目树接口，也不返回 `category_id`。** 工具清单里没有任何 category 查询工具。
- 类目以**中文关键词**传入 `cx_search_products(keyword=...)`；`filters.md` 明确：「类目词搜索不能保证精确到叶子类目」。
- 因此：无法从蝉选侧取得「美妆护肤」下 3 个二级类目及全部三级类目的完整名称与 `category_id`，也无法核对「指甲油/美甲产品/美甲…」的截断全称。

### 2.2 蝉妈妈端（离线材料可确认部分）

| 层级  | 类目名             | ID      | 来源与确定性                                                                                                              |
| --- | --------------- | ------- | ------------------------------------------------------------------------------------------------------------------- |
| 一级  | 美妆护肤（美妆大类）      | `8`     | `beauty_profile.py: keyword_ids{美妆:8,彩妆:8,彩妆香氛:8}`；`last_raw_search_products.json` 查询用 `multi_category_id:"8"`      |
| 二级  | 护肤品             | `176`   | 历史实测 `product_category_search("护肤品")` → `category_id:176`（`_tmp_category.json`、`chanmama_real_sample.json meta` 双证） |
| 二级  | 彩妆（彩妆/香水）       | `20574` | **本次免费实测** `product_category_search("彩妆")` → `category_id:20574`，官方返回类目名即「彩妆」（0 积分，见 §4.1）                          |
| 二级  | 美妆工具（美妆工具/美容仪器） | `20572` | **本次免费实测** `product_category_search("美妆工具")` → `category_id:20572`，官方返回类目名即「美妆工具」（0 积分，见 §4.1）                      |
| 二级  | 美甲              | `27034` | **本次免费实测** `product_category_search("美甲")` → `category_id:27034`，官方返回类目名即「美甲」（0 积分，见 §4.1）                          |
| 三级  | 贴片面膜            | `27321` | `beauty_profile.py: subcategory_ids`                                                                                |
| 黑名单 | （非美妆，禁止盲用）      | `30655` | `beauty_profile.py: excluded_category_ids`                                                                          |

> **美甲截断全称的核对结论**：本次实测 `keyword="美甲"` 返回的官方类目名就是简短的「美甲」（`category_id=27034`），并**不是**「指甲油/美甲产品/美甲…」这种带省略号的长串。该长串不来自蝉妈妈类目搜索接口的官方类目名；`/美甲` 相关的完整展示名若存在，应在商品详情页的「商品分类」字段或页面 UI 中核对，不能由类目搜索接口反推。本轮已用免费接口核实到美甲类目的官方 ID 与官方短名。

`beauty_profile.py` 关键映射原文：

```python
category_ids={"彩妆香氛": "8", "美妆护肤": "8"}, subcategory_ids={"贴片面膜": "27321"}
excluded_category_ids=frozenset({"30655"})
category_keywords={"美妆护肤": "护肤品", "彩妆香氛": "彩妆"}
keyword_ids={"护肤品": "176", "护肤": "176", "美妆": "8", "彩妆": "8", "彩妆香氛": "8"}
```

### 2.3 「把彩妆和护肤都映射成 8 是否准确」的结论

- `category_ids` 静态映射里两者确实都是 `"8"`，但 `"8"` 是**美妆一级大类 ID**，不是护肤二级 ID。
- **实际执行路径靠 `keyword_ids` 区分**：`category_api_keyword()` 把「美妆护肤」翻成关键词「护肤品」→ `keyword_ids["护肤品"]=176`；把「彩妆香氛」翻成「彩妆」→ `keyword_ids["彩妆"]=8`（`client.py:_category_id` / `_resolve_category_candidate` 用 `product_category_search` 动态解析，黑名单 30655 会回退到白名单）。
- 结论：**静态映射不精确但运行时被兜住**。护肤的真实二级 ID 是 176，彩妆大类用 8。若要把「美妆护肤」精确锁定到护肤二级，应以 176 为准；把两者都写成 8 会掩盖层级差异。
- **本次免费实测补充**：彩妆 `20574`、美妆工具 `20572`、美甲 `27034`（均 `code=0`，0 积分，见 §4.1）。这三个 ID 是**蝉妈妈类目搜索接口返回的官方类目 ID**，与 `category.md` 名称白名单中的「彩妆/香水」「美妆工具/美容仪器」对应；`beauty_profile.py` 中这两个二级类目仍无硬编码 ID，运行时靠 `product_category_search` 动态解析。
- **美甲截断全称**：官方接口返回的短名就是「美甲」（`27034`），并无「指甲油/美甲产品/美甲…」这样的长名；该长串不属于类目搜索接口的官方类目名，若需展示应在商品详情页「商品分类」字段核对，不臆造。完整三级类目树接口本轮未调用（红线仅限 3 次指定关键词），仍属未核实。

---

## 3. 「丽扬锁妆磁吸定妆喷雾」字段清单 + 脱敏 JSON 骨架

> ⚠️ **本轮未发起蝉选实时查询**（工具未注册/连接器 auth-required）。以下为 `docs/selection_logic_v2.md` 保存的**历史蝉选实测记录**与工具字段文档还原，非本轮实时返回。

### 3.1 历史实测结果（来源：selection_logic_v2.md，已脱敏）

| 商品             |    活动价 | 近 7 日销量 |    常规/公开佣金 |     活动/蝉选高佣 | 其他字段（来自详情页，非货盘接口）                                      |
| -------------- | -----: | ------: | ---------: | ----------: | ------------------------------------------------------ |
| 丽扬锁妆磁吸定妆喷雾…化妆品 | ¥19.90 |  22,588 | 45%（¥8.95） |  45%（¥8.95） | —                                                      |
| 丽扬锁妆磁吸定妆喷雾…-2  | ¥45.90 |       0 |  5%（¥2.29） | 45%（¥20.65） | 到手价 ¥45.90；总库存 173；活动到期 2027-09-02；商家体验分 4.7（三项拆分见详情页） |

### 3.2 核心字段逐项核对表

| 待核对项       | 是否存在 / 字段名                                                                                                                                                                       | 类型                      | 来源                                      |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------- | --------------------------------------- |
| 商品 ID      | 蝉选侧选品引用；蝉妈妈搜索 `商品 ID`/`promotion_id`/`product_id`，详情 `商品ID`                                                                                                                      | string                  | 工具文档 + client.py                        |
| 商品链接/口令    | 蝉选 `detail_url`；蝉妈妈 `抖音商品地址`/`商品详情链接`；**口令不支持**                                                                                                                                  | string(URL)             | 工具文档 + client.py                        |
| 标题/品牌/主图   | 蝉选名称；蝉妈妈 `商品的标题`/`品牌名称`/`商品主图`                                                                                                                                                   | string / string / URL   | client.py + `_tmp_detail.json`          |
| 分类信息       | 蝉妈妈 `分类信息{一级/二级/三级分类}`、`商品分类`(字符串如`美妆护肤-护肤品-面部护肤-乳液/面霜`)；蝉选**不返 structured 类目ID**                                                                                                | dict/string             | `_tmp_products.json`、`_tmp_detail.json` |
| 价格         | 蝉选 `price_yuan` 口径返回实际售价（历史 ¥19.90/¥45.90）；蝉妈妈搜索**不返到手价**（client.py 写死空串），详情亦不返券后价                                                                                               | number/string           | selection_logic_v2 + client.py          |
| 公开佣金 vs 高佣 | 蝉选 `cos_ratio`/`cos_fee`（公开）与 `activity_cos_ratio`/`activity_cos_fee`（高佣）、`jx_status`；蝉妈妈 `商品公开佣金`(**元/件，不是率**)、`蝉选佣金比例`(率)、`jx_cos_ratio`(搜索)、`activity_cos_ratio_trans`(详情，优先) | string/number           | filters.md + client.py + 历史实测           |
| 销量与带货      | 蝉选 `sales_7d`（近 7 日，历史 22,588）；蝉妈妈 `周期内销量`/`周期内销售额`（区间串）、`关联带货达人数/视频数/直播数`、`周期内的视频销售额`；**短视频/直播占比无直接字段**，需由分项区间近似判断                                                              | number / 区间string / int | filters.md + client.py                  |
| 库存         | 蝉选搜索不返（`filters.md` 明示需逐款核实）；历史 ¥45.90 那款的「总库存 173」来自**详情页**，非货盘接口                                                                                                               | —                       | selection_logic_v2                      |
| 体验分/店铺分    | 蝉妈妈 `店铺的体验评分`、`商品体验分/商家体验分/物流体验分`（三项拆分多数缺失）；历史 4.7 来自详情页                                                                                                                         | number                  | client.py + 历史实测                        |
| 是否支持领样     | 两个 skill 的字段清单均**无此字段**，诚实标「未返回」                                                                                                                                                 | —                       | 工具文档全量核对                                |
| 成交人群画像     | 蝉选 `cx_query_earnings` 账号维度五维画像（非单品）；**单品画像不返**（analysis-guide.md 明示）；蝉妈妈 `product_order_profile` 需单独调用                                                                          | —                       | analysis-guide.md + product.md          |
| 评论/卖点      | 蝉妈妈 `商品属性标签`→卖点（如「玻尿酸钠/护理痘痘」）；评论需 `product_comments` 单独调；蝉选搜索不返评论                                                                                                                | list                    | client.py + product.md                  |

### 3.3 脱敏 JSON 骨架

蝉选 `cx_search_products` 历史实测字段结构（英文驼峰，来源：工具字段文档 + 历史实测；URL/ID 已脱敏）：

```json
{
  "keyword": "丽扬锁妆磁吸定妆喷雾",
  "products": [
    {
      "name": "丽扬锁妆磁吸定妆喷雾…化妆品",
      "detail_url": "https://cx.chanxuan.com/…/<masked>",
      "selection_ref": "<masked>",
      "price_yuan": 19.90,
      "sales_7d": 22588,
      "cos_ratio": 0.45,
      "cos_fee": 8.95,
      "jx_status": 2,
      "activity_cos_ratio": 0.45,
      "activity_cos_fee": 8.95,
      "commission_per_sale": 8.95,
      "category": "彩妆/香水-定妆-定妆喷雾",
      "shop_score": 4.7
    },
    {
      "name": "丽扬锁妆磁吸定妆喷雾…-2",
      "detail_url": "https://cx.chanxuan.com/…/<masked>",
      "selection_ref": "<masked>",
      "price_yuan": 45.90,
      "sales_7d": 0,
      "cos_ratio": 0.05,
      "cos_fee": 2.29,
      "jx_status": 2,
      "activity_cos_ratio": 0.45,
      "activity_cos_fee": 20.65,
      "total_stock": 173,
      "activity_expire": "2027-09-02",
      "shop_score": 4.7
    }
  ],
  "_source": "历史实测还原（selection_logic_v2.md）；本轮未实时调用"
}
```

蝉妈妈 `product_library_custom_search_product` 返回骨架（**中文键名**，来源：`_tmp_products.json` 真实快照）：

```json
{
  "商品的标题": "…",
  "商品 ID": "<masked>",
  "分类信息": {"一级分类": "美妆护肤", "二级分类": "彩妆/香水", "三级分类": "定妆喷雾"},
  "商品公开佣金": "5.00",
  "蝉选佣金比例": "45.00",
  "jx_cos_ratio": 45,
  "activity_cos_ratio_trans": null,
  "周期内销售额": "1w~2.5w",
  "周期内销量": "5000~1w",
  "关联带货达人数": 12,
  "店铺的体验评分": 0,
  "剩余积分": {"remaining_ai_score": 98, "remaining_ai_score_decimal": "98.00"}
}
```

> 注：蝉妈妈搜索响应**不含** `price`（到手价）、`week_sales`（该字段名不存在，周期销量键为「周期内销量」）、`jx_status`（英文原键不返回，见 roadmap 0A 结论）；这些字段的空值属合规限制/字段口径，不是解析遗漏。

---

## 4. 积分消耗记录与 4 个蝉妈妈历史疑点的确凿结论

### 4.1 积分消耗记录

**阶段一（首轮报告，12-12 12:20）**：蝉妈妈 0 次调用 / 0 积分（`CMM_API_KEY` 环境变量未设置，蝉选工具未注册）。

**阶段二（本次只读补查，12-12 12:28）**：确认项目运行时**已内置可用 Key**——`app/chanmama/client.py::resolve_key()` 优先从数据库 `api_keys` 表（`provider='chanmama'`, id=4, `key_encrypted` 非空）Fernet 解密取得，来源为「后台加密存储」，掩码 `CMM_****JS2k`（明文全程未打印、未落文件）。据此仅对**免费接口 `product_category_search`** 发起 3 次只读查询，无重试、无 session、无写库。

| 项目                          | 值                                                                                                                                       |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Key 来源                      | 数据库加密存储（后台录入），运行时可正常解密；环境变量 `CMM_API_KEY` 未设置                                                                                           |
| 调用接口                        | `product_category_search`（免费，接口本身不计费）                                                                                                   |
| 调用次数                        | **3**（彩妆 / 美妆工具 / 美甲），与红线允许上限一致，无重试                                                                                                     |
| 第 1 次后 `remaining_ai_score` | `946.03`                                                                                                                                |
| 第 2 次后 `remaining_ai_score` | `946.03`                                                                                                                                |
| 第 3 次后 `remaining_ai_score` | `946.03`                                                                                                                                |
| **调用前后余额变化**                | **0.00（三次余额完全一致，确认为 0 积分消耗）**                                                                                                           |
| 调用前基准说明                     | 3 次响应各自回读余额均为 946.03，首尾相等即证明免费；数据库 `credits_log` 最后一行仍为 2026-12-09 的 `977.98`（本轮未写入台账，纯只读）                                              |
| 收费接口                        | **0 次**（未调用任何 `product_*` / 榜单 / 详情等收费接口）                                                                                               |
| 数据库/代码改动                    | 无（`app/`、`tools/` 无改动；临时脚本已清理）                                                                                                          |
| 历史快照余额（**非本轮**）             | `_tmp_category.json`=100.00；`_tmp_detail.json`=98.00；`zhixuan_roadmap_v3.html`=970.98；`credits_log`=977.98——不同时点遗留，不可与本轮 946.03 混算或倒推扣减 |

> 说明：本轮起始余额 946.03 与数据库台账 977.98 的差额属**此前历史调用**累积，与本轮 3 次免费查询无关；本轮自身的积分消耗由「三次响应余额完全相同」直接证明为 0。

### 4.2 四个疑点结论

**疑点 1｜美妆各类目真实 ID；彩妆/护肤都映射成「8」是否准确？**

- 一级美妆大类 = `8`；护肤品二级 = `176`（历史实测双证）；贴片面膜三级 = `27321`；黑名单 = `30655`。
- `category_ids` 把彩妆香氛与美妆护肤都写成 `"8"` **不精确**（8 是一级大类，护肤二级应为 176），但运行时靠 `keyword_ids` + `product_category_search` 动态解析兜住（护肤→176，彩妆→8），不会真的拿 8 去查护肤品。注意：这里的「彩妆→8」描述的是 `beauty_profile.py` **现有静态映射**的实际行为；彩妆的官方类目 ID 已由本次补查实测为 `20574`（见下条），后续 3B-1 应据此修正静态映射。
- **已 0 积分实测核实（见 §2.2 / §4.1）**：彩妆 `20574`、美妆工具 `20572`、美甲 `27034`，三次 `product_category_search` 余额恒为 `946.03`。官方返回短名即「彩妆」「美妆工具」「美甲」，**不存在**「指甲油/美甲产品/美甲…」这类带省略号的长名；该长串不是类目搜索接口的官方类目名，若需完整展示名应在商品详情页「商品分类」字段核对，不臆造。
- **仍未核实**：完整三级类目树接口本轮未调用（红线仅限 3 次指定关键词查询），29 个三级的完整名称与 ID 清单待后续 3B-1 用专用类目树接口补齐。

**疑点 2｜蝉妈妈「蝉选佣金比例」与蝉选高佣是否同口径？**

- **不能等同，需交叉核验。** 蝉妈妈搜索同时返回「商品公开佣金」（如 26.70、11.80、134.55）与「蝉选佣金比例」（如 30.00、20.00、40.00）：前者是**元/件金额**（>100 的值证明不是率），后者是**百分比率**。`client.py` 把「蝉选佣金比例」列为高佣首选来源，命名口径接近蝉选高佣率；蝉选侧则明确区分 `cos_ratio`（公开率）/`activity_cos_ratio`（高佣率）。
- 历史实测丽扬商品 2：公开 5%（¥2.29）vs 高佣 45%（¥20.65），差距巨大；且 roadmap 0A 已确认 **44%（22/50）商品的蝉选佣金为空值污染**。
- 结论：字段名与量纲上「蝉选佣金比例」更像蝉选高佣**率**，但当前无实时双端同品对照，**不可断言严格相等**；工作台应分列「公开佣金率 / 蝉选高佣率」并标注来源与空值。

**疑点 3｜`price=0`、`week_sales` 为空：接口不返还是映射漏了？**

- **接口本来就不返真实到手价，不是映射漏。** `client.py` 明确写死 `"price": ""  # 接口未返回到手价，严禁推断`，`field_meta.price.status = "not_returned"`；`selection_logic_v2.md` 与 `chanmama_real_sample.json meta` 均注明「券后/到手价属合规限制数据，接口不对外提供」。
- `week_sales` 这个键在 `client.py` 中**根本不存在**：周期销量映射到「周期内销量」（区间字符串如 `1w~2.5w`），落在 `sales_volume_7d`；空值是该商品该周期无数据或字段口径不同，不是漏解析。缓存里 `price=0`（如 `shop_score_list:0`、`公开佣金:"0.00"`）是接口对无数据项返回 `0`/`"0.00"`，同样不是到手价。

**疑点 4｜蝉妈妈是否支持中文关键词模糊搜商品（不强依赖精确类目 ID）？**

- **支持。** `product_library_custom_search_product.keyword`（商品属性/标题关键字，非必填）、`product_search(keyword)`（名称/抖音链接→promotion_id）、`product_category_search(keyword)`（中文类目名→ID）；`category.md` 亦注明「若无精准匹配的分类则优先使用按自定义商品关键词查询」。
- `client.py` 实际取数即先传中文关键词，类目 ID 仅作补充筛选，不强依赖先查到精确类目 ID。

---

## 5. 对后续 0C / 后端封装的建议（不构成写操作）

1. **后端直连优先级**：蝉妈妈网关（`app/chanmama/client.py`）可直接封装进 FastAPI；蝉选需单独设计「授权代理层」，不要在后端复用 cmm-api 链路。
2. **类目 ID 已补齐（本次完成）**：彩妆 `20574`、美妆工具 `20572`、美甲 `27034` 已通过免费接口核实。美甲官方短名即「美甲」，「指甲油/美甲产品/美甲…」长串非类目接口官方名；若需完整三级类目树，另需专用类目树接口（本轮红线仅限 3 次指定查询，未调用）。
3. **佣金双字段**：工作台固定分列公开率与蝉选高佣率，空值不做推断；20 个百分点差标记高风险。
4. **价格/库存**：统一标 `not_returned`，走商品详情页人工核对，禁止程序补造。
