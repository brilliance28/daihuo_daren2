// 美妆带货智能体工作台 — 前端逻辑（无外部依赖）。
const $ = (id) => document.getElementById(id);
const TOKEN_KEY = "wb_token";
let token = localStorage.getItem(TOKEN_KEY) || "";
let currentRunId = null;
let currentRun = null;
let isAdmin = false;
let pollTimer = null;
let lastBody = null;
// 价格框里的值是不是系统按类目默认档填的：是则后端按类目重算，
// 用户手改后立即置 false，避免把“默认档”当成用户明确要求。
let priceIsDefault = false;
// 解析出的细分品类词（口红/面膜/防晒…），随表单回传，便于取数侧精确检索
let subCategory = "";

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...(opts.headers || {}),
    },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || ("请求失败 " + res.status));
    err.status = res.status;
    throw err;
  }
  return data;
}

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function mdLite(text) {
  // 极简 Markdown：## / ### 标题、**加粗**、换行成段
  const lines = String(text || "").split("\n");
  let html = "";
  for (const ln of lines) {
    const t = ln.trim();
    if (!t) continue;
    if (t.startsWith("### ")) html += "<h3>" + esc(t.slice(4)) + "</h3>";
    else if (t.startsWith("## ")) html += "<h2>" + esc(t.slice(3)) + "</h2>";
    else if (t.startsWith("# ")) html += "<h2>" + esc(t.slice(2)) + "</h2>";
    else html += "<p>" + esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>") + "</p>";
  }
  return html || "<p class='muted'>（无内容）</p>";
}

function showLogin() {
  $("loginBox").style.display = "block";
  $("workbench").style.display = "none";
  $("logoutBtn").style.display = "none";
  $("adminLink").style.display = "none";
  $("who").textContent = "";
}

async function showWorkbench(me) {
  $("loginBox").style.display = "none";
  $("workbench").style.display = "block";
  $("logoutBtn").style.display = "";
  isAdmin = me.role === "admin";
  $("who").textContent = me.username + "（" + (me.role === "admin" ? "管理员" : "员工") + "）";
  if (isAdmin) $("adminLink").style.display = "";
  loadChanmamaNote();
  loadHistory();
}

async function loadChanmamaNote() {
  try {
    const st = await api("/api/chanmama/status");
    const modeText = st.mode === "sample" ? "测试样例模式"
      : st.mode === "replay" ? "本地缓存回放（不联网、不计积分）"
      : "蝉妈妈实时模式";
    const head =
      "数据源：" + modeText +
      "；" + (st.note || "") +
      (st.cache ? "（缓存剩余约 " + st.cache.expires_in_min + " 分钟）" : "");
    // 实时模式下把剩余积分显式摆出来：积分不足时一点「生成内容」就必失败，
    // 提前告知比失败后猜原因有用。
    let creditHtml = "";
    const threshold = Number(st.low_credit_threshold ?? 20);
    if (st.mode === "chanmama" && st.credits && st.credits.total !== null && st.credits.total !== undefined) {
      const total = Number(st.credits.total);
      const low = total < 1 ? 1 : (total < threshold ? 2 : 0);
      const ledger = st.credit_ledger
        ? `最近一轮（#${st.credit_ledger.run_id}）实耗 ${st.credit_ledger.spent ?? "—"} 分。`
        : "";
      creditHtml = low === 1
        ? `<div class="warn" style="margin-top:8px">蝉妈妈剩余积分 ${total} 分，已不足以取数。请管理员充值/升级会员，或勾选「复用本地缓存数据」继续迭代。</div>`
        : low === 2
          ? `<div class="warn" style="margin-top:8px">蝉妈妈剩余积分约 ${total} 分，低于安全阈值 ${threshold} 分：实时取数前会弹二次确认。${ledger}</div>`
          : `<div class="muted" style="margin-top:6px">蝉妈妈剩余积分约 ${total} 分；${ledger || "暂无耗分记录"}</div>`;
    } else if (st.credit_ledger) {
      creditHtml = `<div class="muted" style="margin-top:6px">最近一轮（#${st.credit_ledger.run_id}）蝉妈妈实耗 ${st.credit_ledger.spent ?? "—"} 分。</div>`;
    }
    $("chanmamaNote").innerHTML = esc(head) + creditHtml;
  } catch (e) {
    $("chanmamaNote").textContent = "数据源状态读取失败：" + e.message;
  }
}

