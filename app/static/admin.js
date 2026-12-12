// 后台管理页逻辑（无外部依赖）。
const $ = (id) => document.getElementById(id);
const TOKEN_KEY = "wb_token";
let token = localStorage.getItem(TOKEN_KEY) || "";
function esc(s) { return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}), ...(opts.headers || {}) } });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || ("请求失败 " + res.status));
  return data;
}
$("logoutBtn").onclick = () => { token = ""; localStorage.removeItem(TOKEN_KEY); location.href = "/"; };
$("adminTabs").querySelectorAll("button").forEach((b) => {
  b.onclick = () => {
    $("adminTabs").querySelectorAll("button").forEach((x) => x.classList.remove("on"));
    b.classList.add("on");
    ["llm", "words", "data", "users", "audit"].forEach((t) => { $("tab-" + t).style.display = t === b.dataset.tab ? "block" : "none"; });
    if (b.dataset.tab === "audit") loadAudit();
    if (b.dataset.tab === "data") loadChanmama();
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
    $("chanmamaStatus").innerHTML =
      `当前模式：<b>${modeText}</b><br>` +
      `实时接口：${st.live_configured ? "已配置" : "未配置"}<br>` +
      `Key：${esc(st.key_masked || "未配置")}（${esc(st.key_source || "—")}）<br>` +
      `最低佣金：${esc(st.min_commission || "15")}%<br>` +
      `${credit}<br>${ledLine}<br>` +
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
      chanmama_video_detail_limit: Number($("videoDetailLimit").value || 2),
      chanmama_basic_info_limit: Number($("basicInfoLimit").value || 1),
      chanmama_price_default_mode: $("priceDefaultMode").value || "auto",
      chanmama_default_video_cover: $("defaultVideoCover").value.trim(),
      chanmama_low_credit_threshold: Number($("lowCreditThreshold").value || 20),
      enable_trend_and_author_check: $("trendAuthorCheck").value,
      chanmama_min_sales_amount: Number($("minSalesAmount").value || 0),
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

async function loadUsers() {
  const rows = await api("/api/admin/users");
  $("usersList").innerHTML = `<div class="admin-table-wrap"><table class="admin-table"><thead><tr><th>用户名</th><th>角色</th><th>状态</th><th class="col-actions">操作</th></tr></thead><tbody>${
    rows.map((r) => `<tr><td>${esc(r.username)}</td><td>${esc(r.role)}</td><td>${r.is_active ? "启用" : "停用"}</td><td class="col-actions"><div class="table-actions">
      <button type="button" class="btn ghost small table-action-btn" onclick="toggleUser(${r.id}, ${r.is_active ? 0 : 1})">${r.is_active ? "停用" : "启用"}</button>
      <button type="button" class="btn ghost small table-action-btn" onclick="resetUser(${r.id})">重置密码</button></div></td></tr>`).join("")
  }</tbody></table></div>`;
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
  try { await api("/api/admin/users", { method: "POST", body: JSON.stringify({
    username: $("newUserName").value.trim(), password: $("newUserPass").value, role: $("newUserRole").value }) });
    $("userMsg").innerHTML = `<div class="okmsg">已新增账号（首次登录需改密码）。</div>`; loadUsers(); }
  catch (e) { $("userMsg").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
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
    loadLlm(); loadWords(); loadChanmama(); loadUsers();
  } catch (e) { $("needLogin").style.display = "block"; }
})();
