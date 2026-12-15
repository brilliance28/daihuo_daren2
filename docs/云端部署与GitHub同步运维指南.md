# 智选工作台（美妆带货智能体 v2.1）— 云端部署与 GitHub 热更新运维指南

> 适用场景：**本地开发修改（Antigravity 独立升级版）→ 推送独立 GitHub 新仓库 (`brilliance28/daihuo_daren2`，与原 WorkBuddy 仓库 `daihuo_daren` 完全隔离不重合) → 云端 Ubuntu 服务器一键拉取更新 → 达人直接用浏览器访问网页，零安装包下载**。

---

## 一、云端架构关键设计（保障「达人零麻烦 + 多人省积分」）

1. **1 主账号 + 6 个子账号独立蝉妈妈 Key 隔离**：
   - 管理员登录 `/admin` → **「账号」**页签，为管理员及 6 位达人/运营员工账号分别绑定各自从 `https://ai.chanmama.com/setting` 复制的专属 Key（支持自动剥离 `CMM_API_KEY=` 前缀，Fernet 加密入库）。
   - **谁登录点选品，后端就调用谁绑定的那把子账号 Key**，各自扣自己的子账号额度；未单独绑 Key 的账号自动回退使用「数据源」页的全局主 Key。
   - **云端共享本地商品池缓存**：虽然扣费按个人 Key 隔离，但拉回的 50 条热销商品池与详情缓存在云端全员共享——第 1 位达人花 1 积分拉过的同品类，其他 5 位达人在缓存期内筛同品类 **0 积分秒出**。
2. **蝉选货盘管理员一次授权 · 达人免查价自动补到手价与双佣金**：
   - 管理员登录 `/admin` → **「数据源」**页签底部，点击 **「一键扫码连接蝉选」**，登录团队蝉选账号同意授权一次（支持 `refresh_token` 到期自动静默续期）。
   - 授权完成后，任意达人发起选品时，系统在初筛出 Top 候选品后自动调用蝉选 MCP `cx_search_products`（**0 蝉妈妈积分**），自动填好**实际售价（`price_yuan`）**、**常规公开佣金率（`cos_ratio`）**、**蝉选活动高佣率（`activity_cos_ratio`）**及**双佣金落差预警**。达人在定品页无需再去手动查价填价格，点一下即可确认生成全案与剪映工程 ZIP。
3. **关键容器约束**：
   - **必须保持 `--workers 1`**（已在 `Dockerfile` 写死）：工作流后台线程表 `TASKS` 与同查询防并发单飞锁 `_LOCKS` 在进程内协调，单进程异步 + SQLite WAL（`busy_timeout=15000ms`）可稳定支撑团队 6～20 人同时在线操作。
   - **必须持久化挂载 `./data:/app/data`**：`workbench.db`、`.fernet.key`（API Key 加密主密钥）、`.jwt.key` 均位于 `/app/data`，挂载后任意重构更新镜像均不丢失任何账号、历史记录或已绑定 Key。

---

## 二、首次上云部署步骤（Ubuntu 22.04 / 24.04，2 核 4G 即可）

```bash
# 1. 安装 Docker 与 Compose 插件（若服务器已安装可跳过）
curl -fsSL https://get.docker.com | sh

# 2. 克隆你的 Antigravity 独立 GitHub 仓库（与原 daihuo_daren 隔离）
git clone https://github.com/brilliance28/daihuo_daren2.git /opt/daihuo_daren2
cd /opt/daihuo_daren2

# 3. 创建持久化数据目录并构建启动
mkdir -p data
docker compose up -d --build

# 4. 检查健康状态（返回 {"ok":true,...} 即启动成功）
curl http://127.0.0.1:8765/health
```

> **域名与 HTTPS 建议**：使用 Nginx / Caddy 将你的域名反向代理到 `http://127.0.0.1:8765`（注意反代保留 `Host` 与 `X-Forwarded-Proto` 头，这样后台发起「一键扫码连接蝉选」时生成的 `redirect_uri` 会自动匹配你的公网 HTTPS 域名）。

---

## 三、日常优化后的一键云端热更新（30 秒生效，客户零感知）

1. **在你的本地电脑提交并推送到 GitHub**：
   ```powershell
   git status
   git push origin main
   ```
2. **在云服务器拉取最新代码并重建容器（数据卷 `./data` 完全保留）**：
   ```bash
   cd /opt/daihuo_daren2
   git pull
   docker compose up -d --build
   ```
3. 达人刷新浏览器网页即可直接使用最新功能，无需下载或重装任何软件。
