// -*- coding: utf-8 -*-
// 智选美妆工作台 · 双擎联动与四大独创能力模块（无外部依赖）
// ① 双擎无刷新工作舱（智选全案舱 ⇄ 三榜雷达·拆解舱 ⇄ 3分钟省分指南）
// ② 全视口实拍滚屏提词器（支持镜面翻转、语速字号调节、实时景别动作 HUD）
// ③ 达人专属人设声纹记忆舱（1主+6子按账号独立持久化，自动注入顾问对话与58s全案脚本）
// ④ 内置 3 分钟上手与 0 积分省钱红宝书 + 抖音扫码核价 + Ctrl+V 截图反馈胶囊
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");

  const bridge = () => window.__WB_STUDIO_BRIDGE__ || null;
  async function studioApi(path, opts = {}) {
    const b = bridge();
    if (b && typeof b.api === "function") {
      return b.api(path, opts);
    }
    const tk = localStorage.getItem("wb_token") || "";
    const res = await fetch(path, {
      ...opts,
      headers: {
        "Content-Type": "application/json",
        ...(tk ? { Authorization: "Bearer " + tk } : {}),
        ...(opts.headers || {}),
      },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg =
        (data && data.detail && (data.detail.message || data.detail)) ||
        data.message ||
        "请求失败 " + res.status;
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return data;
  }

  function mdToHtml(md) {
    const lines = String(md || "").split("\n");
    const out = [];
    let inTable = false;
    let tableRows = [];
    const flushTable = () => {
      if (!inTable || !tableRows.length) return;
      const head = tableRows[0];
      const body = tableRows.slice(1).filter((r) => !r.every((c) => /^[-:\s]+$/.test(c)));
      out.push(
        `<div class="admin-table-wrap" style="margin:8px 0"><table class="admin-table"><thead><tr>${head
          .map((c) => `<th>${esc(c)}</th>`)
          .join("")}</tr></thead><tbody>${body
          .map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`)
          .join("")}</tbody></table></div>`
      );
      inTable = false;
      tableRows = [];
    };
    for (const raw of lines) {
      const t = raw.trim();
      if (t.startsWith("|") && t.endsWith("|")) {
        inTable = true;
        tableRows.push(
          t
            .slice(1, -1)
            .split("|")
            .map((c) => c.trim())
        );
        continue;
      }
      flushTable();
      if (!t) continue;
      if (t.startsWith("### ")) out.push(`<h4 style="margin:12px 0 4px;color:#8E234D">${esc(t.slice(4))}</h4>`);
      else if (t.startsWith("## ")) out.push(`<h3 style="margin:14px 0 6px">${esc(t.slice(3))}</h3>`);
      else if (t.startsWith("# ")) out.push(`<h3 style="margin:14px 0 6px;color:#C23B6D">${esc(t.slice(2))}</h3>`);
      else if (t.startsWith("> ")) out.push(`<div class="warn" style="margin:8px 0"><div class="msg-body">${esc(t.slice(2))}</div></div>`);
      else if (t.startsWith("- ") || t.startsWith("* ")) {
        out.push(`<div style="margin:3px 0 3px 10px">• ${esc(t.slice(2)).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")}</div>`);
      } else {
        out.push(`<p style="margin:6px 0;line-height:1.7">${esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")}</p>`);
      }
    }
    flushTable();
    return out.join("") || "<span class='muted'>暂无内容</span>";
  }

  // =========================================================================
  // 1. 抖音商品直链二维码核价弹窗（0 依赖本地 SVG 编码）
  // =========================================================================
  function openQrModal(url, title) {
    const modal = $("qrModal");
    const box = $("qrSvgBox");
    const ttl = $("qrModalTitle");
    const link = $("qrDirectLink");
    if (!modal || !box || !url) return;
    if (ttl) ttl.textContent = title ? `扫码核价 · ${String(title).slice(0, 26)}` : "抖音扫码核实实时券后价";
    if (link) link.href = url;
    try {
      if (window.WorkbenchProductQR && typeof window.WorkbenchProductQR.svg === "function") {
        box.innerHTML = window.WorkbenchProductQR.svg(url);
      } else {
        box.innerHTML = `<div class="muted">二维码组件加载中，请点击下方链接直接打开。</div>`;
      }
    } catch (e) {
      box.innerHTML = `<div class="err">${esc(e.message || "链接无法生成二维码")}</div>`;
    }
    modal.style.display = "flex";
  }
  window.__WB_OPEN_QR__ = openQrModal;

  if ($("qrCloseBtn")) $("qrCloseBtn").onclick = () => { if ($("qrModal")) $("qrModal").style.display = "none"; };
  if ($("qrModal")) {
    $("qrModal").addEventListener("click", (e) => {
      if (e.target === $("qrModal")) $("qrModal").style.display = "none";
    });
  }

  // =========================================================================
  // 2. 独创①：双擎无刷新工作舱切换（智选全案舱 ⇄ 三榜雷达·拆解舱 ⇄ 省分指南）
  // =========================================================================
  let activeEngine = "create";

  function switchEngine(mode) {
    if (mode === "guide") {
      openGuideDrawer();
      return;
    }
    activeEngine = mode === "radar" ? "radar" : "create";
    const wb = $("workbench");
    const stepper = $("stageStepper");
    const radar = $("radarWorkspace");
    const sw = $("studioEngineSwitch");
    if (sw) {
      sw.querySelectorAll("[data-engine]").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.engine === activeEngine);
      });
    }
    if (activeEngine === "radar") {
      if (wb) wb.style.display = "none";
      if (stepper) stepper.style.display = "none";
      if (radar) radar.style.display = "block";
    } else {
      if (radar) radar.style.display = "none";
      if (wb) wb.style.display = "block";
      if (stepper) stepper.style.display = "flex";
    }
  }

  if ($("studioEngineSwitch")) {
    $("studioEngineSwitch").querySelectorAll("[data-engine]").forEach((btn) => {
      btn.onclick = () => switchEngine(btn.dataset.engine);
    });
  }

  // =========================================================================
  // 3. 独创③：达人专属人设声纹记忆舱（按登录账号独立持久化）
  // =========================================================================
  const ARCH_LABELS = {
    default: "专业美妆顾问",
    ingredient: "成分配方实测派",
    bestie: "闺蜜唠嗑种草派",
    commuter: "早八极简干货派",
    counter: "犀利专柜避雷派",
  };
  let currentPersona = { archetype: "default", skin_type: "", catchphrase: "", taboo_scene: "" };

  function syncPersonaUI() {
    const label = ARCH_LABELS[currentPersona.archetype] || ARCH_LABELS.default;
    const badge = $("personaCurrentBadge");
    if (badge) {
      const extra = currentPersona.skin_type ? ` · ${currentPersona.skin_type}` : "";
      badge.textContent = `声纹：${label}${extra}`;
    }
    const row = $("personaArchetypeRow");
    if (row) {
      row.querySelectorAll("[data-arch]").forEach((btn) => {
        btn.classList.toggle("is-on", btn.dataset.arch === currentPersona.archetype);
      });
    }
    if ($("personaSkinInput")) $("personaSkinInput").value = currentPersona.skin_type || "";
    if ($("personaCatchInput")) $("personaCatchInput").value = currentPersona.catchphrase || "";
    if ($("personaTabooInput")) $("personaTabooInput").value = currentPersona.taboo_scene || "";
  }

  async function loadPersona() {
    try {
      const data = await studioApi("/api/persona");
      if (data && typeof data === "object") {
        currentPersona = {
          archetype: data.archetype || "default",
          skin_type: data.skin_type || "",
          catchphrase: data.catchphrase || "",
          taboo_scene: data.taboo_scene || "",
        };
        syncPersonaUI();
      }
    } catch (_e) {
      // 未改初始密码或离线时静默保持默认
    }
  }

  if ($("personaToggleBtn")) {
    $("personaToggleBtn").onclick = () => {
      const p = $("personaStudioPanel");
      if (!p) return;
      p.style.display = p.style.display === "none" ? "block" : "none";
    };
  }
  if ($("personaArchetypeRow")) {
    $("personaArchetypeRow").querySelectorAll("[data-arch]").forEach((btn) => {
      btn.onclick = () => {
        currentPersona.archetype = btn.dataset.arch;
        syncPersonaUI();
      };
    });
  }
  if ($("personaSaveBtn")) {
    $("personaSaveBtn").onclick = async () => {
      const msg = $("personaSaveMsg");
      currentPersona.skin_type = $("personaSkinInput") ? $("personaSkinInput").value.trim() : "";
      currentPersona.catchphrase = $("personaCatchInput") ? $("personaCatchInput").value.trim() : "";
      currentPersona.taboo_scene = $("personaTabooInput") ? $("personaTabooInput").value.trim() : "";
      try {
        await studioApi("/api/persona", {
          method: "PUT",
          body: JSON.stringify(currentPersona),
        });
        syncPersonaUI();
        if (msg) msg.textContent = "✓ 已保存为当前账号专属人设声纹，后续选品对话与58s口播脚本将自动贴合该语感（0积分）。";
      } catch (e) {
        if (msg) msg.textContent = "保存失败：" + e.message;
      }
    };
  }

  // =========================================================================
  // 4. 三榜雷达·爆款拆解与达人研判舱（对接 /api/toolbox/*）
  // =========================================================================
  function switchRadarSubTab(tab) {
    const tabs = $("radarSubTabs");
    if (tabs) {
      tabs.querySelectorAll("[data-rtab]").forEach((b) => {
        b.classList.toggle("is-on", b.dataset.rtab === tab);
      });
    }
    ["videos", "products", "authors", "lab"].forEach((k) => {
      const p = $("radarPane-" + k);
      if (p) p.style.display = k === tab ? "block" : "none";
    });
  }

  if ($("radarSubTabs")) {
    $("radarSubTabs").querySelectorAll("[data-rtab]").forEach((b) => {
      b.onclick = () => switchRadarSubTab(b.dataset.rtab);
    });
  }

  function cacheBadgeHtml(hit) {
    return hit
      ? `<span class="badge ok">命中本地缓存 · 0 积分</span>`
      : `<span class="badge info">实时拉取 · 已落盘缓存</span>`;
  }

  // 4.1 爆款视频榜
  async function searchRadarVideos() {
    const grid = $("rvGrid");
    const meta = $("rvMeta");
    const btn = $("rvSearchBtn");
    if (!grid) return;
    if (btn) btn.disabled = true;
    grid.innerHTML = `<div class="muted">正在检索蝉妈妈爆款视频库…</div>`;
    try {
      const data = await studioApi("/api/toolbox/search/videos", {
        method: "POST",
        body: JSON.stringify({
          source: $("rvSource") ? $("rvSource").value : "commerce",
          days: Number($("rvDays") ? $("rvDays").value : 7),
          keyword: $("rvKeyword") ? $("rvKeyword").value.trim() : "",
          category: "美妆",
          page: 1,
          page_size: 12,
        }),
      });
      const items = data.items || [];
      if (meta) {
        meta.innerHTML = `${cacheBadgeHtml(data.cache_hit)} · 当前共展示 <b>${items.length}</b> 条美妆视频样本`;
      }
      if (!items.length) {
        grid.innerHTML = `<div class="glass-l2" style="padding:18px">未检索到匹配视频，建议换更宽泛的美妆品类词（如：防晒、气垫、精华、面膜）再试。</div>`;
        return;
      }
      grid.innerHTML = items
        .map((v) => {
          const link = v.video_url || (v.aweme_id ? `https://www.douyin.com/video/${encodeURIComponent(v.aweme_id)}` : "");
          return `<article class="radar-item-card">
            <div class="radar-item-top">
              ${v.cover_url ? `<img src="${esc(v.cover_url)}" alt="" class="radar-thumb" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.display='none'">` : ""}
              <div style="flex:1;min-width:0">
                <div class="radar-title">${esc(v.title || "未命名带货短视频")}</div>
                <div class="subtle">达人：${esc(v.author_name || "未知")} ${v.duration ? `· 时长 ${esc(v.duration)}s` : ""}</div>
                <div class="radar-metrics">
                  ${v.sales_text ? `<span>销量 <b>${esc(v.sales_text)}</b></span>` : ""}
                  ${v.gmv_text ? `<span>销额 <b>${esc(v.gmv_text)}</b></span>` : ""}
                  ${v.digg_count ? `<span>点赞 <b>${esc(v.digg_count)}</b></span>` : ""}
                </div>
                ${v.product_title ? `<div class="subtle" style="margin-top:4px">关联商品：${esc(v.product_title)}</div>` : ""}
              </div>
            </div>
            <div class="radar-actions">
              <button type="button" class="btn small" data-lab-video="${esc(link || v.aweme_id || v.video_id)}" data-lab-aweme="${esc(v.aweme_id || "")}">🎬 深度拉片/仿写</button>
              ${link ? `<button type="button" class="btn ghost small" data-import-video="${esc(link)}" data-import-vtitle="${esc(v.product_title || v.title || "")}">✨ 带入全案舱作对标</button>` : ""}
              ${link ? `<a class="btn ghost small" href="${esc(link)}" target="_blank" rel="noopener noreferrer">原视频</a>` : ""}
            </div>
          </article>`;
        })
        .join("");

      grid.querySelectorAll("[data-lab-video]").forEach((b) => {
        b.onclick = () => {
          const val = b.dataset.labVideo;
          if ($("rlVideoInput")) $("rlVideoInput").value = val;
          switchRadarSubTab("lab");
          runLabStoryboard(b.dataset.labAweme || "");
        };
      });
      grid.querySelectorAll("[data-import-video]").forEach((b) => {
        b.onclick = () => {
          const br = bridge();
          if (br) {
            switchEngine("create");
            br.importFromRadar({
              video_url: b.dataset.importVideo,
              criteria: b.dataset.importVtitle ? `参考爆款视频手法，选品方向：${b.dataset.importVtitle.slice(0, 36)}` : "",
              chatNote: `已从「三榜雷达·爆款视频榜」带入对标视频链接与选题线索！您可继续补充价格或佣金要求，核对右侧无误后点「生成内容」。`,
            });
          }
        };
      });
    } catch (e) {
      grid.innerHTML = `<div class="err"><div class="msg-body">${esc(e.message)}</div></div>`;
    } finally {
      if (btn) btn.disabled = false;
    }
  }
  if ($("rvSearchBtn")) $("rvSearchBtn").onclick = searchRadarVideos;

  // 4.2 爆款商品榜
  async function searchRadarProducts() {
    const grid = $("rpGrid");
    const meta = $("rpMeta");
    const btn = $("rpSearchBtn");
    if (!grid) return;
    if (btn) btn.disabled = true;
    grid.innerHTML = `<div class="muted">正在检索蝉妈妈高佣美妆商品库…</div>`;
    try {
      const pMin = $("rpPriceMin") && $("rpPriceMin").value.trim() ? Number($("rpPriceMin").value) : null;
      const pMax = $("rpPriceMax") && $("rpPriceMax").value.trim() ? Number($("rpPriceMax").value) : null;
      const mComm = $("rpMinComm") && $("rpMinComm").value.trim() ? Number($("rpMinComm").value) : null;
      const kw = $("rpKeyword") ? $("rpKeyword").value.trim() : "";
      const data = await studioApi("/api/toolbox/search/products", {
        method: "POST",
        body: JSON.stringify({
          days: Number($("rpDays") ? $("rpDays").value : 7),
          keyword: kw,
          category: "美妆",
          price_min: pMin,
          price_max: pMax,
          min_commission: mComm,
          page: 1,
          page_size: 12,
        }),
      });
      const items = data.items || [];
      if (meta) {
        meta.innerHTML = `${cacheBadgeHtml(data.cache_hit)} · 当前共展示 <b>${items.length}</b> 款高潜美妆商品`;
      }
      if (!items.length) {
        grid.innerHTML = `<div class="glass-l2" style="padding:18px">未找到符合该价格/佣金区间的商品，建议适当放宽价格或佣金下限重试。</div>`;
        return;
      }
      grid.innerHTML = items
        .map((p) => {
          return `<article class="radar-item-card">
            <div class="radar-item-top">
              ${p.cover_url ? `<img src="${esc(p.cover_url)}" alt="" class="radar-thumb is-square" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.display='none'">` : ""}
              <div style="flex:1;min-width:0">
                <div class="radar-title">${esc(p.title || "未命名商品")}</div>
                <div class="subtle">${esc(p.shop_name || "店铺未披露")}</div>
                <div class="radar-metrics">
                  <span>到手价 <b>${p.price_display ? "¥" + esc(p.price_display) : "待扫码核对"}</b></span>
                  <span>公开佣金 <b>${p.commission_rate != null ? esc(p.commission_rate) + (String(p.commission_rate).includes("%") ? "" : "%") : "待核"}</b></span>
                  ${p.chanxuan_commission ? `<span style="color:#C23B6D">蝉选高佣 <b>${esc(p.chanxuan_commission)}</b></span>` : ""}
                </div>
                <div class="subtle" style="margin-top:4px">周期销量：${esc(p.sales_window || p.sales_7d || "—")} · 周期销额：${esc(p.gmv_window || p.gmv_7d || "—")}</div>
              </div>
            </div>
            <div class="radar-actions">
              <button type="button" class="btn small" data-import-prod="${esc(p.title || "")}" data-import-price="${esc(p.price_display || "")}" data-import-comm="${esc(p.commission_num || "")}">✨ 带入全案舱生成脚本</button>
              ${p.product_url ? `<button type="button" class="btn ghost small" data-pqr-url="${esc(p.product_url)}" data-pqr-title="${esc(p.title || "")}">抖音扫码核价</button>` : ""}
              ${p.product_url ? `<a class="btn ghost small" href="${esc(p.product_url)}" target="_blank" rel="noopener noreferrer">详情页</a>` : ""}
            </div>
          </article>`;
        })
        .join("");

      grid.querySelectorAll("[data-pqr-url]").forEach((b) => {
        b.onclick = () => openQrModal(b.dataset.pqrUrl, b.dataset.pqrTitle);
      });
      grid.querySelectorAll("[data-import-prod]").forEach((b) => {
        b.onclick = () => {
          const br = bridge();
          if (!br) return;
          const title = b.dataset.importProd || "";
          const pr = parseFloat(b.dataset.importPrice || "");
          const priceRange = Number.isFinite(pr) && pr > 0 ? `${Math.max(1, Math.floor(pr * 0.7))}-${Math.ceil(pr * 1.35)}元` : "";
          switchEngine("create");
          br.importFromRadar({
            criteria: title,
            sub_category: kw || "",
            price_range: priceRange,
            min_commission: b.dataset.importComm ? Math.max(10, Math.floor(Number(b.dataset.importComm))) : "",
            chatNote: `已从「三榜雷达·爆款商品榜」锁定目标货盘线索：**${title}**！右侧条件已自动对齐，点击「生成内容」即可进入定品与全案创作。`,
          });
        };
      });
    } catch (e) {
      grid.innerHTML = `<div class="err"><div class="msg-body">${esc(e.message)}</div></div>`;
    } finally {
      if (btn) btn.disabled = false;
    }
  }
  if ($("rpSearchBtn")) $("rpSearchBtn").onclick = searchRadarProducts;

  // 4.3 对标达人榜 + AI 5 维操盘手报告 + 达人带货抽屉
  async function searchRadarAuthors() {
    const grid = $("raGrid");
    const meta = $("raMeta");
    const btn = $("raSearchBtn");
    if (!grid) return;
    if (btn) btn.disabled = true;
    grid.innerHTML = `<div class="muted">正在检索美妆对标达人库…</div>`;
    try {
      const data = await studioApi("/api/toolbox/authors/search", {
        method: "POST",
        body: JSON.stringify({
          category_id: $("raCategory") ? $("raCategory").value : "8",
          followers: $("raFollowers") ? $("raFollowers").value : "10k_100k",
          method: $("raMethod") ? $("raMethod").value : "video",
          keyword: $("raKeyword") ? $("raKeyword").value.trim() : "",
          account_type: "creator",
          sort: "gmv",
          page: 1,
        }),
      });
      const items = data.items || [];
      if (meta) {
        meta.innerHTML = `${cacheBadgeHtml(data.cache_hit)} · 共检索到 <b>${items.length}</b> 位对标美妆达人（优先推荐中小粉高转化可复制账号）`;
      }
      if (!items.length) {
        grid.innerHTML = `<div class="glass-l2" style="padding:18px">未找到匹配的达人账号，可尝试切换粉丝量级或清空昵称关键词重试。</div>`;
        return;
      }
      grid.innerHTML = items
        .map((a) => {
          return `<article class="radar-item-card">
            <div class="radar-item-top">
              ${a.avatar_url ? `<img src="${esc(a.avatar_url)}" alt="" class="radar-avatar" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.display='none'">` : ""}
              <div style="flex:1;min-width:0">
                <div class="radar-title">${esc(a.nickname || "达人")} ${a.douyin_id ? `<span class="subtle">(@${esc(a.douyin_id)})</span>` : ""}</div>
                <div class="subtle">主带类目：${esc(a.category || "美妆")} ${a.method ? `· 方式：${esc(a.method)}` : ""}</div>
                <div class="radar-metrics">
                  <span>粉丝 <b>${esc(a.followers_text || "—")}</b></span>
                  <span>30天销额 <b>${esc(a.gmv_text || "—")}</b></span>
                  <span>30天销量 <b>${esc(a.sales_text || "—")}</b></span>
                </div>
              </div>
            </div>
            <div class="radar-actions">
              <button type="button" class="btn small" data-analyze-author="${esc(a.author_id)}" data-analyze-name="${esc(a.nickname || "")}">📊 AI 操盘手深度研判</button>
              <button type="button" class="btn ghost small" data-author-prods="${esc(a.author_id)}" data-analyze-name="${esc(a.nickname || "")}">TA的带货品</button>
              <button type="button" class="btn ghost small" data-author-vids="${esc(a.author_id)}" data-analyze-name="${esc(a.nickname || "")}">TA的爆款视频</button>
            </div>
          </article>`;
        })
        .join("");

      grid.querySelectorAll("[data-analyze-author]").forEach((b) => {
        b.onclick = () => analyzeRadarAuthor(b.dataset.analyzeAuthor, b.dataset.analyzeName);
      });
      grid.querySelectorAll("[data-author-prods]").forEach((b) => {
        b.onclick = () => loadAuthorActivity(b.dataset.authorProds, b.dataset.analyzeName, "products");
      });
      grid.querySelectorAll("[data-author-vids]").forEach((b) => {
        b.onclick = () => loadAuthorActivity(b.dataset.authorVids, b.dataset.analyzeName, "videos");
      });
    } catch (e) {
      grid.innerHTML = `<div class="err"><div class="msg-body">${esc(e.message)}</div></div>`;
    } finally {
      if (btn) btn.disabled = false;
    }
  }
  if ($("raSearchBtn")) $("raSearchBtn").onclick = searchRadarAuthors;

  async function analyzeRadarAuthor(authorId, nickname) {
    const drawer = $("raAnalysisDrawer");
    if (!drawer || !authorId) return;
    drawer.style.display = "block";
    drawer.innerHTML = `<div class="muted">正在聚合 5 大维度数据并生成「${esc(nickname || authorId)}」的操盘手研判报告（已拉过的维度自动 0 积分复用）…</div>`;
    drawer.scrollIntoView({ behavior: "smooth", block: "nearest" });
    try {
      const res = await studioApi("/api/toolbox/authors/analyze", {
        method: "POST",
        body: JSON.stringify({ author_id: authorId, nickname: nickname || "", days: 30, purpose: "learn" }),
      });
      drawer.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px">
          <div>
            <strong>📊 达人 5 维操盘手深度研判 · ${esc(nickname || authorId)}</strong>
            <span style="margin-left:8px">${cacheBadgeHtml(res.estimated_cost === 0)}</span>
          </div>
          <button type="button" class="btn ghost small" onclick="document.getElementById('raAnalysisDrawer').style.display='none'">收起报告</button>
        </div>
        <div class="md">${mdToHtml(res.rendered || "")}</div>`;
    } catch (e) {
      drawer.innerHTML = `<div class="err"><div class="msg-body">达人研判生成失败：${esc(e.message)}</div></div>`;
    }
  }

  async function loadAuthorActivity(authorId, nickname, kind) {
    const drawer = $("raAnalysisDrawer");
    if (!drawer || !authorId) return;
    drawer.style.display = "block";
    const label = kind === "products" ? "近 30 天主带高销商品" : "近 30 天带货爆款视频";
    drawer.innerHTML = `<div class="muted">正在读取「${esc(nickname || authorId)}」的${label}…</div>`;
    drawer.scrollIntoView({ behavior: "smooth", block: "nearest" });
    try {
      const res = await studioApi(`/api/toolbox/author/${encodeURIComponent(authorId)}/${kind}?days=30&page=1`);
      const items = res.items || [];
      if (!items.length) {
        drawer.innerHTML = `<div class="muted">「${esc(nickname)}」近 30 天暂无公开${label}记录。</div>`;
        return;
      }
      const listHtml =
        kind === "products"
          ? items
              .slice(0, 10)
              .map(
                (p) => `<div class="radar-mini-row">
                  <div><b>${esc(p.title || "商品")}</b> · 到手价 ${p.price_display ? "¥" + esc(p.price_display) : "待核"} · 佣金 ${esc(p.commission_rate ?? "—")}% · 销额 ${esc(p.gmv_window || "—")}</div>
                  <button type="button" class="btn ghost small" data-import-aprod="${esc(p.title || "")}">带入全案舱 →</button>
                </div>`
              )
              .join("")
          : items
              .slice(0, 10)
              .map((v) => {
                const link = v.video_url || (v.aweme_id ? `https://www.douyin.com/video/${encodeURIComponent(v.aweme_id)}` : "");
                return `<div class="radar-mini-row">
                  <div><b>${esc(v.title || "带货视频")}</b> · 销量 ${esc(v.sales_text || "—")} · 点赞 ${esc(v.digg_count || "—")}</div>
                  <div class="row" style="gap:6px">
                    ${link ? `<button type="button" class="btn ghost small" data-jump-lab="${esc(link)}">深度拉片</button>` : ""}
                  </div>
                </div>`;
              })
              .join("");

      drawer.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
          <div><strong>${esc(nickname || authorId)} · ${label}</strong> <span style="margin-left:8px">${cacheBadgeHtml(res.cache_hit)}</span></div>
          <button type="button" class="btn ghost small" onclick="document.getElementById('raAnalysisDrawer').style.display='none'">收起</button>
        </div>
        <div>${listHtml}</div>`;

      drawer.querySelectorAll("[data-import-aprod]").forEach((b) => {
        b.onclick = () => {
          const br = bridge();
          if (br) {
            switchEngine("create");
            br.importFromRadar({
              criteria: b.dataset.importAprod,
              chatNote: `已从对标达人「${nickname}」货盘带入商品：**${b.dataset.importAprod}**！核对右侧条件后点「生成内容」即可。`,
            });
          }
        };
      });
      drawer.querySelectorAll("[data-jump-lab]").forEach((b) => {
        b.onclick = () => {
          if ($("rlVideoInput")) $("rlVideoInput").value = b.dataset.jumpLab;
          switchRadarSubTab("lab");
          runLabStoryboard("");
        };
      });
    } catch (e) {
      drawer.innerHTML = `<div class="err"><div class="msg-body">${esc(e.message)}</div></div>`;
    }
  }

  // 4.4 单视频深度拉片（分镜口播 + AI 逐镜画面拆解 + 强制换品合规仿写）
  let currentLabTranscript = "";
  let currentLabAwemeId = "";
  let currentLabVideoUrl = "";

  function parseVideoRef(raw) {
    const t = String(raw || "").trim();
    if (!t) return {};
    const urlMatch = t.match(/https?:\/\/[^\s]+/i);
    if (urlMatch) {
      const u = urlMatch[0];
      const idMatch = u.match(/\/video\/(\d{15,25})/);
      return { video_url: u, aweme_id: idMatch ? idMatch[1] : null };
    }
    if (/^\d{15,25}$/.test(t)) {
      return { aweme_id: t, video_url: `https://www.douyin.com/video/${t}` };
    }
    return { video_id: t };
  }

  async function runLabStoryboard(awemeHint) {
    const inp = $("rlVideoInput") ? $("rlVideoInput").value : "";
    const ref = parseVideoRef(inp);
    if (awemeHint && !ref.aweme_id) ref.aweme_id = awemeHint;
    const box = $("rlStoryboardBox");
    const msg = $("rlStatusMsg");
    const importBtn = $("rlImportVideoToCreateBtn");
    if (!box) return;
    if (!ref.video_url && !ref.aweme_id && !ref.video_id) {
      if (msg) msg.innerHTML = `<div class="warn"><div class="msg-body">请先粘贴有效的抖音视频链接或视频 ID。</div></div>`;
      return;
    }
    if (msg) msg.innerHTML = "";
    box.innerHTML = `<div class="muted">正在提取视频分镜时间轴与完整口播台词（首次提取后缓存 7 天）…</div>`;
    try {
      const res = await studioApi("/api/toolbox/video/storyboard", {
        method: "POST",
        body: JSON.stringify(ref),
      });
      currentLabTranscript = res.full_transcript || "";
      currentLabAwemeId = res.aweme_id || ref.aweme_id || "";
      currentLabVideoUrl = ref.video_url || res.mp4_url || "";
      if (importBtn) {
        importBtn.style.display = currentLabVideoUrl ? "" : "none";
        importBtn.onclick = () => {
          const br = bridge();
          if (br && currentLabVideoUrl) {
            switchEngine("create");
            br.importFromRadar({
              video_url: currentLabVideoUrl,
              chatNote: "已将刚才深度拉片的爆款视频设为本轮全案对标样本！请选择或输入您的目标带货商品后点击「生成内容」。",
            });
          }
        };
      }
      const segs = res.segments || [];
      box.innerHTML = `
        <div style="margin-bottom:8px">${cacheBadgeHtml(res.cache_hit)} ${res.duration ? `<span class="subtle">· 总时长 ${esc(res.duration)}s</span>` : ""}</div>
        ${
          currentLabTranscript
            ? `<div style="padding:10px 12px;border-radius:10px;background:rgba(255,255,255,.76);border:1px solid rgba(194,59,109,.2);margin-bottom:10px;font-size:13px;line-height:1.7"><b>完整纯口播稿：</b><br>${esc(currentLabTranscript)}</div>`
            : ""
        }
        <div style="max-height:290px;overflow-y:auto">
          ${segs
            .map(
              (s, i) =>
                `<div style="padding:6px 0;border-bottom:1px dashed rgba(142,123,181,.18);font-size:12.5px">
                  <b style="color:#C23B6D">镜${i + 1} (${esc(s.st)}–${esc(s.ed)})</b>：${esc(s.voice || "（纯画面无口播）")}
                </div>`
            )
            .join("")}
        </div>`;
    } catch (e) {
      box.innerHTML = `<div class="err"><div class="msg-body">${esc(e.message)}</div></div>`;
    }
  }
  if ($("rlStoryboardBtn")) $("rlStoryboardBtn").onclick = () => runLabStoryboard("");

  async function runLabUnderstanding() {
    const inp = $("rlVideoInput") ? $("rlVideoInput").value : "";
    const ref = parseVideoRef(inp);
    if (currentLabAwemeId && !ref.aweme_id) ref.aweme_id = currentLabAwemeId;
    const box = $("rlUnderstandingBox");
    if (!box) return;
    if (!ref.video_url && !ref.aweme_id && !ref.video_id) {
      box.innerHTML = `<div class="warn"><div class="msg-body">请先输入抖音视频链接。</div></div>`;
      return;
    }
    box.innerHTML = `<div class="muted">正在提交 AI 逐镜画面拆解任务（约需 15–45 秒，请稍候）…</div>`;
    try {
      let res = await studioApi("/api/toolbox/video/understanding", {
        method: "POST",
        body: JSON.stringify(ref),
      });
      let tries = 0;
      while (res && res.status === "running" && res.task_id && tries < 40) {
        await new Promise((r) => setTimeout(r, 3000));
        tries++;
        box.innerHTML = `<div class="muted">AI 正在逐帧观看画面拆解景别、动作与花字（已等待 ${tries * 3} 秒）…</div>`;
        res = await studioApi(`/api/toolbox/video/understanding/${encodeURIComponent(res.task_id)}`);
      }
      if (res && res.status === "succeeded" && res.result) {
        box.innerHTML = `<div style="margin-bottom:8px">${cacheBadgeHtml(res.cache_hit)}</div><div style="max-height:360px;overflow-y:auto">${mdToHtml(res.result)}</div>`;
      } else {
        box.innerHTML = `<div class="warn"><div class="msg-body">${esc((res && res.error) || "画面拆解仍在排队，请稍后再点一次即可直接读取缓存结果。")}</div></div>`;
      }
    } catch (e) {
      box.innerHTML = `<div class="err"><div class="msg-body">${esc(e.message)}</div></div>`;
    }
  }
  if ($("rlUnderstandBtn")) $("rlUnderstandBtn").onclick = runLabUnderstanding;

  async function runLabRewrite() {
    const outBox = $("rlRewriteBox");
    const copyBtn = $("rlCopyRewriteBtn");
    const btn = $("rlRewriteBtn");
    if (!outBox) return;
    const target = $("rlTargetProduct") ? $("rlTargetProduct").value.trim() : "";
    const ptsRaw = $("rlSellingPoints") ? $("rlSellingPoints").value.trim() : "";
    const pts = ptsRaw ? ptsRaw.split(/[,，；;]/).map((s) => s.trim()).filter(Boolean) : [];
    if (!currentLabAwemeId && !currentLabTranscript) {
      outBox.innerHTML = `<div class="warn"><div class="msg-body">请先点击上方「① 提取分镜与口播台词」，再执行换品合规仿写。</div></div>`;
      return;
    }
    if (btn) btn.disabled = true;
    outBox.innerHTML = `<div class="muted">正在剥离原视频商品名/色号并按您的专属人设声纹重构合规新脚本（0 蝉妈妈积分）…</div>`;
    try {
      const styleLabel = ARCH_LABELS[currentPersona.archetype] || "";
      const res = await studioApi("/api/toolbox/video/rewrite", {
        method: "POST",
        body: JSON.stringify({
          aweme_id: currentLabAwemeId || null,
          source_text: currentLabTranscript || null,
          target_product: target || null,
          selling_points: pts,
          style: [styleLabel, currentPersona.skin_type, currentPersona.catchphrase].filter(Boolean).join(" · ") || null,
        }),
      });
      const hits = Array.isArray(res.compliance_hits) ? res.compliance_hits : [];
      const hitBanner = hits.length
        ? `<div class="warn" style="margin-bottom:8px"><div class="msg-body">⚠️ 违禁词库提醒：检出 ${hits.length} 处敏感表达（${hits.map((h) => esc(h.matched || h.word || "")).join("、")}），拍前请按替代词柔化为体感描述。</div></div>`
        : `<div class="okmsg" style="margin-bottom:8px"><div class="msg-body">✓ 已通过本机美妆违禁词库筛查，无原商品词残留（0 蝉妈妈积分）。</div></div>`;
      outBox.innerHTML = `${hitBanner}<pre style="white-space:pre-wrap;background:rgba(255,255,255,.84);padding:14px;border-radius:12px;border:1px solid rgba(142,123,181,.22);font-family:inherit;font-size:13.5px;line-height:1.75;margin:0">${esc(res.script || "")}</pre>`;
      if (copyBtn) {
        copyBtn.style.display = "";
        copyBtn.onclick = () => {
          navigator.clipboard.writeText(res.script || "");
          copyBtn.textContent = "✓ 已复制";
          setTimeout(() => { copyBtn.textContent = "复制仿写稿"; }, 1600);
        };
      }
    } catch (e) {
      outBox.innerHTML = `<div class="err"><div class="msg-body">${esc(e.message)}</div></div>`;
    } finally {
      if (btn) btn.disabled = false;
    }
  }
  if ($("rlRewriteBtn")) $("rlRewriteBtn").onclick = runLabRewrite;

  // =========================================================================
  // 5. 独创②：全视口实拍滚屏提词器（Stage 4 一键提词，自动解析看板 5 段脚本）
  // =========================================================================
  let stpPlaying = false;
  let stpRaf = null;
  let stpLastTs = 0;
  let stpSegments = [];

  function extractBoardSegments() {
    const frame = $("boardFrame");
    const segs = [];
    if (frame) {
      try {
        const doc = frame.contentDocument;
        if (doc) {
          doc.querySelectorAll("#s3 .tseg").forEach((el) => {
            const label = (el.querySelector(".time") || {}).textContent || "";
            const title = (el.querySelector(".ttl") || {}).textContent || "";
            const toneEl = el.querySelector(".badge.accent");
            const tone = toneEl ? toneEl.textContent.replace(/^语气\s*·\s*/, "") : "";
            const line = (el.querySelector(".line-big") || {}).textContent || "";
            const minis = el.querySelectorAll(".mini .mv");
            const shot = minis[0] ? minis[0].textContent : "";
            if (line.trim()) {
              segs.push({ label: label.trim(), title: title.trim(), tone: tone.trim(), shot: shot.trim(), line: line.trim() });
            }
          });
        }
      } catch (_e) {
        // 跨域或未就绪时走兜底
      }
    }
    if (!segs.length) {
      const b = bridge();
      const run = b ? b.getCurrentRun() : null;
      const raw = (run && run.result && run.result.final_deliverable) || "";
      if (raw) {
        segs.push({ label: "0-58s", title: "完整口播稿", tone: "自然亲和", shot: "按执行看板逐镜演绎", line: raw.slice(0, 1800) });
      }
    }
    return segs;
  }

  function updateStudioTpHud() {
    const sc = $("studioTpScroll");
    if (!sc || !stpSegments.length) return;
    const cards = sc.querySelectorAll(".studio-tp-card");
    const eyeY = sc.scrollTop + sc.clientHeight * 0.36;
    let idx = 0;
    cards.forEach((c, i) => {
      if (c.offsetTop <= eyeY) idx = i;
    });
    cards.forEach((c, i) => c.classList.toggle("is-active", i === idx));
    const s = stpSegments[idx] || {};
    if ($("studioTpSegBadge")) $("studioTpSegBadge").textContent = `${s.label || "0-58s"}${s.title ? " · " + s.title : ""}`;
    if ($("studioTpShotCue")) {
      $("studioTpShotCue").textContent = `景别动作：${s.shot || "自然面对镜头展示质地与上脸细节"}${s.tone ? " ｜ 语气：" + s.tone : ""}`;
    }
  }

  function studioTpStep(ts) {
    const sc = $("studioTpScroll");
    if (!stpPlaying || !sc) return;
    if (!stpLastTs) stpLastTs = ts;
    const dt = Math.min(64, ts - stpLastTs);
    stpLastTs = ts;
    const spd = parseFloat($("studioTpSpeed") ? $("studioTpSpeed").value : "1") || 1;
    sc.scrollTop += (46 * spd * dt) / 1000;
    updateStudioTpHud();
    if (sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 4) {
      stpPlaying = false;
      if ($("studioTpPlayBtn")) $("studioTpPlayBtn").textContent = "▶ 重新滚屏 (Space)";
      return;
    }
    stpRaf = requestAnimationFrame(studioTpStep);
  }

  function toggleStudioTpPlay() {
    const ov = $("studioTpOverlay");
    const sc = $("studioTpScroll");
    if (!ov || ov.style.display === "none" || !sc) return;
    if (!stpPlaying && sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 8) {
      sc.scrollTop = 0;
    }
    stpPlaying = !stpPlaying;
    stpLastTs = 0;
    if ($("studioTpPlayBtn")) $("studioTpPlayBtn").textContent = stpPlaying ? "⏸ 暂停 (Space)" : "▶ 开始滚屏 (Space)";
    if (stpPlaying) stpRaf = requestAnimationFrame(studioTpStep);
    else if (stpRaf) cancelAnimationFrame(stpRaf);
  }

  function openStudioTeleprompter() {
    stpSegments = extractBoardSegments();
    const ov = $("studioTpOverlay");
    const sc = $("studioTpScroll");
    if (!ov || !sc) return;
    if (!stpSegments.length) {
      alert("看板脚本仍在加载中，请稍候 1 秒后再点提词器。");
      return;
    }
    sc.innerHTML = stpSegments
      .map(
        (s, i) => `<div class="studio-tp-card ${i === 0 ? "is-active" : ""}">
          <div class="studio-tp-meta"><b>${esc(s.label)}</b> <span>${esc(s.title)}</span> ${s.tone ? `<span>· 语气：${esc(s.tone)}</span>` : ""} ${s.shot ? `<span>· 景别：${esc(s.shot)}</span>` : ""}</div>
          <div class="studio-tp-line">${esc(s.line)}</div>
        </div>`
      )
      .join("");
    ov.style.display = "flex";
    sc.scrollTop = 0;
    stpPlaying = false;
    if ($("studioTpPlayBtn")) $("studioTpPlayBtn").textContent = "▶ 开始滚屏 (Space)";
    updateStudioTpHud();
  }

  function closeStudioTeleprompter() {
    stpPlaying = false;
    if (stpRaf) cancelAnimationFrame(stpRaf);
    if ($("studioTpOverlay")) $("studioTpOverlay").style.display = "none";
  }

  if ($("stage4TeleprompterBtn")) $("stage4TeleprompterBtn").onclick = openStudioTeleprompter;
  if ($("studioTpCloseBtn")) $("studioTpCloseBtn").onclick = closeStudioTeleprompter;
  if ($("studioTpPlayBtn")) $("studioTpPlayBtn").onclick = toggleStudioTpPlay;
  if ($("studioTpResetBtn")) {
    $("studioTpResetBtn").onclick = () => {
      if ($("studioTpScroll")) $("studioTpScroll").scrollTop = 0;
      updateStudioTpHud();
    };
  }
  if ($("studioTpMirrorBtn")) {
    $("studioTpMirrorBtn").onclick = () => {
      const sc = $("studioTpScroll");
      if (!sc) return;
      const mirrored = sc.classList.toggle("is-mirror");
      $("studioTpMirrorBtn").classList.toggle("is-on", mirrored);
    };
  }
  if ($("studioTpSpeed")) {
    $("studioTpSpeed").oninput = () => {
      if ($("studioTpSpeedVal")) $("studioTpSpeedVal").textContent = parseFloat($("studioTpSpeed").value).toFixed(1) + "x";
    };
  }
  if ($("studioTpSize")) {
    $("studioTpSize").oninput = () => {
      if ($("studioTpScroll")) $("studioTpScroll").style.setProperty("--stp-size", $("studioTpSize").value + "px");
    };
  }
  if ($("studioTpScroll")) $("studioTpScroll").addEventListener("scroll", updateStudioTpHud);
  window.addEventListener("keydown", (e) => {
    const ov = $("studioTpOverlay");
    if (!ov || ov.style.display === "none") return;
    if (e.code === "Space") {
      e.preventDefault();
      toggleStudioTpPlay();
    } else if (e.key === "Escape") {
      closeStudioTeleprompter();
    }
  });

  // =========================================================================
  // 6. 独创④：内置 3 分钟上手与 0 积分省钱红宝书抽屉
  // =========================================================================
  function renderGuideContent() {
    const box = $("guideBody");
    if (!box || box.dataset.rendered === "1") return;
    box.dataset.rendered = "1";
    box.innerHTML = `
      <div class="guide-sec">
        <h3>一、双舱怎么分工最顺手？</h3>
        <p class="subtle">工作台顶部提供无刷新双舱切换，切舱<b>绝不丢失正在填写的条件或生成进度</b>：</p>
        <div class="guide-card">
          <b>1. 智选全案舱（主流程）</b>：适合「边聊边定品 → 人工核对锁品 → 自动出 58s 合规口播 + 3 套剪辑方案 + 实拍提词器 + Pro 剪映工程包」。<br>
          <b>2. 三榜雷达·拆解舱（找灵感/拆对标）</b>：适合「刷爆款视频榜、爆款商品榜、1-10万粉高转化对标达人 5 维研判、粘贴任意抖音链接提台词并强制换品仿写」，看中后点<b>「带入全案舱」</b>一键衔接！
        </div>
      </div>

      <div class="guide-sec">
        <h3>二、5 种自然聊天姿势（聊天全程 0 蝉妈妈积分）</h3>
        <p class="subtle">点击任意示例可直接带入左侧顾问对话框体验：</p>
        <div class="guide-try-list">
          <button type="button" class="guide-try-item" data-try-chat="最近杭州秋冬换季，1-5万粉新手美妆号带护肤还是彩妆更容易出单？">
            <b>① 聊大盘与起号方向</b><span>「最近秋冬换季，新手美妆号带护肤还是彩妆更容易出单？」</span>
          </button>
          <button type="button" class="guide-try-item" data-try-chat="帮我找 100 元以内的敏感肌修护贴片面膜，佣金 25% 以上，短视频好拍质地">
            <b>② 明确门槛直接筛品</b><span>「帮我找 100 元以内的敏感肌修护贴片面膜，佣金 25% 以上」</span>
          </button>
          <button type="button" class="guide-try-item" data-try-chat="预算压到 79 以内，不要面膜了改看次抛精华">
            <b>③ 分屏后多轮补话改参</b><span>「预算压到 79 以内，不要面膜了改看次抛精华」（自动剔除旧词并高亮新卡片）</span>
          </button>
        </div>
      </div>

      <div class="guide-sec">
        <h3>三、0 积分省钱红宝书（1 主 + 6 子团队必看）</h3>
        <div class="admin-table-wrap">
          <table class="admin-table">
            <thead><tr><th>高频动作</th><th>蝉妈妈积分消耗</th><th>省分秘籍</th></tr></thead>
            <tbody>
              <tr><td>多轮顾问聊天 / 配置达人人设声纹</td><td><span class="badge ok">0 积分</span></td><td>随便聊，未点「生成内容」绝不触碰蝉妈妈网关</td></tr>
              <tr><td>打开「本地商品池」挑品 / 一键放宽重筛</td><td><span class="badge ok">0 积分</span></td><td>团队任一人拉过的货盘自动沉淀本地池，全员共享 0 分复筛</td></tr>
              <tr><td>勾选「复用本地缓存数据」改脚本</td><td><span class="badge ok">0 积分</span></td><td>换人设或重跑脚本时勾上，只跑大模型不扣取数积分</td></tr>
              <tr><td>局部改稿 / 实拍提词器 / 导出 Pro 剪映包</td><td><span class="badge ok">0 积分</span></td><td>全在本地与大模型完成，反复改稿导出均 0 积分</td></tr>
              <tr><td>单视频分镜转录（7 天内重复查看/换品仿写）</td><td><span class="badge ok">首次约2分 · 7天内0分</span></td><td>同一爆款视频全团队 7 天内反复仿写不同商品不重复扣分</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="guide-sec">
        <h3>四、蝉妈妈 + 蝉选双源互补与拍前核对</h3>
        <div class="guide-card">
          • <b>1 主 + 6 子独立 Key 隔离</b>：每位达人使用后台绑定的专属子账号 Key 独立计费，但共享本机商品池缓存。<br>
          • <b>蝉选 MCP 自动补齐券后价与双佣金</b>：管理员一次扫码授权蝉选后，系统自动为候选品补齐<b>实际到手价</b>与<b>公开佣金 vs 蝉选高佣</b>（0 蝉妈妈积分）。<br>
          • <b>拍前 1 秒抖音扫码</b>：在阶段 ② 候选卡点击「抖音扫码核价」，用手机抖音扫一扫即可核实实时直播/短视频闪购券与库存。
        </div>
      </div>

      <div class="guide-sec">
        <h3>五、剪映 Pro 导演版 4 步填空成片</h3>
        <div class="guide-card">
          1. 在阶段 ④ 点击<b>「剪映工程 ZIP 导出 → Pro 导演填空版」</b>下载并解压到桌面；<br>
          2. 双击文件夹内的<b>「一键导入本机剪映.bat」</b>（自动识别草稿目录，无需手拷文件夹）；<br>
          3. 打开剪映草稿：7 条轨道（-15.5dB 免版权铺底配乐、卡点音效、防遮挡花字、SRT 字幕）已全部铺好；对着主轨上的<b>分镜提词占位卡</b>右键 →<b>「替换素材」</b>换上您的实拍片段，占位提示自动消失；<br>
          4. 试听口播与配乐平衡后，直接导出 1080p 30fps 成片！
        </div>
      </div>`;

    box.querySelectorAll("[data-try-chat]").forEach((btn) => {
      btn.onclick = () => {
        closeGuideDrawer();
        switchEngine("create");
        const br = bridge();
        if (br) br.sendChatPrompt(btn.dataset.tryChat);
      };
    });
  }

  function openGuideDrawer() {
    renderGuideContent();
    if ($("guideBackdrop")) $("guideBackdrop").classList.add("is-open");
    if ($("guideDrawer")) $("guideDrawer").classList.add("is-open");
  }
  function closeGuideDrawer() {
    if ($("guideBackdrop")) $("guideBackdrop").classList.remove("is-open");
    if ($("guideDrawer")) $("guideDrawer").classList.remove("is-open");
  }
  if ($("guideCloseBtn")) $("guideCloseBtn").onclick = closeGuideDrawer;
  if ($("guideBackdrop")) $("guideBackdrop").onclick = closeGuideDrawer;

  // =========================================================================
  // 7. 全局测试反馈悬浮球（支持 Ctrl+V 粘贴截图自动 Canvas 压缩）
  // =========================================================================
  let fbScreenshotData = "";

  function compressImageFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const img = new Image();
        img.onload = () => {
          const maxSide = 1280;
          let { width, height } = img;
          if (width > maxSide || height > maxSide) {
            const ratio = Math.min(maxSide / width, maxSide / height);
            width = Math.round(width * ratio);
            height = Math.round(height * ratio);
          }
          const canvas = document.createElement("canvas");
          canvas.width = width;
          canvas.height = height;
          const ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, width, height);
          resolve(canvas.toDataURL("image/jpeg", 0.78));
        };
        img.onerror = () => reject(new Error("图片解码失败"));
        img.src = reader.result;
      };
      reader.onerror = () => reject(new Error("读取图片失败"));
      reader.readAsDataURL(file);
    });
  }

  function setFbPreview(dataUrl) {
    fbScreenshotData = dataUrl || "";
    const img = $("fbPreviewImg");
    const clr = $("fbClearImgBtn");
    const hint = $("fbPasteHint");
    if (img) {
      img.src = fbScreenshotData;
      img.style.display = fbScreenshotData ? "block" : "none";
    }
    if (clr) clr.style.display = fbScreenshotData ? "" : "none";
    if (hint) hint.textContent = fbScreenshotData ? "已附上截图（可重新 Ctrl+V 替换）" : "在此按 Ctrl+V 粘贴截图，或点击上传图片（可选）";
  }

  async function initFeedbackWidget() {
    const fab = $("feedbackFab");
    if (!fab) return;
    try {
      const cfg = await studioApi("/api/feedback/config");
      fab.style.display = cfg && cfg.enabled ? "inline-flex" : "none";
    } catch (_e) {
      fab.style.display = "none";
    }
  }

  if ($("feedbackFab")) {
    $("feedbackFab").onclick = () => {
      if ($("fbSubmitMsg")) $("fbSubmitMsg").innerHTML = "";
      if ($("feedbackModal")) $("feedbackModal").style.display = "flex";
    };
  }
  if ($("fbCloseBtn")) $("fbCloseBtn").onclick = () => { if ($("feedbackModal")) $("feedbackModal").style.display = "none"; };
  if ($("fbClearImgBtn")) $("fbClearImgBtn").onclick = () => setFbPreview("");
  if ($("fbPasteZone") && $("fbFileInput")) {
    $("fbPasteZone").onclick = () => $("fbFileInput").click();
    $("fbFileInput").onchange = async (e) => {
      const f = e.target.files && e.target.files[0];
      if (f) {
        try {
          setFbPreview(await compressImageFile(f));
        } catch (err) {
          alert(err.message);
        }
      }
    };
  }
  window.addEventListener("paste", async (e) => {
    const modal = $("feedbackModal");
    if (!modal || modal.style.display === "none") return;
    const items = (e.clipboardData && e.clipboardData.items) || [];
    for (const it of items) {
      if (it.type && it.type.startsWith("image/")) {
        const f = it.getAsFile();
        if (f) {
          e.preventDefault();
          try {
            setFbPreview(await compressImageFile(f));
          } catch (_err) {
            // ignore
          }
          break;
        }
      }
    }
  });

  if ($("fbSubmitBtn")) {
    $("fbSubmitBtn").onclick = async () => {
      const desc = $("fbDescInput") ? $("fbDescInput").value.trim() : "";
      const msg = $("fbSubmitMsg");
      if (!desc && !fbScreenshotData) {
        if (msg) msg.innerHTML = `<div class="warn"><div class="msg-body">请填写一句话描述或按 Ctrl+V 粘贴一张截图。</div></div>`;
        return;
      }
      const b = bridge();
      const stage = b ? b.getCurrentStage() : 1;
      const run = b ? b.getCurrentRun() : null;
      const mod = activeEngine === "radar" ? "三榜雷达·拆解舱" : `智选全案舱·阶段${stage}`;
      try {
        $("fbSubmitBtn").disabled = true;
        await studioApi("/api/feedback", {
          method: "POST",
          body: JSON.stringify({
            page_url: location.href,
            page_module: mod,
            description: desc,
            screenshot_data: fbScreenshotData,
            context_json: { engine: activeEngine, stage, run_id: run ? run.id : null },
          }),
        });
        if ($("fbDescInput")) $("fbDescInput").value = "";
        setFbPreview("");
        if (msg) msg.innerHTML = `<div class="okmsg"><div class="msg-body">✓ 感谢反馈！已保存至后台「用户反馈」列表。</div></div>`;
        setTimeout(() => {
          if ($("feedbackModal")) $("feedbackModal").style.display = "none";
        }, 1100);
      } catch (e) {
        if (msg) msg.innerHTML = `<div class="err"><div class="msg-body">${esc(e.message)}</div></div>`;
      } finally {
        $("fbSubmitBtn").disabled = false;
      }
    };
  }

  // =========================================================================
  // 8. 监听登录态切换事件（统一初始化顶栏双擎、达人声纹与反馈胶囊）
  // =========================================================================
  window.addEventListener("wb:auth", (ev) => {
    const loggedIn = Boolean(ev && ev.detail && ev.detail.loggedIn);
    const sw = $("studioEngineSwitch");
    const radar = $("radarWorkspace");
    const fab = $("feedbackFab");
    if (!loggedIn) {
      if (sw) sw.style.display = "none";
      if (radar) radar.style.display = "none";
      if (fab) fab.style.display = "none";
      closeGuideDrawer();
      closeStudioTeleprompter();
      return;
    }
    if (sw) sw.style.display = "inline-flex";
    loadPersona();
    initFeedbackWidget();
    if (location.pathname === "/toolbox") {
      switchEngine("radar");
    } else {
      switchEngine("create");
    }
  });
})();