async function loadHistory() {
  try {
    const rows = await api("/api/runs?limit=20");
    if (!rows.length) { $("historyList").textContent = "暂无运行记录"; return; }
    $("historyList").innerHTML = rows.map((r) => {
      const label = { success: "成功", failed: "失败", validation_failed: "校验未通过", no_qualified_product: "未找到达标主推", running: "运行中" }[r.status] || r.status;
      return `<div class="hist" data-id="${r.id}" style="padding:6px 4px;border-bottom:1px solid #F1F5F9">#${r.id} · ${label} · ${esc((r.created_at || "").slice(0, 16))} · ${r.total_tokens || 0} Tokens</div>`;
    }).join("");
    $("historyList").querySelectorAll(".hist").forEach((el) => {
      el.onclick = () => loadRun(parseInt(el.dataset.id, 10));
    });
  } catch (e) {
    $("historyList").textContent = "加载失败：" + e.message;
  }
}

function renderRun(run) {
  currentRunId = run.id;
  currentRun = run;
  const res = run.result || {};
  $("statusCard").style.display = "block";
  const label = { success: "成功", failed: "失败", validation_failed: "校验未通过", no_qualified_product: "未找到达标主推", running: "运行中" }[run.status] || run.status;
  const doneSteps = (run.steps || []).filter((s) => s.status === "done").length;
  const progress = run.status === "running" ? ` · 已完成 ${doneSteps} 步` : "";
  $("runStatus").innerHTML = `第 ${run.id} 轮 · 状态：<b>${label}</b>${progress}` +
    (run.error ? `<div class="err">${esc(run.error)}${res.suggestions ? "<br>建议：" + res.suggestions.map(esc).join("；") : ""}</div>` : "");
  const canRetry = run.status === "failed" || run.status === "validation_failed";
  $("retryBtn").style.display = canRetry ? "" : "none";
  $("retryBtn").textContent = run.can_resume
    ? "一键重试（复用已取数，不再扣分）"
    : "一键重试（无快照，会重新取数）";
  $("snapshotBtn").style.display =
    (isAdmin && run.pull && run.pull.products && run.status !== "running") ? "" : "none";
  $("runIssues").innerHTML = (res.issues && res.issues.length)
    ? `<div class="err"><b>校验未通过：</b><br>${res.issues.map(esc).join("<br>")}</div>` : "";
  $("runRepairs").innerHTML = (res.repairs && res.repairs.length)
    ? `<div class="warn"><b>价格自动修正（按候选表改回）：</b><br>${res.repairs.map(esc).join("<br>")}</div>` : "";
  const ds = res.data_source || {};
  $("runMeta").textContent =
    `耗时 ${run.duration_ms ? (run.duration_ms / 1000).toFixed(1) + " 秒" : "—"} · ` +
    `Token ${run.total_tokens || 0} · 数据来源：${ds.note || "—"}`;
  const cr = ds.credits;
  if (cr && (cr.spent !== null && cr.spent !== undefined)) {
    $("runCredits").innerHTML =
      `<div class="muted" style="margin-top:6px">本轮蝉妈妈实耗 <b>${cr.spent}</b> 分` +
      `（${cr.calls || 0} 次计费调用${cr.remaining_after !== null && cr.remaining_after !== undefined ? `，结束后余额 ${cr.remaining_after} 分` : ""}）` +
      (ds.resumed_from ? ` · 断点续跑自第 ${ds.resumed_from} 轮` : "") + `</div>`;
  } else if (ds.resumed_from) {
    $("runCredits").innerHTML = `<div class="muted" style="margin-top:6px">断点续跑自第 ${ds.resumed_from} 轮，本轮未调用蝉妈妈。</div>`;
  } else {
    $("runCredits").innerHTML = "";
  }
  $("runSteps").innerHTML = (run.steps && run.steps.length)
    ? `<table><thead><tr><th>步骤</th><th>状态</th><th>耗时</th><th>Token</th></tr></thead><tbody>${
      run.steps.map((s) => `<tr><td>${esc(s.step)}</td><td>${esc(s.status)}</td><td>${s.duration_ms}ms</td><td>${s.tokens || 0}</td></tr>`).join("")
    }</tbody></table>` : "";
  if (res.dashboard_html) {
    $("resultCard").style.display = "block";
    $("boardFrame").srcdoc = res.dashboard_html;
    $("guideTip").textContent = res.guide_tip || "";
  } else {
    $("resultCard").style.display = "none";
  }
  if (res.final_deliverable) {
    $("deliverableCard").style.display = "block";
    $("deliverable").innerHTML = mdLite(res.final_deliverable);
  } else {
    $("deliverableCard").style.display = "none";
  }
}

