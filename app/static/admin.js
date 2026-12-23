// 后台管理页逻辑（无外部依赖）。
const $ = (id) => document.getElementById(id);
const TOKEN_KEY = "wb_token";
let token = localStorage.getItem(TOKEN_KEY) || "";
function esc(s) { return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}), ...(opts.headers || {}) } });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detailMsg = typeof data.detail === "string"
      ? data.detail
      : (data.detail && data.detail.message ? data.detail.message : "");
    throw new Error(detailMsg || ("请求失败 " + res.status));
  }
  return data;
}
$("logoutBtn").onclick = () => { token = ""; localStorage.removeItem(TOKEN_KEY); location.href = "/"; };
$("adminTabs").querySelectorAll("button").forEach((b) => {
  b.onclick = () => {
    $("adminTabs").querySelectorAll("button").forEach((x) => x.classList.remove("on"));
    b.classList.add("on");
    ["llm", "words", "data", "process", "users", "feedback", "audit"].forEach((t) => { const el = $("tab-" + t); if (el) el.style.display = t === b.dataset.tab ? "block" : "none"; });
    if (b.dataset.tab === "audit") loadAudit();
    if (b.dataset.tab === "data") { loadChanmama(); loadChanxuan(); }
    if (b.dataset.tab === "process") loadProcessLogs();
    if (b.dataset.tab === "feedback") loadFeedbackAdmin();
  };
});

