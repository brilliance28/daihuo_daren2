# WorkBuddy 交接单 — macOS 版本接力

> 交接对象：有 Mac 的同学（用 WorkBuddy 接力构建 macOS 版本）
> 交接日期：2026-12-02
> 项目状态：**Windows v1 已完成**（步骤 ①→⑤ 全部自测通过），macOS 端已有可用的 `.command` 启动方式；本单是把 macOS 做成“双击即用”体验的待办清单。

## 一、现在有什么（已完成，别重做）

- 完整源码在 `~/workspace/beauty-workbench/`（同时也是 Windows 绿色包的源）。
- 五步全部完成并自测通过（Mock/假模型，不耗积分）：
  - ① 后端骨架：FastAPI + SQLite、PBKDF2 密码、HS256 JWT、Fernet 加密 Key、默认账号 admin/tester（首次登录强制改密码）——`tools/smoke_test_step1.py` 28/28。
  - ② 工作流链路：Coze 导出 YAML 的 9 个节点提示词逐字移植；结构化商品绑定 + 确定性价格修正 + 校验器（价格越界/品名一致/约 45 秒/违禁词复筛）；三模板并行——`tools/smoke_test_step2.py` 32/32。
  - ③ 蝉妈妈双模式：样例模式 + 实时模式（缓存 60 分钟、节流 5 秒、重试 3 次）；`_fetch_live()` 仍是占位，等接口文档 + Key——`tools/smoke_test_step3.py` 29/29。
  - ④ 看板渲染 + 前端：Jinja2 看板（模板以 2026-12-01 已校对版为准，价格只读结构化数据）、工作台（对话提需求 + 快捷表单双入口、步骤进度、一键重试）、后台管理（账号/模型 Key/违禁词库/审计）——`tools/smoke_test_step4.py` 63/63。
  - ⑤ Windows 绿色包：`runtime/`（Python 3.12.8 embeddable + win_amd64 轮子）、`启动工作台.bat`（防闪退 + 日志）、打包脚本（密钥扫描 + zip）——`tools/smoke_test_step5.py` 24/24。
- Windows 包：`dist/美妆带货智能体工作台-Windows-v1.zip`（含 `runtime/`，约 55MB 解压后）。
- 关键参考资料都在 `blueprint/`（只读）：Coze 导出 YAML、9 节点提示词全文、MANIFEST。

## 二、macOS 端现状（已可用）

- `启动工作台.command`：双击运行；首次自动建 `.venv` 并 `pip install -r requirements.txt`（需联网一次）；自动找空闲端口、开浏览器。
- 首次双击会被 Gatekeeper 拦截：右键 → 打开，或 `xattr -d com.apple.quarantine "启动工作台.command"`。
- 其余逻辑与 Windows 完全一致（同一份 `run.py` + `app/`）。

## 三、需要你做的（按顺序）

1. **真机冒烟**（30 分钟）：在 Mac 上解压源码（或等 Windows 包里的源码部分），双击 `.command`，完成：登录（admin/admin123 → 改密码）→ 后台录一个豆包 Endpoint Key（测试期临时 Key，找 Quinn 要）→ 对话提需求跑一轮 → 看板能下载打开。把结果（成功/失败 + 日志）回给 Quinn。
2. **做 macOS 绿色体验（二选一）**：
   - **A. 轻量方案（推荐）**：保持 `.command` + 自动 venv，只需写一份《macOS 首次使用说明》（Gatekeeper、Python 安装、常见报错），放到 `docs/`。工作量最小，用户可接受。
   - **B. `.app` 打包**：用 PyInstaller（`--windowed --add-data`）或 Briefcase 打一个双击 `.app`。注意：需把 `app/templates`、`app/static`、`app/board/templates`、`app/seeds` 一并打进包；`data/` 必须在首次运行时建在 `~/Library/Application Support/美妆带货工作台/`，不能写进 `.app` 里（签名后只读）；启动日志写到该目录。完成后在两台不同 Mac 上验证。
3. **验证清单**（做完打勾回给 Quinn）：
   - [ ] 全新 Mac（没装过本项目）双击即开，无需手动装依赖
   - [ ] 登录、改密、录 Key、连接测试全通
   - [ ] 对话提需求 + 表单生成各跑一轮成功，看板下载可打开
   - [ ] 重启电脑后再次双击仍能启动（数据不丢）
   - [ ] `data/` 不在应用包内，删包重装后旧数据可迁移（拷 `data/` 即恢复）
4. **回填文档**：把 macOS 的实际操作步骤与坑写进 `docs/跨端适配说明.md` 的 macOS 一节；在 README 的 macOS 部分补上你的验证结果。

## 四、千万别碰的红线

- **不要把任何真实 API Key 写进代码、包里或文档里**。Key 只由管理员在后台录入；测试用临时 Key，用完即废。
- **不要把 `data/`（数据库 + 密钥文件）随包发给别人**。打包脚本 `tools/build_package.py` 已排除 `data/`，改打包逻辑时保持这条。
- **不要改工作流提示词原文**：`app/workflow/prompts.py` 是从 Coze YAML 逐字移植的；改提示词要先跟 Quinn 确认。
- **不要动价格校验逻辑**：`app/workflow/products.py`（结构化覆盖）、`app/workflow/repair.py`、`app/workflow/validate.py` 是根治改价的核心，改动前先跑 `tools/smoke_test_step2.py`。
- 蝉妈妈真实接口还没到：`app/chanmama/client.py` 的 `_fetch_live()` 仍是占位，**不要自己编一个假接口**；拿到接口文档 + Key 后只补这一个方法。

## 五、你需要找 Quinn 要的东西

- 豆包测试期临时 Key（火山方舟 Endpoint ID，`ep-` 开头）——正式 Key 另行管理，不要混用。
- 一台可测试的 Mac（macOS 版本、是否装 Python 3.12）。
- 验收标准确认：macOS 端做到 A 方案还是 B 方案（建议先 A，真机验证通过后再决定要不要 B）。

## 六、联系与资料

- 项目蓝图：`~/workspace/美妆带货智能体工作台-蓝图逆向与架构设计.md`
- Coze 侧背景（工作流、发布、积分、待办）：见项目根目录的 `Coze-CN-*.md` 与 `美妆带货全案执行看板-已校对.html`。
- 遇到问题先跑对应自测脚本定位，再找 Quinn；自测全部用 Mock，不耗积分。