async function loadRun(id) {
  try {
    const run = await api("/api/runs/" + id);
    renderRun(run);
  } catch (e) {
    $("runErr").innerHTML = `<div class="err">${esc(e.message)}</div>`;
  }
}

function pollRun(id) {
  clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    try {
      const run = await api("/api/runs/" + id);
      renderRun(run);
      if (run.status !== "running") {
        clearInterval(pollTimer);
        $("runBtn").disabled = false;
        $("runBtn").textContent = "生成内容";
        loadHistory();
        loadChanmamaNote();
      }
    } catch (e) { clearInterval(pollTimer); }
  }, 2000);
}

async function startRun(body, opts = {}) {
  $("runErr").innerHTML = "";
  lastBody = body;
  $("runBtn").disabled = true;
  $("runBtn").textContent = "生成中…（约 2 分钟）";
  try {
    const r = await api("/api/runs", { method: "POST", body: JSON.stringify(body) });
    $("statusCard").style.display = "block";
    $("runStatus").textContent = `第 ${r.run_id} 轮运行中…`;
    pollRun(r.run_id);
  } catch (e) {
    $("runBtn").disabled = false;
    $("runBtn").textContent = "生成内容";
    // 409 = 低余额二次确认：用户确认后带 allow_low_credit=1 重发
    if (e.status === 409 && !opts.confirmed) {
      if (confirm(e.message + "\n\n确定仍要继续实时取数吗？")) {
        return startRun({ ...body, allow_low_credit: "1" }, { confirmed: true });
      }
      $("runErr").innerHTML = `<div class="warn">已取消。可勾选「复用本地缓存数据」或切到测试样例模式继续。</div>`;
      return;
    }
    $("runErr").innerHTML = `<div class="err">${esc(e.message)}</div>`;
  }
}

$("runBtn").onclick = async () => {
  startRun(collectForm());
};

$("retryBtn").onclick = async () => {
  if (!currentRunId) return;
  const resumed = !!(currentRun && currentRun.can_resume);
  if (!resumed && !confirm("该轮没有已取数快照，重试会重新调用蝉妈妈、可能消耗积分。继续？")) return;
  $("retryBtn").style.display = "none";
  $("runBtn").disabled = true;
  $("runBtn").textContent = "重试中…";
  try {
    const r = await api("/api/runs/" + currentRunId + "/retry", {
      method: "POST", body: JSON.stringify({}),
    });
    $("statusCard").style.display = "block";
    $("runStatus").textContent = `第 ${r.run_id} 轮运行中…（${r.note || ""}）`;
    pollRun(r.run_id);
  } catch (e) {
    $("runBtn").disabled = false;
    $("runBtn").textContent = "生成内容";
    if (e.status === 409 && confirm(e.message + "\n\n确定仍要继续实时取数吗？")) {
      try {
        const r2 = await api("/api/runs/" + currentRunId + "/retry", {
          method: "POST", body: JSON.stringify({ allow_low_credit: "1" }),
        });
        $("runStatus").textContent = `第 ${r2.run_id} 轮运行中…`;
        pollRun(r2.run_id);
        return;
      } catch (e2) {
        $("runErr").innerHTML = `<div class="err">${esc(e2.message)}</div>`;
        return;
      }
    }
    $("runErr").innerHTML = `<div class="err">${esc(e.message)}</div>`;
  }
};

$("snapshotBtn").onclick = async () => {
  if (!currentRunId) return;
  if (!confirm("把本轮真实取到的商品/视频固化为本地样例快照？将覆盖 app/seeds 的样例文件（旧文件自动备份）。")) return;
  try {
    const r = await api("/api/runs/" + currentRunId + "/snapshot", {
      method: "POST", body: "{}",
    });
    alert(`已固化：${r.products} 个商品、${r.videos} 条视频。\n${r.note || ""}`);
    loadChanmamaNote();
  } catch (e) {
    alert("固化失败：" + e.message);
  }
};