const LLM_PRESETS = {
  teleai: { base_url: "https://api-maas.teleai.com.cn/v1", model: "Xing4.1-Preview" },
  doubao: { base_url: "https://ark.cn-beijing.volces.com/api/v3", model: "ep-xxxxxxxxxxxxxxxx" },
  deepseek: { base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
  openai: { base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
  mock: { base_url: "", model: "mock" },
};
let llmRows = [];
let editingLlmId = null;
function applyLlmPreset() {
  const p = LLM_PRESETS[$("llmProvider").value] || {};
  $("llmBaseUrl").value = p.base_url || "";
  $("llmModel").value = p.model || "";
}
function resetLlmForm() {
  editingLlmId = null;
  $("llmFormTitle").textContent = "新增配置";
  $("llmAddBtn").textContent = "新增配置";
  $("llmCancelBtn").style.display = "none";
  $("llmLabel").value = ""; $("llmKey").value = "";
  $("llmProvider").value = "teleai"; applyLlmPreset();
}
async function loadLlm() {
  llmRows = await api("/api/admin/llm-configs");
  $("llmList").innerHTML = `<div class="admin-table-wrap"><table class="admin-table"><thead><tr><th>名称</th><th>供应商</th><th>Model</th><th>Key</th><th>状态</th><th class="col-actions">操作</th></tr></thead><tbody>${
    llmRows.map((r) => `<tr><td>${esc(r.label)}</td><td>${esc(r.provider)}</td><td>${esc(r.model)}</td><td>${esc(r.api_key_masked || "未配置")}</td><td>${r.is_active ? "激活" : "—"}</td><td class="col-actions">${
      r.provider === "chanmama"
        ? "<span class='muted'>接口 Key，不参与模型调用</span>"
        : `<div class="table-actions"><button type="button" class="btn ghost small table-action-btn" onclick="activateLlm(${r.id})">激活</button>
      <button type="button" class="btn ghost small table-action-btn" onclick="testLlm(${r.id})">连接测试</button>
      <button type="button" class="btn ghost small table-action-btn" onclick="editLlm(${r.id})">编辑</button>
      <button type="button" class="btn ghost small table-action-btn" onclick="deleteLlm(${r.id})">删除</button></div>`}</td></tr>`).join("")
  }</tbody></table></div>`;
}
function editLlm(id) {
  const r = llmRows.find((x) => x.id === id);
  if (!r) return;
  editingLlmId = id;
  $("llmLabel").value = r.label || "";
  $("llmProvider").value = r.provider || "openai";
  $("llmBaseUrl").value = r.base_url || "";
  $("llmModel").value = r.model || "";
  $("llmKey").value = "";
  $("llmFormTitle").textContent = "编辑配置 #" + id + "（Key 留空 = 不改）";
  $("llmAddBtn").textContent = "保存修改";
  $("llmCancelBtn").style.display = "";
  $("llmMsg").innerHTML = `<div class="muted">已载入配置 #${id}，改完点“保存修改”。</div>`;
  $("llmLabel").scrollIntoView({ block: "center" });
}
async function deleteLlm(id) {
  if (!confirm("确认删除该模型配置？删除后不可恢复。")) return;
  try { await api("/api/admin/llm-configs/" + id, { method: "DELETE" });
    $("llmMsg").innerHTML = `<div class="okmsg">已删除配置 #${id}</div>`;
    if (editingLlmId === id) resetLlmForm();
    loadLlm(); } catch (e) { $("llmMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
}
async function activateLlm(id) { try { await api("/api/admin/llm-configs/" + id, { method: "PATCH", body: JSON.stringify({ is_active: true }) }); $("llmMsg").innerHTML = `<div class="okmsg">已激活配置 #${id}</div>`; loadLlm(); } catch (e) { $("llmMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; } }
async function testLlm(id) {
  $("llmMsg").innerHTML = `<div class="muted">测试中…</div>`;
  try { const r = await api("/api/admin/llm-configs/" + id + "/test", { method: "POST" });
    if (r.ok) $("llmMsg").innerHTML = `<div class="okmsg">连接测试通过，耗时 ${r.latency_ms}ms，模型回复：${esc(r.reply || "")}</div>`;
    else $("llmMsg").innerHTML = `<div class="err">连接测试失败：${esc(r.error || "无响应")}</div>`; }
  catch (e) { $("llmMsg").innerHTML = `<div class="err">连接测试失败：${esc(e.message)}</div>`; }
}
$("llmProvider").onchange = applyLlmPreset;
$("llmCancelBtn").onclick = () => { resetLlmForm(); $("llmMsg").innerHTML = ""; };
$("llmAddBtn").onclick = async () => {
  const label = $("llmLabel").value.trim();
  const provider = $("llmProvider").value;
  const base_url = $("llmBaseUrl").value.trim();
  const model = $("llmModel").value.trim();
  const api_key = $("llmKey").value;
  if (!label) { $("llmMsg").innerHTML = `<div class="err">请先填写名称。</div>`; return; }
  if (provider !== "mock" && (!base_url || !model)) { $("llmMsg").innerHTML = `<div class="err">Base URL 与 Model / Endpoint ID 不能为空（选供应商会自动填，别把下拉菜单挡住的部分漏掉）。</div>`; return; }
  try {
    const body = JSON.stringify({ label, provider, base_url, model, api_key });
    if (editingLlmId) {
      await api("/api/admin/llm-configs/" + editingLlmId, { method: "PATCH", body });
      $("llmMsg").innerHTML = `<div class="okmsg">已保存修改 #${editingLlmId}。请点该行“连接测试”确认。</div>`;
    } else {
      await api("/api/admin/llm-configs", { method: "POST", body });
      $("llmMsg").innerHTML = `<div class="okmsg">已新增配置。请点该行“激活”，再点“连接测试”。</div>`;
    }
    resetLlmForm();
    loadLlm();
  } catch (e) { $("llmMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};

async function loadWords() {
  const rows = await api("/api/admin/banned-words");
  $("wordsList").innerHTML = `<div class="admin-table-wrap"><table class="admin-table words-table"><thead><tr><th>词条</th><th>分类</th><th>替换建议</th><th class="col-actions">操作</th></tr></thead><tbody>${
    rows.map((r) => `<tr><td>${esc(r.word)}</td><td>${esc(r.category || "")}</td><td>${esc(r.replacement || "")}</td><td class="col-actions"><div class="table-actions"><button type="button" class="btn ghost small table-action-btn" onclick="delWord(${r.id})">删除</button></div></td></tr>`).join("")
  }</tbody></table></div><p class="muted">共 ${rows.length} 条</p>`;
}
async function delWord(id) { try { await api("/api/admin/banned-words/" + id, { method: "DELETE" }); loadWords(); } catch (e) { alert(e.message); } }
$("wordAddBtn").onclick = async () => {
  try {
    await api("/api/admin/banned-words", { method: "POST", body: JSON.stringify({
      word: $("wordText").value.trim(), category: $("wordCat").value.trim(),
      replacement: $("wordRepl").value.trim() }) });
    $("wordMsg").innerHTML = `<div class="okmsg">已新增词条。</div>`;
    $("wordText").value = ""; $("wordRepl").value = "";
    loadWords();
  } catch (e) { $("wordMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};

async function loadChanmama() {
  try {
    const st = await api("/api/chanmama/status");
    const modeText = st.mode === "sample" ? "测试样例模式"
      : st.mode === "replay" ? "本地缓存回放（不计积分）"
      : "蝉妈妈实时模式";
    const creditThreshold = Number(st.low_credit_threshold ?? 20);
    const credit = st.credits && st.credits.total !== null && st.credits.total !== undefined
      ? `剩余积分约 <b>${esc(st.credits.total)}</b> 分` +
        (Number(st.credits.total) < creditThreshold
          ? ` <span class="warn">（低于阈值 ${creditThreshold} 分，实时取数前会二次确认）</span>` : "")
      : "剩余积分：未取到（权限接口未返回余额）";
    const led = st.credit_ledger;
    const ledLine = led
      ? `最近一轮（#${led.run_id}）实耗 <b>${led.spent ?? "—"}</b> 分，结束后余额 ${led.remaining_after ?? "—"} 分（${led.calls || 0} 次计费调用）`
      : "最近一轮耗分：暂无台账";
    const pf = st.preflight;
    const pfLine = pf
      ? `单轮预估消耗：<b>${pf.min_cost}～${pf.max_cost}</b> 分（按最近实测单价校准 ${pf.calibrated_apis?.length || 0} 个接口）`
      : "";
    $("chanmamaStatus").innerHTML =
      `当前模式：<b>${modeText}</b><br>` +
      `实时接口：${st.live_configured ? "已配置" : "未配置"}<br>` +
      `Key：${esc(st.key_masked || "未配置")}（${esc(st.key_source || "—")}）<br>` +
      `最低佣金：${esc(st.min_commission || "15")}%<br>` +
      `${credit}<br>${ledLine}<br>` +
      (pfLine ? `${pfLine}<br>` : "") +
      (st.cache ? `缓存：剩余约 ${st.cache.expires_in_min} 分钟（落盘 data/，重启仍有效）<br>` : "缓存：无<br>") +
      (st.last_call ? `最近一次调用：${esc(st.last_call.status)}，${st.last_call.duration_ms}ms，${esc(st.last_call.created_at || "")}` : "最近一次调用：无") +
      `<br>${esc(st.note || "")}`;
    $("dataMode").value = st.mode;
    try {
      const s = await api("/api/admin/settings");
      if (s.admission_gate_mode) $("admissionGateMode").value = s.admission_gate_mode;
      if (s.chanmama_cache_ttl_min) $("cacheTtl").value = s.chanmama_cache_ttl_min;
      if (s.chanmama_video_limit) $("videoLimit").value = s.chanmama_video_limit;
      if (s.chanmama_video_detail_limit !== undefined) $("videoDetailLimit").value = s.chanmama_video_detail_limit;
      if (s.chanmama_basic_info_limit) $("basicInfoLimit").value = s.chanmama_basic_info_limit;
      if (s.chanmama_price_default_mode) $("priceDefaultMode").value = s.chanmama_price_default_mode;
      if (s.chanmama_default_video_cover !== undefined) $("defaultVideoCover").value = s.chanmama_default_video_cover || "";
      if (s.chanmama_low_credit_threshold !== undefined) $("lowCreditThreshold").value = s.chanmama_low_credit_threshold;
      $("trendAuthorCheck").value = s.enable_trend_and_author_check === "1" ? "1" : "0";
      if (s.chanmama_min_sales_amount !== undefined) $("minSalesAmount").value = s.chanmama_min_sales_amount;
      if (s.chanmama_run_budget_max !== undefined && $("runBudgetMax")) $("runBudgetMax").value = s.chanmama_run_budget_max;
      if (s.chanmama_min_commission) $("chanmamaMinCommission").value = s.chanmama_min_commission;
    } catch (e) { /* 老版本设置缺失时保留默认 */ }
    if (!$("chanmamaBaseUrl").value) $("chanmamaBaseUrl").value = "https://ai-api.chanmama.com";
  } catch (e) { $("chanmamaStatus").textContent = "加载失败：" + e.message; }
}
$("saveModeBtn").onclick = async () => {
  try {
    await api("/api/admin/settings", { method: "PATCH", body: JSON.stringify({
      data_source_mode: $("dataMode").value,
      admission_gate_mode: $("admissionGateMode").value
    }) });
    $("dataMsg").innerHTML = `<div class="okmsg">数据源模式与准入闸已保存。</div>`; loadChanmama(); }
  catch (e) { $("dataMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};
$("saveGuardBtn").onclick = async () => {
  try {
    await api("/api/admin/settings", { method: "PATCH", body: JSON.stringify({
      chanmama_cache_ttl_min: Number($("cacheTtl").value || 60),
      chanmama_video_limit: Number($("videoLimit").value || 3),
      chanmama_video_detail_limit: $("videoDetailLimit").value === "" ? 2 : Number($("videoDetailLimit").value),
      chanmama_basic_info_limit: Number($("basicInfoLimit").value || 1),
      chanmama_price_default_mode: $("priceDefaultMode").value || "auto",
      chanmama_default_video_cover: $("defaultVideoCover").value.trim(),
      chanmama_low_credit_threshold: Number($("lowCreditThreshold").value || 20),
      enable_trend_and_author_check: $("trendAuthorCheck").value,
      chanmama_min_sales_amount: Number($("minSalesAmount").value || 0),
      chanmama_run_budget_max: Number($("runBudgetMax") ? $("runBudgetMax").value || 0 : 0),
    }) });
    $("guardMsg").innerHTML = `<div class="okmsg">省积分配置已保存，下一轮立即生效。</div>`;
    loadChanmama();
  } catch (e) { $("guardMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};
$("saveChanmamaUrlBtn").onclick = async () => {
  try {
    await api("/api/admin/settings", { method: "PATCH", body: JSON.stringify({
      chanmama_min_commission: Number($("chanmamaMinCommission").value || 15),
      admission_gate_mode: $("admissionGateMode").value
    }) });
    const r = await api("/api/chanmama/config", { method: "POST", body: JSON.stringify({ base_url: $("chanmamaBaseUrl").value.trim(), api_key: $("chanmamaKey").value }) });
    $("dataMsg").innerHTML = r.live_configured
      ? `<div class="okmsg">蝉妈妈实时接口已配齐，可以切到实时模式。${r.key_action === "set" ? "新 Key 已保存并覆盖旧 Key。" : ""}</div>`
      : `<div class="warn">已保存，还缺接口地址或 API Key，实时模式仍不可用。</div>`;
    $("chanmamaKey").value = "";
    loadChanmama(); }
  catch (e) { $("dataMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};
$("clearChanmamaKeyBtn").onclick = async () => {
  if (!confirm("确认清除本机已保存的蝉妈妈 Key？清除后实时模式不可用，需重新录入。")) return;
  try {
    await api("/api/chanmama/config", { method: "POST", body: JSON.stringify({ clear_key: true }) });
    $("chanmamaKey").value = "";
    $("dataMsg").innerHTML = `<div class="warn">已清除本机保存的蝉妈妈 Key。换人使用或 Key 泄露作废时用；需要时请重新录入。</div>`;
    loadChanmama(); }
  catch (e) { $("dataMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};
$("testChanmamaBtn").onclick = async () => {
  // 关键：连接测试读的是数据库里的 Key，不读输入框。
  // 以前用户填了新 Key 直接点测试，测到的仍是旧 Key，余额看着没变，
  // 误以为「Key 写死了」。这里有值就先保存再测。
  const pendingKey = $("chanmamaKey").value.trim();
  try {
    if (pendingKey) {
      await api("/api/chanmama/config", { method: "POST", body: JSON.stringify({ api_key: pendingKey }) });
      $("chanmamaKey").value = "";
    }
  } catch (e) {
    $("dataMsg").innerHTML = `<div class="err">新 Key 保存失败，未进行测试：${esc(e.message)}</div>`;
    return;
  }
  $("dataMsg").innerHTML = `<div class="muted">正在连接蝉妈妈权限接口…</div>`;
  try { const r = await api("/api/chanmama/test", { method: "POST", body: "{}" });
    const usedKey = r.key_masked ? `本次使用的 Key：<b>${esc(r.key_masked)}</b>（${esc(r.key_source || "")}）` : "";
    const noCredit = r.ok && r.credit_ok === false;
    const creditLine = r.ok && r.remaining_total !== null && r.remaining_total !== undefined
      ? (noCredit
          ? `<div class="warn" style="margin-top:8px">积分不足：当前剩余约 ${esc(r.remaining_total)} 分。权限虽然齐全，但真实取数会失败，请充值/升级会员，或临时把数据源切到「测试样例模式」。</div>`
          : `<div class="muted" style="margin-top:6px">剩余积分约 ${esc(r.remaining_total)} 分。</div>`)
      : "";
    const savedNote = pendingKey ? "（已先保存输入框里的新 Key 再测试）" : "（未填新 Key，测试的是本机已保存的 Key）";
    $("dataMsg").innerHTML = r.ok
      ? `<div class="okmsg">连接成功：会员组 ${esc(r.group_id)}，可用模块 ${r.module_count} 个，Skill 版本 ${esc(r.version)}。${usedKey}${savedNote}${esc(r.note || "")}${creditLine}</div>`
      : `<div class="err">连接失败：${esc(r.error || "未知错误")}${usedKey ? "<br>" + usedKey : ""}${savedNote}</div>`;
    loadChanmama(); }
  catch (e) { $("dataMsg").innerHTML = `<div class="err">连接失败：${esc(e.message)}</div>`; }
};
$("refreshChanmamaBtn").onclick = async () => {
  try { const r = await api("/api/chanmama/refresh", { method: "POST", body: "{}" });
    $("dataMsg").innerHTML = `<div class="okmsg">刷新完成：来源 ${esc(r.source)}，${r.count} 款。${esc(r.note || "")}</div>`; loadChanmama(); }
  catch (e) { $("dataMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};

async function loadChanxuan() {
  if (!$("chanxuanStatus")) return;
  try {
    const st = await api("/api/chanxuan/status");
    $("chanxuanStatus").innerHTML =
      `连接状态：<b>${st.connected ? "已授权连接" : "未连接"}</b>` +
      (st.token_masked ? `（凭证：${esc(st.token_masked)}${st.has_refresh_token ? " · 支持自动续期" : ""}）` : "") +
      (st.expires_in_min !== null && st.expires_in_min !== undefined ? ` · 当前令牌剩余约 ${st.expires_in_min} 分钟` : "") +
      `<br>${esc(st.note || "")}`;
    if ($("chanxuanAutoEnrich")) $("chanxuanAutoEnrich").value = st.auto_enrich ? "1" : "0";
  } catch (e) {
    $("chanxuanStatus").textContent = "蝉选状态读取失败：" + e.message;
  }
}

if ($("chanxuanOAuthBtn")) {
  $("chanxuanOAuthBtn").onclick = async () => {
    $("chanxuanMsg").innerHTML = `<div class="muted">正在向蝉选注册 OAuth 会话…</div>`;
    try {
      const redirect_uri = location.origin + "/api/chanxuan/oauth/callback";
      const r = await api("/api/chanxuan/oauth/start", {
        method: "POST",
        body: JSON.stringify({ redirect_uri }),
      });
      window.open(r.authorize_url, "chanxuan_oauth", "width=560,height=700");
      $("chanxuanMsg").innerHTML = `<div class="okmsg">已打开蝉选授权窗口，登录并同意授权后将自动同步状态。如浏览器拦截弹窗，<a href="${esc(r.authorize_url)}" target="_blank" rel="noopener">请点此打开授权页</a>。</div>`;
    } catch (e) {
      $("chanxuanMsg").innerHTML = `<div class="err">发起授权失败：${esc(e.message)}</div>`;
    }
  };
}

window.addEventListener("message", (ev) => {
  if (ev && ev.data && ev.data.type === "chanxuan_oauth_done") {
    loadChanxuan();
    if ($("chanxuanMsg")) {
      $("chanxuanMsg").innerHTML = ev.data.ok
        ? `<div class="okmsg">蝉选货盘连接成功！达人选品将自动补齐真实售价与双佣金。</div>`
        : `<div class="err">蝉选授权未完成，请重试。</div>`;
    }
  }
});

if ($("testChanxuanBtn")) {
  $("testChanxuanBtn").onclick = async () => {
    $("chanxuanMsg").innerHTML = `<div class="muted">正在连接蝉选 MCP 服务…</div>`;
    try {
      const r = await api("/api/chanxuan/test", { method: "POST", body: "{}" });
      $("chanxuanMsg").innerHTML = r.ok
        ? `<div class="okmsg">蝉选连通正常：可用 MCP 工具 ${r.tool_count} 个（含 cx_search_products：${r.has_search ? "是" : "否"}），0 蝉妈妈积分消耗。</div>`
        : `<div class="err">蝉选连通失败：${esc(r.error || "未知错误")}</div>`;
      loadChanxuan();
    } catch (e) {
      $("chanxuanMsg").innerHTML = `<div class="err">测试失败：${esc(e.message)}</div>`;
    }
  };
}

if ($("saveChanxuanToggleBtn")) {
  $("saveChanxuanToggleBtn").onclick = async () => {
    try {
      await api("/api/chanxuan/config", {
        method: "POST",
        body: JSON.stringify({ auto_enrich: $("chanxuanAutoEnrich").value === "1" }),
      });
      $("chanxuanMsg").innerHTML = `<div class="okmsg">蝉选自动补价开关已保存。</div>`;
      loadChanxuan();
    } catch (e) {
      $("chanxuanMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`;
    }
  };
}

if ($("saveChanxuanTokenBtn")) {
  $("saveChanxuanTokenBtn").onclick = async () => {
    const access_token = $("chanxuanManualToken") ? $("chanxuanManualToken").value.trim() : "";
    const refresh_token = $("chanxuanManualRefresh") ? $("chanxuanManualRefresh").value.trim() : "";
    if (!access_token) {
      $("chanxuanMsg").innerHTML = `<div class="err">请先粘贴蝉选 Access Token。</div>`;
      return;
    }
    try {
      await api("/api/chanxuan/config", {
        method: "POST",
        body: JSON.stringify({ access_token, refresh_token }),
      });
      if ($("chanxuanManualToken")) $("chanxuanManualToken").value = "";
      if ($("chanxuanManualRefresh")) $("chanxuanManualRefresh").value = "";
      $("chanxuanMsg").innerHTML = `<div class="okmsg">手动蝉选凭证已加密保存。可点「测试蝉选连通性」验证。</div>`;
      loadChanxuan();
    } catch (e) {
      $("chanxuanMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`;
    }
  };
}

if ($("clearChanxuanBtn")) {
  $("clearChanxuanBtn").onclick = async () => {
    if (!confirm("确认断开并清除本机保存的蝉选授权凭证？")) return;
    try {
      await api("/api/chanxuan/config", { method: "POST", body: JSON.stringify({ clear_token: true }) });
      $("chanxuanMsg").innerHTML = `<div class="warn">已断开蝉选连接。</div>`;
      loadChanxuan();
    } catch (e) {
      $("chanxuanMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`;
    }
  };
}

async function loadUsers() {
  const rows = await api("/api/admin/users");
  $("usersList").innerHTML = `<div class="admin-table-wrap"><table class="admin-table"><thead><tr><th>用户名</th><th>角色</th><th>状态</th><th>专属蝉妈妈 Key</th><th class="col-actions">操作</th></tr></thead><tbody>${
    rows.map((r) => `<tr><td>${esc(r.username)}</td><td>${esc(r.role)}</td><td>${r.is_active ? "启用" : "停用"}</td><td>${
      r.has_chanmama_key
        ? `<span class="badge ok">${esc(r.chanmama_key_masked || "已绑定")}</span>`
        : `<span class="muted">未绑（共用主Key）</span>`
    }</td><td class="col-actions"><div class="table-actions">
      <button type="button" class="btn ghost small table-action-btn" onclick="bindUserCmmKey(${r.id}, '${esc(r.username)}')">${r.has_chanmama_key ? "换Key" : "绑Key"}</button>
      <button type="button" class="btn ghost small table-action-btn" onclick="testUserCmmKey(${r.id}, '${esc(r.username)}')">测Key</button>
      ${r.has_chanmama_key ? `<button type="button" class="btn ghost small table-action-btn" onclick="clearUserCmmKey(${r.id}, '${esc(r.username)}')">清Key</button>` : ""}
      <button type="button" class="btn ghost small table-action-btn" onclick="toggleUser(${r.id}, ${r.is_active ? 0 : 1})">${r.is_active ? "停用" : "启用"}</button>
      <button type="button" class="btn ghost small table-action-btn" onclick="resetUser(${r.id})">重置密码</button></div></td></tr>`).join("")
  }</tbody></table></div>`;
}
async function bindUserCmmKey(id, username) {
  const k = prompt(`请输入账号「${username}」专属的蝉妈妈子账号 API Key（直接粘贴含 CMM_API_KEY= 前缀也可自动清洗）：`);
  if (!k || !k.trim()) return;
  try {
    const r = await api("/api/admin/users/" + id + "/chanmama-key", {
      method: "POST",
      body: JSON.stringify({ api_key: k.trim() }),
    });
    $("userMsg").innerHTML = `<div class="okmsg">已为「${esc(username)}」加密绑定专属 Key（${esc(r.chanmama_key_masked)}）。</div>`;
    loadUsers();
  } catch (e) {
    alert("绑定失败：" + e.message);
  }
}
async function clearUserCmmKey(id, username) {
  if (!confirm(`确认清除账号「${username}」的专属蝉妈妈 Key？（清除后该账号将回退共用全局主 Key）`)) return;
  try {
    await api("/api/admin/users/" + id + "/chanmama-key", {
      method: "POST",
      body: JSON.stringify({ clear_key: true }),
    });
    $("userMsg").innerHTML = `<div class="warn">已清除「${esc(username)}」的专属 Key。</div>`;
    loadUsers();
  } catch (e) {
    alert("清除失败：" + e.message);
  }
}
async function testUserCmmKey(id, username) {
  $("userMsg").innerHTML = `<div class="muted">正在测试账号「${esc(username)}」生效的蝉妈妈 Key…</div>`;
  try {
    const r = await api("/api/admin/users/" + id + "/test-chanmama-key", { method: "POST", body: "{}" });
    $("userMsg").innerHTML = r.ok
      ? `<div class="okmsg">账号「${esc(username)}」Key 连通成功：${esc(r.key_masked || "")}（${esc(r.key_source || "")}），剩余积分约 <b>${esc(r.remaining_total ?? "—")}</b> 分。</div>`
      : `<div class="err">账号「${esc(username)}」Key 测试失败：${esc(r.error || "未知错误")}</div>`;
  } catch (e) {
    $("userMsg").innerHTML = `<div class="err">测试失败：${esc(e.message)}</div>`;
  }
}
async function toggleUser(id, active) { try { await api("/api/admin/users/" + id, { method: "PATCH", body: JSON.stringify({ is_active: !!active }) }); loadUsers(); } catch (e) { alert(e.message); } }
async function resetUser(id) {
  const np = prompt("输入该账号的新密码（至少 8 位）：");
  if (!np) return;
  try { await api("/api/admin/users/" + id + "/reset-password", { method: "POST", body: JSON.stringify({ new_password: np }) });
    alert("已重置，该账号下次登录需先改密码。"); loadUsers(); }
  catch (e) { alert(e.message); }
}
$("userAddBtn").onclick = async () => {
  try {
    const cmmKey = $("newUserCmmKey") ? $("newUserCmmKey").value.trim() : "";
    await api("/api/admin/users", { method: "POST", body: JSON.stringify({
      username: $("newUserName").value.trim(),
      password: $("newUserPass").value,
      role: $("newUserRole").value,
      chanmama_key: cmmKey || null,
    }) });
    if ($("newUserCmmKey")) $("newUserCmmKey").value = "";
    $("userMsg").innerHTML = `<div class="okmsg">已新增账号（首次登录需改密码）。</div>`;
    loadUsers();
  }
  catch (e) { $("userMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};

async function loadProcessLogs() {
  if (!$("processRunsList")) return;
  $("processRunsList").innerHTML = `<div class="muted">加载中…</div>`;
  $("processCallsList").innerHTML = `<div class="muted">加载中…</div>`;
  try {
    const data = await api("/api/admin/process-logs?limit=30");
    if (data.storage && $("processStorageNote")) {
      $("processStorageNote").textContent = "数据存储位置：" + data.storage;
    }
    const runs = data.runs || [];
    if (!runs.length) {
      $("processRunsList").innerHTML = `<div class="muted">暂无生成运行记录。</div>`;
    } else {
      const stMap = {
        success: ["成功", "ok"],
        failed: ["失败", "bad"],
        validation_failed: ["校验未通过", "warn"],
        no_qualified_product: ["无达标品", "warn"],
        awaiting_confirmation: ["待人工定品", "info"],
        running: ["运行中", "info"],
      };
      $("processRunsList").innerHTML = `<div class="admin-table-wrap"><table class="admin-table"><thead><tr><th>轮次</th><th>账号</th><th>需求摘要</th><th>状态</th><th>耗时 / Token / 耗分</th><th>步骤流水</th><th>时间</th></tr></thead><tbody>${
        runs.map((r) => {
          const [lb, cls] = stMap[r.status] || [r.status, "info"];
          const stepsHtml = (r.steps || []).length
            ? (r.steps || []).map((s) => `<span class="badge ${s.status === "success" ? "ok" : "bad"}" style="margin:2px">${esc(s.step)} ${s.duration_ms}ms</span>`).join(" ")
            : "<span class='muted'>—</span>";
          const spentTxt = (r.credits_spent !== null && r.credits_spent !== undefined)
            ? ` / <b>${r.credits_spent}分</b>`
            : "";
          return `<tr>
            <td>#${r.id}</td>
            <td>${esc(r.username || ("用户" + r.user_id))}</td>
            <td>${esc(r.summary_criteria || r.category || "—")}${r.error ? `<div class="muted" style="color:var(--bad);font-size:12px">${esc(r.error.slice(0, 120))}</div>` : ""}</td>
            <td><span class="badge ${cls}">${lb}</span></td>
            <td>${r.duration_ms ? (r.duration_ms / 1000).toFixed(1) + "s" : "—"} / ${r.total_tokens || 0}${spentTxt}</td>
            <td>${stepsHtml}</td>
            <td>${esc((r.created_at || "").slice(0, 19))}</td>
          </tr>`;
        }).join("")
      }</tbody></table></div>`;
    }

    const calls = data.chanmama_calls || [];
    if (!calls.length) {
      $("processCallsList").innerHTML = `<div class="muted">暂无蝉妈妈接口调用记录。</div>`;
    } else {
      $("processCallsList").innerHTML = `<div class="admin-table-wrap"><table class="admin-table"><thead><tr><th>时间</th><th>接口</th><th>状态</th><th>耗时</th><th>详情/备注</th></tr></thead><tbody>${
        calls.map((c) => `<tr>
          <td>${esc((c.created_at || "").slice(0, 19))}</td>
          <td><code>${esc(c.endpoint)}</code></td>
          <td><span class="badge ${c.status === "ok" ? "ok" : (c.status === "info" ? "info" : "bad")}">${esc(c.status)}</span></td>
          <td>${c.duration_ms}ms</td>
          <td style="max-width:360px;word-break:break-all">${esc((c.error || "—").slice(0, 220))}</td>
        </tr>`).join("")
      }</tbody></table></div>`;
    }
  } catch (e) {
    $("processRunsList").innerHTML = `<div class="err">加载失败：${esc(e.message)}</div>`;
  }
}
if ($("refreshProcessBtn")) $("refreshProcessBtn").onclick = loadProcessLogs;

let fbWidgetEnabled = true;
async function loadFeedbackAdmin() {
  const box = $("feedbackList");
  if (!box) return;
  const st = $("fbStatusFilter") ? $("fbStatusFilter").value : "";
  try {
    const q = st ? `?status=${encodeURIComponent(st)}&page_size=50` : "?page_size=50";
    const data = await api("/api/admin/feedback" + q);
    fbWidgetEnabled = Boolean(data.enabled);
    if ($("fbWidgetState")) {
      $("fbWidgetState").innerHTML = `右下角反馈入口当前状态：<span class="badge ${fbWidgetEnabled ? "ok" : "neu"}">${fbWidgetEnabled ? "已开启（达人可见）" : "已隐藏"}</span> · 共 ${data.total || 0} 条记录`;
    }
    const items = data.items || [];
    if (!items.length) {
      box.innerHTML = `<div class="muted">暂无用户提交的反馈记录。</div>`;
      return;
    }
    box.innerHTML = `<div class="admin-table-wrap"><table class="admin-table"><thead><tr><th>#</th><th>提交人</th><th>所在模块</th><th>反馈描述</th><th>截图</th><th>状态</th><th>时间</th><th class="col-actions">操作</th></tr></thead><tbody>${
      items.map((r) => `<tr>
        <td>#${r.id}</td>
        <td>${esc(r.username || ("用户" + r.user_id))}</td>
        <td>${esc(r.page_module || "工作台")}</td>
        <td style="max-width:340px;white-space:pre-wrap;word-break:break-word">${esc(r.description || "（仅截图）")}</td>
        <td>${r.screenshot_data ? `<a href="${esc(r.screenshot_data)}" target="_blank" rel="noopener"><img src="${esc(r.screenshot_data)}" alt="截图" style="max-height:48px;max-width:84px;border-radius:6px;border:1px solid var(--line)"></a>` : "<span class='muted'>无</span>"}</td>
        <td><span class="badge ${r.status === "resolved" ? "ok" : "warn"}">${r.status === "resolved" ? "已解决" : "待处理"}</span></td>
        <td>${esc((r.created_at || "").slice(0, 19))}</td>
        <td class="col-actions"><button type="button" class="btn ghost small" onclick="toggleFeedbackStatus(${r.id}, '${r.status === "resolved" ? "open" : "resolved"}')">${r.status === "resolved" ? "重开" : "标为已解决"}</button></td>
      </tr>`).join("")
    }</tbody></table></div>`;
  } catch (e) {
    box.innerHTML = `<div class="err">加载反馈失败：${esc(e.message)}</div>`;
  }
}
async function toggleFeedbackStatus(id, nextStatus) {
  try {
    await api("/api/admin/feedback/" + id, { method: "PATCH", body: JSON.stringify({ status: nextStatus }) });
    loadFeedbackAdmin();
  } catch (e) {
    alert("更新失败：" + e.message);
  }
}
if ($("fbRefreshBtn")) $("fbRefreshBtn").onclick = loadFeedbackAdmin;
if ($("fbStatusFilter")) $("fbStatusFilter").onchange = loadFeedbackAdmin;
if ($("fbToggleWidgetBtn")) $("fbToggleWidgetBtn").onclick = async () => {
  try {
    await api("/api/admin/feedback/widget-enabled", { method: "PATCH", body: JSON.stringify({ enabled: !fbWidgetEnabled }) });
    loadFeedbackAdmin();
  } catch (e) {
    alert("切换开关失败：" + e.message);
  }
};

async function loadAudit() {
  try {
    const rows = await api("/api/admin/audit-log?limit=50");
    $("auditList").innerHTML = `<table><thead><tr><th>时间</th><th>用户</th><th>操作</th><th>详情</th></tr></thead><tbody>${
      rows.map((r) => `<tr><td>${esc((r.created_at || "").slice(0, 19))}</td><td>${esc(r.username || "")}</td><td>${esc(r.action)}</td><td>${esc(r.detail || "")}</td></tr>`).join("")
    }</tbody></table>`;
  } catch (e) { $("auditList").textContent = "加载失败：" + e.message; }
}

(async () => {
  if (!token) { $("needLogin").style.display = "block"; return; }
  try {
    const me = await api("/api/auth/me");
    if (me.role !== "admin") { $("needLogin").style.display = "block"; $("needLogin").innerHTML = "<h2>需要管理员权限</h2><p class='muted'>当前账号是员工，请用管理员账号登录。</p>"; return; }
    $("adminBody").style.display = "block";
    applyLlmPreset();
    loadLlm(); loadWords(); loadChanmama(); loadChanxuan(); loadUsers();
  } catch (e) { $("needLogin").style.display = "block"; }
})();