function collectForm() {
  const catSel = $("category").value;   // 美妆全类 / 美妆护肤 / 彩妆香氛
  const body = {
    category: catSel === "美妆全类" ? "美妆护肤" : catSel,
    // 全美妆 = 没指定类目，后端会护肤+彩妆都查；只选单一类目才算指定
    category_explicit: catSel === "美妆全类" ? "" : "1",
    selection_criteria: $("selection_criteria").value.trim(),
    reference_brand: $("reference_brand").value.trim(),
    target_categories: $("target_categories").value.trim(),
    filter_sales_period: $("filter_sales_period").value.trim(),
    filter_price_range: $("filter_price_range").value.trim(),
    price_is_default: priceIsDefault && $("filter_price_range").value.trim() ? "1" : "",
    filter_efficacy: $("filter_efficacy").value.trim(),
    sub_category: subCategory,
    product_rank: $("product_rank").value,
    query_scope: $("query_scope").value,
    audience_stage: $("audience_stage").value,
    video_rank: $("video_rank").value,
    rank_period: $("rank_period").value,
    benchmark_1: $("benchmark_1").value.trim(),
    benchmark_2: $("benchmark_2").value.trim(),
    benchmark_3: $("benchmark_3").value.trim(),
    finished_video: $("finished_video").value.trim(),
    reuse_cache: $("reuseCache").checked ? "1" : "",
  };
  const cand = $("candidate_products").value.trim();
  if (cand) body.candidate_products = cand;
  return body;
}

$("downloadBoardBtn").onclick = async () => {
  if (!currentRunId) return;
  const res = await fetch("/api/runs/" + currentRunId + "/board", {
    headers: { Authorization: "Bearer " + token },
  });
  if (!res.ok) { alert("下载失败：" + res.status); return; }
  // 文件名优先用后端返回的「带货全案看板-品名-日期.html」（RFC 5987），取不到再回退
  let fname = "board-run-" + currentRunId + ".html";
  const cd = res.headers.get("Content-Disposition") || "";
  const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
  if (m) {
    try { fname = decodeURIComponent(m[1]); } catch (e) { /* 保留回退名 */ }
  }
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = fname;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1500);
};

$("parseBtn").onclick = async () => {
  const text = $("chatRequest").value.trim();
  if (text.length < 2) { $("parseNote").innerHTML = `<div class="err">请先输入一句话需求。</div>`; return; }
  $("parseBtn").disabled = true;
  $("parseBtn").textContent = "提取中…";
  try {
    const r = await api("/api/parse-request", { method: "POST", body: JSON.stringify({ text }) });
    const p = r.params || {};
    const fieldMap = {
      selection_criteria: "selection_criteria",
      reference_brand: "reference_brand", target_categories: "target_categories",
      filter_sales_period: "filter_sales_period", filter_price_range: "filter_price_range",
      filter_efficacy: "filter_efficacy", benchmark_1: "benchmark_1",
      benchmark_2: "benchmark_2", benchmark_3: "benchmark_3",
      finished_video: "finished_video", product_rank: "product_rank",
      query_scope: "query_scope", audience_stage: "audience_stage",
      video_rank: "video_rank", rank_period: "rank_period",
    };
    let filled = 0;
    for (const [key, id] of Object.entries(fieldMap)) {
      if (p[key]) { $(id).value = p[key]; filled++; }
    }
    // 类目三选一：明确说了品类才单选，否则回落到「美妆全类」
    const explicit = p.category_explicit === "1";
    $("category").value = explicit
      ? (p.category === "彩妆香氛" ? "彩妆香氛" : "美妆护肤")
      : "美妆全类";
    // 价格没提时，把该类目实际会用的默认档填进输入框，让用户看得见、改得动。
    // price_is_default=1 表示这是系统默认值，用户改类目时后端会重算。
    subCategory = p.sub_category || "";
    let priceDefaulted = false;
    if (p.filter_price_range) {
      $("filter_price_range").value = p.filter_price_range;
      priceDefaulted = p.price_is_default === "1";
    } else {
      $("filter_price_range").value = "";
    }
    priceIsDefault = priceDefaulted;
    const src = r.source === "llm" ? "模型提取" : "本地规则提取";
    const rankText = {
      product_rank: { sales: "抖音销量榜", hot: "抖音热推榜", potential: "潜力爆品榜", steady: "持续好货榜", live: "直播商品榜", video: "视频商品榜", card: "商品卡榜" },
      video_rank: { commerce: "带货视频榜", image: "图文带货榜", ai: "AI带货号", hot_video: "热门视频榜", golden: "黄金3秒台词榜", official_hot: "官方热点榜", topic: "热门话题榜" },
      rank_period: { day: "日榜", week: "周榜", month: "月榜" },
    };
    const locked = ["product_rank", "video_rank", "rank_period"]
      .filter((k) => p[k] && rankText[k][p[k]])
      .map((k) => rankText[k][p[k]]);
    // 没提的条件不算“没填对”：直接告诉用户系统会怎么处理，降低上手门槛
    const notes = [];
    notes.push(explicit
      ? `类目：${p.category === "彩妆香氛" ? "只查彩妆" : "只查护肤"}${subCategory ? `（细分：${subCategory}）` : ""}。`
      : "类目：没指定，护肤 + 彩妆都查。");
    if (priceDefaulted) {
      notes.push(`价格没提，已按${p.category === "彩妆香氛" ? "彩妆 39-199 元" : "护肤 59-299 元"}填好（可改）。`);
    } else if (!p.filter_price_range) {
      notes.push("价格没提：彩妆按 39-199 元、护肤按 59-299 元分档查（可改）。");
    }
    if (!p.product_rank) {
      notes.push("商品默认按短视频带货优先排序，优先出达人能拍得动的品。");
    }
    if (!p.filter_sales_period) notes.push("销量周期没提，跟随榜单周期。");
    if (!p.filter_efficacy) notes.push("功效人群没提，不做限制。");
    $("parseNote").innerHTML =
      `<div class="okmsg">${src}：已填入 ${filled} 个字段。${esc(notes.join(""))}` +
      `${locked.length ? `已锁定榜单：${esc(locked.join(" / "))}。` : ""}${esc(r.note || "")}</div>`;
  } catch (e) {
    $("parseNote").innerHTML = `<div class="err">${esc(e.message)}</div>`;
  } finally {
    $("parseBtn").disabled = false;
    $("parseBtn").textContent = "提取参数填入表单";
  }
};

// 用户一旦手改价格，就不再是“系统默认档”，避免改类目后价格被重算覆盖
$("filter_price_range").addEventListener("input", () => { priceIsDefault = false; });

$("loadCandidatesBtn").onclick = async () => {
  try {
    const d = await api("/api/chanmama/candidates");
    $("candidate_products").value = JSON.stringify(d.products.map((p) => ({
      title: p.title, brand: p.brand, price: String(p.price),
      sales_trend: "", commission_rate: p.commission_rate,
      selling_points_raw: (p.selling_points || []).join("、"),
    })), null, 2);
  } catch (e) { alert("加载失败：" + e.message); }
};
$("clearCandidatesBtn").onclick = () => { $("candidate_products").value = ""; };

$("loginBtn").onclick = async () => {
  $("loginErr").innerHTML = "";
  try {
    const r = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username: $("username").value.trim(), password: $("password").value }),
    });
    token = r.token;
    localStorage.setItem(TOKEN_KEY, token);
    if (r.must_change_password) {
      $("changeBox").style.display = "block";
      $("loginErr").innerHTML = `<div class="warn">首次登录，请先修改初始密码。</div>`;
      return;
    }
    const me = await api("/api/auth/me");
    showWorkbench(me);
  } catch (e) {
    $("loginErr").innerHTML = `<div class="err">${esc(e.message)}</div>`;
  }
};

$("changeBtn").onclick = async () => {
  const np = $("newPassword").value;
  if (np.length < 8) { $("loginErr").innerHTML = `<div class="err">新密码至少 8 位。</div>`; return; }
  try {
    await api("/api/auth/change-password", {
      method: "POST",
      body: JSON.stringify({ old_password: $("password").value, new_password: np }),
    });
    const me = await api("/api/auth/me");
    showWorkbench(me);
  } catch (e) {
    $("loginErr").innerHTML = `<div class="err">${esc(e.message)}</div>`;
  }
};

$("logoutBtn").onclick = () => {
  token = "";
  localStorage.removeItem(TOKEN_KEY);
  showLogin();
};

(async () => {
  if (!token) { showLogin(); return; }
  try {
    const me = await api("/api/auth/me");
    showWorkbench(me);
  } catch (e) { showLogin(); }
})();
