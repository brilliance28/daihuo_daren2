// 美妆带货智能体工作台 — 新版四阶段渐进式前端逻辑（零框架、零外链）
(() => {
  "use strict";

  // =========================================================================
  // 1. 常量、状态与基础工具
  // =========================================================================
  const $ = (id) => document.getElementById(id);
  const TOKEN_KEY = "wb_token";
  const STAFF_RUNS_PREFIX = "wb_staff_runs_";
  const DRAFT_KEY = "wb_workbench_draft_v2";

  let token = localStorage.getItem(TOKEN_KEY) || "";
  let currentUser = null;
  let isAdmin = false;
  let currentStage = 1;
  let currentRunId = null;
  let currentRun = null;
  let pollTimer = null;
  let lastBody = null;
  let lastBodyRunId = null;
  let lastLoadedBoardRunId = null;
  let isBoardFullscreen = false;

  // 价格框里的值是不是系统按类目默认档填的：用户手改后立即置 false
  let priceIsDefault = false;
  // 解析出的细分品类词（口红/面膜/防晒…），随表单回传
  let subCategory = "";
  // 记录各 run_id 的模式（用于员工态隐藏两阶段重试按钮）
  const runModeCache = Object.create(null);
  // 阶段 2 人工核对表单草稿：verifiedDrafts[runId][candidateId][field]
  const verifiedDrafts = Object.create(null);
  // 阶段 2 正在提交锁定，防重放
  let confirmSubmitting = false;
  // 阶段 3 当前运行中步骤计时追踪（展示友好耗时提示，不虚构进度百分比）
  let activeStepTrack = { runId: null, stepKey: "", startedAt: 0 };
  // 阶段 4 复盘回填高亮恢复句柄
  let retroHighlightTimer = null;
  let retroHighlightRestore = null;
  // V6 同步：29 三级美妆类目树与本地商品池抽屉状态
  let taxonomyTree = null;
  let taxSelectedBranch = "";
  let taxExpanded = false;
  let poolSnapshot = null;
  let lastParsedChatText = "";
  // Step 2.5B：多轮对话（最近 10 轮 = 20 条消息）与居中/左右分屏状态
  const MAX_CHAT_MESSAGES = 20;
  let chatHistory = [];
  let isSplitMode = false;
  let chatBusy = false;
  const manualEditedSlots = new Set();
  let recentlyUpdatedSlots = new Set();

  // 阶段 1 六个核心动态槽位状态（首次进入默认未指定，绝不伪造会议基线或占位值）
  const CORE_SLOTS = [
    { key: "price_range", inputId: "filter_price_range", label: "价格区间", type: "text", placeholder: "例：39-199元" },
    { key: "category", inputId: "category", label: "目标类目", type: "select", options: ["美妆全类", "美妆护肤", "彩妆香氛"] },
    { key: "efficacy", inputId: "filter_efficacy", label: "功效与人群", type: "text", placeholder: "例：修护、25-35岁" },
    { key: "min_commission", inputId: "filter_min_commission", label: "最低公开佣金率（%）", type: "number", placeholder: "例：20" },
    { key: "min_sales", inputId: "filter_min_sales", label: "近 7 日销售额门槛（元）", type: "number", placeholder: "例：50000" },
    { key: "scenario", inputId: "selection_scenario", label: "带货场景", type: "text", placeholder: "例：换季敏肌、通勤早八" },
  ];

  const slotState = {
    price_range: { value: null, source: "unspecified" },
    category: { value: null, source: "unspecified" },
    efficacy: { value: null, source: "unspecified" },
    min_commission: { value: null, source: "unspecified" },
    min_sales: { value: null, source: "unspecified" },
    scenario: { value: null, source: "unspecified" },
  };
  let editingSlotKey = null;

  const VERIFIED_WHITELIST = [
    "actual_price",
    "coupon_activity",
    "total_stock",
    "high_commission_expiry",
    "filing_no",
    "shop_score",
    "product_score",
    "merchant_score",
    "logistics_score",
  ];

  const FIELD_LABELS = {
    actual_price: "实际到手价（元）",
    coupon_activity: "优惠条件 / 券活动",
    total_stock: "当前库存（件）",
    high_commission_expiry: "活动佣金有效期",
    filing_no: "商品备案 / 资质号",
    shop_score: "综合体验分",
    product_score: "商品体验分",
    merchant_score: "商家服务分",
    logistics_score: "物流体验分",
    public_commission_rate: "常规公开佣金率",
    public_commission_amount: "公开佣金金额（元/件）",
    activity_commission_rate: "活动高佣比例",
    high_commission_days_remaining: "高佣剩余天数",
    commission_rate: "采用佣金率",
    sales_growth: "近 7 日销量增幅",
    sales_amount_7d: "近 7 日销售额",
    sales_volume_7d: "近 7 日销量",
    author_count_7d: "近 7 日关联达人数",
    good_rate: "商品好评率",
    daily_price: "日常参考价",
    rank: "榜单排名",
    single_product_audience: "单品受众画像",
    price: "参考价格",
    video_count_7d: "近 7 日关联视频数",
    live_count_7d: "近 7 日关联直播数",
    author_channel_sales_7d: "近 7 日达人渠道销售额",
    shop_name: "店铺名称",
    brand: "品牌名称",
    category: "商品类目",
    category_path: "类目路径",
    channel: "主要出单渠道",
    open_commission: "商品公开佣金（元）",
    cmm_commission: "蝉选佣金比例",
    chanxuan_commission_rate: "蝉选佣金率",
    confirmed_commission_rate: "已核实佣金率",
    activity_commission_source: "活动高佣来源",
    commission_gap_percentage_points: "双佣金落差（百分点）",
    special_cert_no: "特妆注册证号",
    efficacy_report_status: "功效评价报告",
    service_guarantees: "服务保障",
    main_efficacy: "主要功效",
    target_audience: "目标人群",
    sales_trend: "销量趋势",
    price_status: "价格核对状态",
    data_source: "数据来源",
    stat_window: "统计周期",
  };

  // 阶段 3 步骤英文键 → 通俗中文展示名（纯前端展示层映射，不修改后端原值）
  const STEP_LABELS = {
    manual_selection: "人工定品锁定",
    auto_select: "候选商品初筛与选品",
    video_benchmark: "爆款视频样本对标",
    analyze: "选品卖点与机会分析",
    breakdown: "爆款视频结构拆解",
    rewrite_script: "58 秒口播脚本重写",
    risk_screen: "违禁词规则初筛",
    compliance: "合规润色与红线复筛",
    templates: "A/B/C 三套剪辑方案生成",
    shooting: "逐镜拍摄执行清单生成",
    aggregate: "全案汇总与看板装配",
    selection: "候选商品初筛",
    screen: "候选商品筛选",
    variants: "一品三版脚本生成",
    validate: "合规终检与规则校验",
    board: "全案执行看板渲染",
  };

  const PLANNED_STEPS_SINGLE = [
    "auto_select",
    "video_benchmark",
    "analyze",
    "breakdown",
    "rewrite_script",
    "risk_screen",
    "compliance",
    "templates",
    "shooting",
    "aggregate",
  ];

  const PLANNED_STEPS_TWO_STAGE = [
    "manual_selection",
    "video_benchmark",
    "analyze",
    "breakdown",
    "rewrite_script",
    "risk_screen",
    "compliance",
    "templates",
    "shooting",
    "aggregate",
  ];

  function getFieldLabel(key) {
    if (Object.prototype.hasOwnProperty.call(FIELD_LABELS, key)) {
      return FIELD_LABELS[key];
    }
    return String(key || "");
  }

  function formatStepName(step) {
    const key = String(step || "").trim();
    if (Object.prototype.hasOwnProperty.call(STEP_LABELS, key)) {
      return STEP_LABELS[key];
    }
    return key || "处理中";
  }

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function cssEsc(s) {
    if (typeof CSS !== "undefined" && typeof CSS.escape === "function") return CSS.escape(String(s));
    return String(s).replace(/([^\w-])/g, "\\$1");
  }

  function resetRunBtn() {
    ["runBtn", "runBtnInner"].forEach((id) => {
      const runBtn = $(id);
      if (!runBtn) return;
      runBtn.disabled = false;
      runBtn.innerHTML = `<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg><span>生成内容</span>`;
    });
  }

  function setRunBtnBusy(isBusy, body) {
    ["runBtn", "runBtnInner"].forEach((id) => {
      const btn = $(id);
      if (!btn) return;
      btn.disabled = isBusy;
      btn.textContent = isBusy
        ? (body && body.selection_mode === "two_stage" ? "初筛中…" : "生成中…（约 2 分钟）")
        : "生成内容";
    });
  }

  function isValidHttpUrl(raw) {
    if (typeof raw !== "string") return false;
    const trimmed = raw.trim();
    if (!trimmed) return false;
    try {
      const parsed = new URL(trimmed);
      return parsed.protocol === "http:" || parsed.protocol === "https:";
    } catch (_e) {
      return false;
    }
  }

  // 内联线性 SVG 图标库（viewBox 0 0 24 24, stroke-width 1.6, currentColor, 禁用 emoji）
  function iconSvg(name, cls = "ic") {
    const paths = {
      check: '<circle cx="12" cy="12" r="9"/><polyline points="9 12 11 14 15 10"/>',
      warn: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
      err: '<circle cx="12" cy="12" r="9"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/>',
      info: '<circle cx="12" cy="12" r="9"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>',
      shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><polyline points="9 12 11 14 15 10"/>',
      help: '<circle cx="12" cy="12" r="9"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
      link: '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>',
      nolink: '<circle cx="12" cy="12" r="9"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/>',
      edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4 12.5-12.5z"/>',
      lock: '<rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
      spin: '<path d="M12 2v4"/><path d="M12 18v4"/><path d="M4.93 4.93l2.83 2.83"/><path d="M16.24 16.24l2.83 2.83"/><path d="M2 12h4"/><path d="M18 12h4"/><path d="M4.93 19.07l2.83-2.83"/><path d="M16.24 7.76l2.83-2.83"/>',
    };
    const body = paths[name] || paths.info;
    return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;
  }

  function renderNoticeHtml(type, contentHtml) {
    const cls = type === "err" ? "err" : type === "warn" ? "warn" : type === "ok" ? "okmsg" : "infomsg";
    const ic = type === "err" ? "err" : type === "warn" ? "warn" : type === "ok" ? "check" : "info";
    return `<div class="${cls}">${iconSvg(ic)}<div class="msg-body">${contentHtml}</div></div>`;
  }

  function mdLite(text) {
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

  // =========================================================================
  // 2. 统一请求封装与全局鉴权回落
  // =========================================================================
  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function fallbackToAuth(mode, message) {
    stopPolling();
    token = "";
    currentUser = null;
    isAdmin = false;
    localStorage.removeItem(TOKEN_KEY);
    showLogin({
      showChangeBox: mode === "must_change_password",
      noticeType: mode === "must_change_password" ? "warn" : "err",
      noticeText: message,
    });
  }

  async function api(path, opts = {}) {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), opts.timeout || 30000);
    try {
      const res = await fetch(path, {
        ...opts,
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: "Bearer " + token } : {}),
          ...(opts.headers || {}),
        },
      });
      clearTimeout(timeoutId);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        let code = "";
        let message = "请求失败 " + res.status;
        if (data && typeof data.detail === "object" && data.detail !== null) {
          code = data.detail.code || "";
          message = data.detail.message || data.detail.msg || JSON.stringify(data.detail);
        } else if (typeof data.detail === "string" && data.detail) {
          message = data.detail;
        } else if (data && typeof data.message === "string" && data.message) {
          message = data.message;
        }
        const err = new Error(message);
        err.status = res.status;
        err.code = code;
        err.detail = data.detail;

        if (!opts.skipAuthFallback) {
          if (res.status === 401 && path !== "/api/auth/login") {
            fallbackToAuth("expired", message || "登录状态已失效，请重新登录。");
          } else if (res.status === 403 && code === "MUST_CHANGE_PASSWORD") {
            fallbackToAuth("must_change_password", message || "首次登录或密码已重置，请修改初始密码后再继续。");
          }
        }
        throw err;
      }
      return data;
    } catch (e) {
      clearTimeout(timeoutId);
      if (e && e.name === "AbortError") {
        const err = new Error("请求超时，请检查网络后重试。");
        err.status = 0;
        err.code = "TIMEOUT";
        throw err;
      }
      throw e;
    }
  }

  // =========================================================================
  // 3. 登录态与四阶段导航控制
  // =========================================================================
  function showLogin(opts = {}) {
    stopPolling();
    closeHistoryDrawer();
    closePoolDrawer();
    exitBoardFullscreen();
    if (document.body) document.body.classList.add("view-login");

    const loginBox = $("loginBox");
    const workbench = $("workbench");
    const stepper = $("stageStepper");
    const poolBtn = $("poolToggleBtn");
    const historyBtn = $("historyToggleBtn");
    const logoutBtn = $("logoutBtn");
    const adminLink = $("adminLink");
    const who = $("who");
    const changeBox = $("changeBox");
    const oldPassRow = $("oldPassRow");
    const loginErr = $("loginErr");

    if (loginBox) loginBox.style.display = "block";
    if (workbench) workbench.style.display = "none";
    if (stepper) stepper.style.display = "none";
    if (poolBtn) poolBtn.style.display = "none";
    if (historyBtn) historyBtn.style.display = "none";
    if (logoutBtn) logoutBtn.style.display = "none";
    if (adminLink) adminLink.style.display = "none";
    if (who) who.textContent = "";

    if (changeBox) {
      changeBox.style.display = opts.showChangeBox ? "block" : "none";
    }
    if (oldPassRow) {
      const hasPass = Boolean($("password") && $("password").value);
      oldPassRow.style.display = opts.showChangeBox && !hasPass ? "block" : "none";
    }
    if (loginErr) {
      loginErr.innerHTML = opts.noticeText
        ? renderNoticeHtml(opts.noticeType || "warn", esc(opts.noticeText))
        : "";
    }
    window.dispatchEvent(new CustomEvent("wb:auth", { detail: { loggedIn: false, user: null } }));
  }

  function saveDraft() {
    try {
      const payload = {
        chatRequest: $("chatRequest") ? $("chatRequest").value : "",
        reuseCache: Boolean($("reuseCache") && $("reuseCache").checked),
        priceIsDefault: Boolean(priceIsDefault),
        subCategory: subCategory || "",
        body: collectForm(),
        slotState,
        chatHistory: chatHistory.slice(-MAX_CHAT_MESSAGES),
        isSplitMode: Boolean(isSplitMode),
        manualEditedSlots: Array.from(manualEditedSlots),
      };
      sessionStorage.setItem(DRAFT_KEY, JSON.stringify(payload));
    } catch (_e) {
      // sessionStorage 不可用时静默降级
    }
  }

  function restoreDraft() {
    try {
      const raw = sessionStorage.getItem(DRAFT_KEY);
      if (!raw) return false;
      const draft = JSON.parse(raw);
      if (!draft || typeof draft !== "object") return false;
      if (draft.body && typeof draft.body === "object") {
        restoreBodyToStage1(draft.body);
      }
      if (typeof draft.chatRequest === "string" && $("chatRequest")) {
        $("chatRequest").value = draft.chatRequest;
      }
      if ($("reuseCache") && typeof draft.reuseCache === "boolean") {
        $("reuseCache").checked = draft.reuseCache;
      }
      priceIsDefault = Boolean(draft.priceIsDefault);
      subCategory = typeof draft.subCategory === "string" ? draft.subCategory : "";
      if (draft.slotState && typeof draft.slotState === "object") {
        for (const k of Object.keys(slotState)) {
          const item = draft.slotState[k];
          if (item && typeof item === "object" && "value" in item) {
            slotState[k] = {
              value: item.value ?? null,
              source: item.source || "unspecified",
            };
          }
        }
      }
      if (Array.isArray(draft.chatHistory)) {
        chatHistory = draft.chatHistory
          .filter((m) => m && (m.role === "user" || m.role === "assistant") && typeof m.content === "string")
          .slice(-MAX_CHAT_MESSAGES);
      }
      isSplitMode = Boolean(draft.isSplitMode);
      manualEditedSlots.clear();
      if (Array.isArray(draft.manualEditedSlots)) {
        draft.manualEditedSlots.forEach((k) => manualEditedSlots.add(String(k)));
      }
      return true;
    } catch (_e) {
      return false;
    }
  }

  async function showWorkbench(me) {
    if (document.body) document.body.classList.remove("view-login");
    currentUser = me;
    isAdmin = me.role === "admin";
    const loginBox = $("loginBox");
    const workbench = $("workbench");
    const stepper = $("stageStepper");
    const poolBtn = $("poolToggleBtn");
    const historyBtn = $("historyToggleBtn");
    const logoutBtn = $("logoutBtn");
    const adminLink = $("adminLink");
    const who = $("who");

    if (loginBox) loginBox.style.display = "none";
    if (workbench) workbench.style.display = "block";
    if (stepper) stepper.style.display = "flex";
    if (poolBtn) poolBtn.style.display = "";
    if (historyBtn) historyBtn.style.display = "";
    if (logoutBtn) logoutBtn.style.display = "";
    if (adminLink) adminLink.style.display = isAdmin ? "" : "none";
    if (who) who.textContent = `${me.username}（${isAdmin ? "管理员" : "员工"}）`;

    restoreDraft();
    applyStage1SplitClass();
    renderChatStream();
    renderSubCategoryBadge();
    syncSelectionModeControl();
    renderSlotCards();
    switchStage(1);
    loadTaxonomy();
    loadChanmamaNote();
    loadHistory();
    window.dispatchEvent(new CustomEvent("wb:auth", { detail: { loggedIn: true, user: me } }));
  }

  function canOpenBoard(run) {
    if (!run || run.status !== "success") return false;
    if (run.board_available === true) return true;
    return Boolean(isAdmin && run.result && run.result.dashboard_html);
  }

  function updateStepper() {
    const s1 = $("stepNav1");
    const s2 = $("stepNav2");
    const s3 = $("stepNav3");
    const s4 = $("stepNav4");
    const run = currentRun;
    const hasStage2 = Boolean(run && run.status === "awaiting_confirmation");
    const hasStage3 = Boolean(run);
    const hasStage4 = canOpenBoard(run);

    if (s1) {
      s1.disabled = false;
      s1.className = "step-pill" + (currentStage === 1 ? " is-active" : (run ? " is-done" : ""));
    }
    if (s2) {
      s2.disabled = !hasStage2;
      const done2 = Boolean(run && run.is_two_stage && run.status !== "awaiting_confirmation" && run.status !== "running");
      s2.className = "step-pill" + (currentStage === 2 ? " is-active" : (done2 ? " is-done" : ""));
    }
    if (s3) {
      s3.disabled = !hasStage3;
      const done3 = Boolean(run && run.status === "success");
      s3.className = "step-pill" + (currentStage === 3 ? " is-active" : (done3 ? " is-done" : ""));
    }
    if (s4) {
      s4.disabled = !hasStage4;
      s4.className = "step-pill" + (currentStage === 4 ? " is-active" : "");
    }
  }

  function switchStage(stage) {
    const target = Number(stage);
    if (target === 4 && !canOpenBoard(currentRun)) return;
    if (target === 2 && (!currentRun || currentRun.status !== "awaiting_confirmation")) return;
    if (target !== 4) exitBoardFullscreen();

    currentStage = target;
    [1, 2, 3, 4].forEach((n) => {
      const el = $("stage" + n);
      if (!el) return;
      el.style.display = n === target ? "block" : "none";
      if (n === target) {
        el.classList.remove("stage-enter");
        void el.offsetWidth;
        el.classList.add("stage-enter");
      }
    });
    updateStepper();

    if (target === 4 && currentRun && canOpenBoard(currentRun)) {
      ensureBoardRendered(currentRun);
    }
  }

  // =========================================================================
  // 4. 阶段 1｜数据源状态、动态槽位确认卡、自然语言提取与表单提交
  // =========================================================================
  function getSourceMeta(source) {
    switch (source) {
      case "user_override":
        return { label: "用户指定", note: "用户覆盖", cls: "user_override" };
      case "meeting_baseline":
        return { label: "会议基线", note: "会议基线", cls: "meeting_baseline" };
      case "system_default":
        return { label: "系统默认", note: "系统默认（非会议决议）", cls: "system_default" };
      default:
        return { label: "未指定", note: "未指定", cls: "unspecified" };
    }
  }

  function formatPriceRangeValue(val) {
    if (val === null || val === undefined || val === "") return "";
    if (typeof val === "object") {
      const hasMin = val.min !== null && val.min !== undefined && Number.isFinite(Number(val.min));
      const hasMax = val.max !== null && val.max !== undefined && Number.isFinite(Number(val.max));
      if (hasMin && hasMax) return `${Number(val.min)}-${Number(val.max)}元`;
      if (val.target !== null && val.target !== undefined && Number.isFinite(Number(val.target))) {
        return `${Number(val.target)}元`;
      }
      if (typeof val.raw === "string" && val.raw.trim()) return val.raw.trim();
      if (typeof val.label === "string" && val.label.trim()) return val.label.trim();
      return "";
    }
    return String(val).trim();
  }

  function formatSlotDisplay(key, val) {
    if (val === null || val === undefined || val === "") return "—";
    if (key === "price_range") {
      return formatPriceRangeValue(val) || "—";
    }
    if (key === "min_commission") {
      const s = String(val).trim();
      return s.endsWith("%") ? s : s + "%";
    }
    if (key === "min_sales") {
      const num = Number(val);
      if (Number.isFinite(num)) return num.toLocaleString("zh-CN") + " 元";
      return String(val);
    }
    return String(val);
  }

  function syncSlotFromForm(key, forcedSource) {
    const def = CORE_SLOTS.find((s) => s.key === key);
    if (!def) return;
    const input = $(def.inputId);
    if (!input) return;
    const raw = (input.value || "").trim();
    if (key === "category") {
      if (!raw || raw === "美妆全类") {
        slotState.category = { value: null, source: forcedSource || "unspecified" };
      } else {
        slotState.category = { value: raw, source: forcedSource || "user_override" };
      }
      return;
    }
    if (!raw) {
      slotState[key] = { value: null, source: "unspecified" };
    } else {
      slotState[key] = { value: raw, source: forcedSource || "user_override" };
    }
  }

  function applyEffectiveConditionsToSlots(effectiveConditions) {
    if (!effectiveConditions || typeof effectiveConditions !== "object") return;
    CORE_SLOTS.forEach((def) => {
      const item = effectiveConditions[def.key];
      if (!item || typeof item !== "object") return;
      const val = item.value === undefined ? null : item.value;
      const src = item.source || (val === null ? "unspecified" : "system_default");
      slotState[def.key] = { value: val, source: src };
    });
    renderSlotCards();
  }

  function renderSlotCards() {
    const grid = $("slotCardsGrid");
    if (!grid) return;

    grid.innerHTML = CORE_SLOTS.map((def) => {
      const st = slotState[def.key] || { value: null, source: "unspecified" };
      const meta = getSourceMeta(st.source);
      const isEditing = editingSlotKey === def.key;
      const isEmpty = st.value === null || st.value === undefined || st.value === "";
      const displayVal = isEmpty ? "—" : formatSlotDisplay(def.key, st.value);

      let editorHtml = "";
      if (isEditing) {
        if (def.type === "select") {
          const cur = $("category") ? $("category").value : "美妆全类";
          editorHtml = `<div class="slot-editor" data-stop-card="1">
            <select data-slot-input="${def.key}">
              ${def.options.map((opt) => `<option value="${esc(opt)}" ${cur === opt ? "selected" : ""}>${esc(opt)}</option>`).join("")}
            </select>
          </div>`;
        } else {
          const curVal = $(def.inputId) ? $(def.inputId).value : "";
          editorHtml = `<div class="slot-editor" data-stop-card="1">
            <input type="${def.type}" data-slot-input="${def.key}" value="${esc(curVal)}" placeholder="${esc(def.placeholder || "")}">
          </div>`;
        }
      }

      const isUpdated = recentlyUpdatedSlots.has(def.key);
      const isManualLocked = manualEditedSlots.has(def.key) && !isEmpty;
      return `<div class="slot-card src-${meta.cls} ${isEditing ? "is-editing" : ""} ${isUpdated ? "is-updated" : ""}" data-slot-card="${def.key}" tabindex="0" role="button" aria-label="编辑${esc(def.label)}">
        <div class="slot-top">
          <span class="slot-name">${esc(def.label)}</span>
          <span class="src-tag ${meta.cls}">${esc(meta.label)}</span>
        </div>
        <div class="slot-value ${isEmpty ? "is-empty" : ""}">${esc(displayVal)}</div>
        ${editorHtml}
        <div class="slot-foot">
          <span>${isManualLocked ? '<span class="slot-manual-lock">已手动锁定</span>' : esc(meta.note)}</span>
          <span>${iconSvg("edit")} ${isEditing ? "编辑中" : "点击修改"}</span>
        </div>
      </div>`;
    }).join("");

    grid.querySelectorAll("[data-slot-card]").forEach((card) => {
      const key = card.dataset.slotCard;
      card.onclick = (e) => {
        if (e.target && e.target.closest("[data-stop-card]")) return;
        if (editingSlotKey !== key) {
          editingSlotKey = key;
          renderSlotCards();
          const inp = grid.querySelector(`[data-slot-input="${key}"]`);
          if (inp) inp.focus();
        }
      };
      card.onkeydown = (e) => {
        if ((e.key === "Enter" || e.key === " ") && editingSlotKey !== key) {
          e.preventDefault();
          editingSlotKey = key;
          renderSlotCards();
          const inp = grid.querySelector(`[data-slot-input="${key}"]`);
          if (inp) inp.focus();
        }
      };
    });

    grid.querySelectorAll("[data-slot-input]").forEach((inp) => {
      const key = inp.dataset.slotInput;
      const def = CORE_SLOTS.find((s) => s.key === key);
      if (!def) return;

      const commit = () => {
        const formEl = $(def.inputId);
        if (formEl) {
          formEl.value = inp.value;
        }
        if (key === "price_range") {
          priceIsDefault = false;
        }
        if (String(inp.value || "").trim()) {
          manualEditedSlots.add(key);
        } else {
          manualEditedSlots.delete(key);
        }
        syncSlotFromForm(key, "user_override");
        editingSlotKey = null;
        renderSlotCards();
        saveDraft();
      };

      if (inp.tagName === "SELECT") {
        inp.onchange = commit;
        inp.onblur = () => {
          editingSlotKey = null;
          renderSlotCards();
        };
      } else {
        inp.onblur = commit;
        inp.onkeydown = (e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            commit();
          } else if (e.key === "Escape") {
            editingSlotKey = null;
            renderSlotCards();
          }
        };
      }
    });
  }

  function syncSelectionModeControl() {
    const scopeEl = $("query_scope");
    const modeEl = $("selection_mode");
    const hintText = (() => {
      if (!scopeEl || !modeEl) return null;
      const twoStageOpt = modeEl.querySelector('option[value="two_stage"]');
      if (scopeEl.value === "trend") {
        modeEl.value = "single_stage";
        if (twoStageOpt) twoStageOpt.disabled = true;
        return "大盘趋势速览模式自动采用单阶段流程，直接生成趋势与看板。";
      } else {
        if (twoStageOpt) twoStageOpt.disabled = false;
        if (!modeEl.value) modeEl.value = "two_stage";
        return modeEl.value === "two_stage"
          ? "当前为两阶段模式：初筛完成后先由您人工核对并锁定主推品。"
          : "当前为单阶段模式：系统自动选品并一次性生成全案。";
      }
    })();
    ["modeHintText", "modeHintTextInner"].forEach((id) => {
      const el = $(id);
      if (el && hintText) el.textContent = hintText;
    });
  }

  async function loadChanmamaNote() {
    const noteEl = $("chanmamaNote");
    if (!noteEl) return;
    try {
      const st = await api("/api/chanmama/status");
      const modeText = st.mode === "sample"
        ? "测试样例模式"
        : st.mode === "replay"
          ? "本地缓存回放（不联网、不计积分）"
          : "蝉妈妈实时模式";
      const head =
        "数据源：" + modeText +
        "；" + (st.note || "") +
        (st.cache ? "（缓存剩余约 " + st.cache.expires_in_min + " 分钟）" : "");
      let creditHtml = "";
      const threshold = Number(st.low_credit_threshold ?? 20);
      if (st.mode === "chanmama" && st.credits && st.credits.total !== null && st.credits.total !== undefined) {
        const total = Number(st.credits.total);
        const low = total < 1 ? 1 : (total < threshold ? 2 : 0);
        const ledger = st.credit_ledger
          ? `最近一轮（#${st.credit_ledger.run_id}）实耗 ${st.credit_ledger.spent ?? "—"} 分。`
          : "";
        creditHtml = low === 1
          ? renderNoticeHtml("warn", `蝉妈妈剩余积分 <b class="num">${esc(total)}</b> 分，已不足以取数。请管理员充值/升级会员，或勾选「复用本地缓存数据」继续迭代。`)
          : low === 2
            ? renderNoticeHtml("warn", `蝉妈妈剩余积分约 <b class="num">${esc(total)}</b> 分，低于安全阈值 ${esc(threshold)} 分：实时取数前会弹二次确认。${esc(ledger)}`)
            : `<div class="subtle num" style="margin-top:6px">蝉妈妈剩余积分约 ${esc(total)} 分；${esc(ledger || "暂无耗分记录")}</div>`;
      } else if (st.mode === "replay") {
        creditHtml = renderNoticeHtml(
          "warn",
          `当前处于<b>本地缓存回放模式</b>（不联网查询蝉妈妈新货盘，仅在本机已存的旧缓存商品池中筛选）。如需查询全网最新高佣彩妆/护肤，请管理员在右上角「后台管理 → 数据源」切换为<b>蝉妈妈实时模式</b>并确认 Key 积分充足。`
        );
      } else if (st.credit_ledger) {
        creditHtml = `<div class="subtle num" style="margin-top:6px">最近一轮（#${st.credit_ledger.run_id}）蝉妈妈实耗 ${esc(st.credit_ledger.spent ?? "—")} 分。</div>`;
      }
      noteEl.innerHTML = esc(head) + creditHtml;
    } catch (e) {
      noteEl.textContent = "数据源状态读取失败：" + e.message;
    }
  }

  function restoreBodyToStage1(body) {
    if (!body || typeof body !== "object") return;
    const setVal = (id, v) => {
      if (v == null) return;
      const el = $(id);
      if (!el) return;
      el.value = v;
    };
    setVal("selection_criteria", body.selection_criteria);
    setVal("reference_brand", body.reference_brand);
    setVal("target_categories", body.target_categories || "美妆护肤, 彩妆香氛");
    setVal("filter_sales_period", body.filter_sales_period);
    setVal("filter_price_range", body.filter_price_range);
    setVal("filter_efficacy", body.filter_efficacy);
    setVal("filter_min_commission", body.filter_min_commission);
    setVal("filter_min_sales", body.filter_min_sales);
    setVal("selection_scenario", body.selection_scenario);
    setVal("product_rank", body.product_rank);
    setVal("query_scope", body.query_scope || "selection");
    if (body.selection_mode) setVal("selection_mode", body.selection_mode);
    setVal("audience_stage", body.audience_stage || "newbie");
    setVal("video_rank", body.video_rank);
    setVal("rank_period", body.rank_period);
    setVal("benchmark_1", body.benchmark_1);
    setVal("benchmark_2", body.benchmark_2);
    setVal("benchmark_3", body.benchmark_3);
    setVal("finished_video", body.finished_video);
    const cat = body.category === "美妆护肤" && !body.category_explicit ? "美妆全类" : (body.category || "美妆全类");
    setVal("category", cat);
    if (typeof body.sub_category === "string") {
      subCategory = body.sub_category;
      renderSubCategoryBadge();
    }
    if (body.selection_criteria && $("chatRequest") && !$("chatRequest").value.trim()) {
      $("chatRequest").value = body.selection_criteria;
    }
    // 同步 6 张槽位卡
    const slotKeys = [
      { key: "price_range", bodyKey: "filter_price_range" },
      {
        key: "category",
        bodyKey: "category",
        transform: (v) => ((v === "美妆护肤" && !body.category_explicit) || v === "美妆全类" ? null : v),
      },
      { key: "efficacy", bodyKey: "filter_efficacy" },
      { key: "min_commission", bodyKey: "filter_min_commission" },
      { key: "min_sales", bodyKey: "filter_min_sales" },
      { key: "scenario", bodyKey: "selection_scenario" },
    ];
    slotKeys.forEach(({ key, bodyKey, transform }) => {
      const raw = body[bodyKey];
      const v = transform ? transform(raw) : raw;
      if (v !== undefined && v !== null && v !== "") {
        slotState[key] = { value: v, source: "user_override" };
      } else {
        slotState[key] = { value: null, source: "unspecified" };
      }
    });
    renderSlotCards();
    syncSelectionModeControl();
  }

  function restoreRunToStage1(run) {
    if (!run || typeof run !== "object") return;
    // 1) 若后端详情携带原始输入参数，优先按表单结构还原
    let rawInput = run.input || run.inputs || run.params || run.request || null;
    if (typeof rawInput === "string") {
      try { rawInput = JSON.parse(rawInput); } catch (_e) { rawInput = null; }
    }
    if (rawInput && typeof rawInput === "object") {
      restoreBodyToStage1(rawInput);
    }
    // 2) 若结果包含 effective_conditions，同步回 6 张槽位卡与对应表单输入
    const ec = run.result && run.result.selection && run.result.selection.effective_conditions;
    if (ec && typeof ec === "object") {
      CORE_SLOTS.forEach((def) => {
        const item = ec[def.key];
        if (!item || typeof item !== "object") return;
        const formEl = $(def.inputId);
        if (!formEl) return;
        if (def.key === "category") {
          const val = item.value;
          formEl.value = (val && def.options && def.options.includes(val)) ? val : "美妆全类";
        } else if (def.key === "price_range" && item.value !== null && item.value !== undefined) {
          formEl.value = formatPriceRangeValue(item.value);
        } else if (item.value !== null && item.value !== undefined) {
          formEl.value = String(item.value);
        } else if (!rawInput) {
          formEl.value = "";
        }
      });
      applyEffectiveConditionsToSlots(ec);
    }
    // 3) 还原选品模式
    const modeEl = $("selection_mode");
    if (modeEl && (run.selection_mode === "two_stage" || run.selection_mode === "single_stage" || run.is_two_stage)) {
      modeEl.value = run.selection_mode || (run.is_two_stage ? "two_stage" : "single_stage");
    }
    syncSelectionModeControl();
  }

  function collectForm() {
    const catSel = $("category") ? $("category").value : "美妆全类";
    const scope = $("query_scope") ? $("query_scope").value : "selection";
    const modeSel = $("selection_mode") ? $("selection_mode").value : "two_stage";
    const selectionMode = scope === "selection" ? (modeSel || "two_stage") : "single_stage";
    const priceVal = $("filter_price_range") ? $("filter_price_range").value.trim() : "";

    const body = {
      category: catSel === "美妆全类" ? "美妆护肤" : catSel,
      category_explicit: catSel === "美妆全类" ? "" : "1",
      selection_criteria: $("selection_criteria") ? $("selection_criteria").value.trim() : "",
      reference_brand: $("reference_brand") ? $("reference_brand").value.trim() : "",
      target_categories: $("target_categories") ? $("target_categories").value.trim() : "",
      filter_sales_period: $("filter_sales_period") ? $("filter_sales_period").value.trim() : "",
      filter_price_range: priceVal,
      price_is_default: priceIsDefault && priceVal ? "1" : "",
      filter_efficacy: $("filter_efficacy") ? $("filter_efficacy").value.trim() : "",
      filter_min_commission: $("filter_min_commission") ? $("filter_min_commission").value.trim() : "",
      filter_min_sales: $("filter_min_sales") ? $("filter_min_sales").value.trim() : "",
      selection_scenario: $("selection_scenario") ? $("selection_scenario").value.trim() : "",
      selection_mode: selectionMode,
      sub_category: subCategory,
      product_rank: $("product_rank") ? $("product_rank").value : "",
      query_scope: scope,
      audience_stage: $("audience_stage") ? $("audience_stage").value : "newbie",
      video_rank: $("video_rank") ? $("video_rank").value : "",
      rank_period: $("rank_period") ? $("rank_period").value : "",
      benchmark_1: $("benchmark_1") ? $("benchmark_1").value.trim() : "",
      benchmark_2: $("benchmark_2") ? $("benchmark_2").value.trim() : "",
      benchmark_3: $("benchmark_3") ? $("benchmark_3").value.trim() : "",
      finished_video: $("finished_video") ? $("finished_video").value.trim() : "",
      "reuse_cache": $("reuseCache") && $("reuseCache").checked ? "1" : "",
    };
    return body;
  }

  // =========================================================================
  // 5. 运行态适配（管理员 /api/runs/{id} 与 员工 /api/runs/{id}/result 统一）
  // =========================================================================
  function normalizeRun(raw, idFallback) {
    const id = raw.id ?? raw.run_id ?? idFallback;
    const result = raw.result || {};
    const selection = result.selection || {};
    const status = raw.status || "running";
    const isTwoStage = raw.selection_mode === "two_stage"
      || selection.selection_mode === "two_stage"
      || status === "awaiting_confirmation"
      || Boolean(selection.confirmed_candidate_id || selection.confirmation_required)
      || runModeCache[id] === "two_stage";
    if (isTwoStage) runModeCache[id] = "two_stage";

    const boardAvailable = raw.board_available !== undefined
      ? Boolean(raw.board_available)
      : Boolean(status === "success" && result.dashboard_html);

    return {
      ...raw,
      id,
      status,
      result,
      is_two_stage: isTwoStage,
      board_available: boardAvailable,
    };
  }

  async function fetchRunByRole(id) {
    const path = isAdmin ? ("/api/runs/" + id) : ("/api/runs/" + id + "/result");
    const raw = await api(path);
    return normalizeRun(raw, id);
  }

  function saveStaffRunRecord(entry) {
    if (!currentUser || !currentUser.username) return;
    const key = STAFF_RUNS_PREFIX + currentUser.username;
    let list = [];
    try {
      list = JSON.parse(localStorage.getItem(key) || "[]");
      if (!Array.isArray(list)) list = [];
    } catch (_e) {
      list = [];
    }
    const idx = list.findIndex((x) => String(x.id) === String(entry.id));
    if (idx >= 0) {
      list[idx] = { ...list[idx], ...entry };
    } else {
      list.unshift(entry);
    }
    localStorage.setItem(key, JSON.stringify(list.slice(0, 20)));
  }

  function loadStaffRunRecords() {
    if (!currentUser || !currentUser.username) return [];
    const key = STAFF_RUNS_PREFIX + currentUser.username;
    try {
      const list = JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(list) ? list : [];
    } catch (_e) {
      return [];
    }
  }

  // =========================================================================
  // 6. 阶段 2｜人工定品渲染、双佣金、field_meta、5 项人工核对与确认提交
  // =========================================================================
  function formatRateDisplay(val) {
    if (val === null || val === undefined || val === "") return "—";
    if (typeof val === "string") {
      const t = val.trim();
      if (!t) return "—";
      if (t.endsWith("%")) return t;
      const num = Number(t);
      if (!Number.isFinite(num)) return t;
      val = num;
    }
    if (typeof val === "number" && Number.isFinite(val)) {
      if (val === 0) return "0%";
      if (val > 0 && val < 1) return Number((val * 100).toFixed(2)) + "%";
      if (val >= 1 && val <= 100) return Number(val.toFixed(2)) + "%";
      return "—";
    }
    return "—";
  }

  function formatYuanAmount(val, suffix = " 元/件") {
    if (val === null || val === undefined || val === "") return "—";
    const num = Number(val);
    if (Number.isFinite(num)) {
      return "¥" + num.toFixed(2).replace(/\.00$/, "") + suffix;
    }
    return String(val) + suffix;
  }

  function formatFieldSource(source) {
    switch (source) {
      case "chanxuan_api": return "蝉选接口";
      case "chanmama_api": return "蝉妈妈接口";
      case "detail_page": return "详情页核实";
      case "manual_verify": return "人工核实";
      case "mixed": return "接口与人工核实";
      case "jx_cos_ratio": return "蝉选搜索高佣";
      case "activity_cos_ratio_trans": return "商品详情高佣";
      case "sample": return "测试样例";
      case "none":
      case "":
      case null:
      case undefined:
        return "暂无来源";
      default:
        return String(source);
    }
  }

  function renderFieldStatusBadge(status) {
    switch (status) {
      case "returned":
        return `<span class="meta-badge returned">${iconSvg("check")} 接口已返回</span>`;
      case "not_returned":
        return `<span class="meta-badge not_returned">${iconSvg("info")} 接口未返回</span>`;
      case "verified_external":
        return `<span class="meta-badge verified_external">${iconSvg("shield")} 人工已核实</span>`;
      default:
        return `<span class="meta-badge unverified">${iconSvg("help")} 待核实</span>`;
    }
  }

  function formatMetaValue(meta, key) {
    if (!meta || typeof meta !== "object") return "未返回";
    if (meta.status === "not_returned") return "未返回";
    if (meta.status === "unverified") return "待核实";
    const v = meta.value;
    if (v === null || v === undefined || v === "") return "未返回";
    if (v === 0 || v === "0") {
      if (key === "good_rate") return "0%";
      if (key === "actual_price" || key === "daily_price" || key === "price") return "¥0";
      return "0";
    }
    if (key === "good_rate") {
      const s = String(v).trim();
      return s.endsWith("%") ? s : s + "%";
    }
    if (key === "actual_price" || key === "daily_price" || key === "price") {
      const num = Number(v);
      return Number.isFinite(num) ? `¥${num.toFixed(2).replace(/\.00$/, "")}` : String(v);
    }
    if (typeof v === "object") {
      try { return JSON.stringify(v); } catch (_e) { return String(v); }
    }
    return String(v);
  }

  function hasNonEmptyValue(v) {
    return v !== null && v !== undefined && String(v).trim() !== "";
  }

  function formatCountMetric(val, unit = "") {
    if (!hasNonEmptyValue(val)) return "";
    const num = Number(val);
    if (Number.isFinite(num)) {
      return num.toLocaleString("zh-CN") + unit;
    }
    const text = String(val).trim();
    return unit && !text.endsWith(unit) ? text + unit : text;
  }

  function countDraftEntries(draft) {
    if (!draft || typeof draft !== "object") return 0;
    return VERIFIED_WHITELIST.reduce((acc, f) => acc + (hasNonEmptyValue(draft[f]) ? 1 : 0), 0);
  }

  function getDraftMap(runId, candidateId) {
    if (!verifiedDrafts[runId]) verifiedDrafts[runId] = Object.create(null);
    if (!verifiedDrafts[runId][candidateId]) verifiedDrafts[runId][candidateId] = Object.create(null);
    return verifiedDrafts[runId][candidateId];
  }

  function buildChecklistEntries(candidate) {
    const rawList = Array.isArray(candidate.manual_checklist) && candidate.manual_checklist.length
      ? candidate.manual_checklist
      : [
          { item: "实际到手价及优惠条件", value: null, status: "unverified", source: "none", detail_url: candidate.detail_url || "" },
          { item: "当前库存", value: null, status: "unverified", source: "none", detail_url: candidate.detail_url || "" },
          { item: "活动佣金有效期及适用性", value: null, status: "unverified", source: "none", detail_url: candidate.detail_url || "" },
          { item: "商品备案/资质信息", value: null, status: "unverified", source: "none", detail_url: candidate.detail_url || "" },
          { item: "商品/商家/物流体验分及拆分项", value: null, status: "unverified", source: "none", detail_url: candidate.detail_url || "" },
        ];

    return rawList.map((entry, idx) => {
      const title = String(entry.item || "");
      let inputs = [];
      let layout = "";
      if (title.includes("到手价") || title.includes("优惠") || idx === 0) {
        inputs = [
          { field: "actual_price", label: "实际到手价（元，最多两位小数）", type: "text", placeholder: "留空不提交，例：59.90" },
          { field: "coupon_activity", label: "优惠条件 / 券活动", type: "text", placeholder: "留空不提交，例：满99减20" },
        ];
      } else if (title.includes("库存") || idx === 1) {
        inputs = [
          { field: "total_stock", label: "当前库存（非负整数，允许 0）", type: "text", placeholder: "留空不提交，例：1200" },
        ];
        layout = "single";
      } else if (title.includes("有效期") || title.includes("活动佣金") || idx === 2) {
        inputs = [
          { field: "high_commission_expiry", label: "活动佣金有效期（YYYY-MM-DD）", type: "text", placeholder: "留空不提交，例：2026-12-31" },
        ];
        layout = "single";
      } else if (title.includes("备案") || title.includes("资质") || idx === 3) {
        inputs = [
          { field: "filing_no", label: "商品备案号 / 资质编号", type: "text", placeholder: "留空不提交，例：沪G妆网备字..." },
        ];
        layout = "single";
      } else {
        inputs = [
          { field: "shop_score", label: "综合体验分 (0-5)", type: "text", placeholder: "0-5" },
          { field: "product_score", label: "商品体验分 (0-5)", type: "text", placeholder: "0-5" },
          { field: "merchant_score", label: "商家服务分 (0-5)", type: "text", placeholder: "0-5" },
          { field: "logistics_score", label: "物流体验分 (0-5)", type: "text", placeholder: "0-5" },
        ];
        layout = "scores";
      }
      return { entry, inputs, layout };
    });
  }

  function renderCandidateCard(runId, c, idx) {
    const cid = String(c.candidate_id || ("cand-" + idx));
    const draft = getDraftMap(runId, cid);
    const title = c.title || c.full_name || c.product_name || c.name || `候选商品 #${idx + 1}`;
    const brand = c.brand || c.brand_name || "";
    const shopName = c.shop_name || c.shop || "";
    const validLink = isValidHttpUrl(c.detail_url);

    // 1) 佣金率口径与双佣金落差
    const rawPublicRate = hasNonEmptyValue(c.public_commission_rate) ? c.public_commission_rate : null;
    const fallbackRate = hasNonEmptyValue(c.confirmed_commission_rate)
      ? c.confirmed_commission_rate
      : (hasNonEmptyValue(c.commission_rate) ? c.commission_rate : null);
    const pubRate = formatRateDisplay(rawPublicRate !== null ? rawPublicRate : fallbackRate);
    const pubCaliberNote = rawPublicRate !== null
      ? "常规公开佣金率（准入口径）"
      : (fallbackRate !== null ? "已采用佣金率（以实际结算为准）" : "佣金率接口未返回");
    const pubAmt = formatYuanAmount(c.public_commission_amount, " 元/件");
    const actRate = formatRateDisplay(c.activity_commission_rate);
    const actSrc = c.activity_commission_source ? formatFieldSource(c.activity_commission_source) : (
      (c.is_chanxuan_high_commission || String(c.jx_status) === "2") ? "蝉选高佣" : ""
    );
    const hasGap = c.commission_gap_percentage_points !== null
      && c.commission_gap_percentage_points !== undefined
      && c.commission_gap_percentage_points !== "";
    const gapVal = hasGap
      ? `${Number(c.commission_gap_percentage_points).toFixed(1).replace(/\.0$/, "")} 个百分点`
      : "";

    const riskLevel = (c.commission_gap_risk_level || "").toLowerCase();
    const riskMap = {
      high: { cls: "high", ic: "warn", text: "高落差风险" },
      medium: { cls: "medium", ic: "info", text: "中落差提示" },
      low: { cls: "low", ic: "check", text: "落差正常" },
    };
    const riskInfo = riskMap[riskLevel] || null;

    // 2) 近 7 日销量与销售额
    const salesVolRaw = hasNonEmptyValue(c.sales_volume_7d)
      ? c.sales_volume_7d
      : (hasNonEmptyValue(c.sales_7d) ? c.sales_7d : (hasNonEmptyValue(c.recent_7d_sales) ? c.recent_7d_sales : null));
    const salesAmtRaw = hasNonEmptyValue(c.sales_amount_7d)
      ? c.sales_amount_7d
      : (hasNonEmptyValue(c.sales_amount) ? c.sales_amount : null);
    const salesVolText = salesVolRaw !== null ? formatCountMetric(salesVolRaw) : "";
    const salesAmtText = salesAmtRaw !== null ? formatCountMetric(salesAmtRaw) : "";

    // 3) 关联达人数
    const authorCountRaw = hasNonEmptyValue(c.author_count_7d) ? c.author_count_7d : null;
    const authorCountText = authorCountRaw !== null ? formatCountMetric(authorCountRaw, " 位") : "";
    const videoCountRaw = hasNonEmptyValue(c.video_count_7d) ? c.video_count_7d : null;
    const videoCountText = videoCountRaw !== null ? `关联视频 ${formatCountMetric(videoCountRaw)} 条` : "";

    // 4) field_meta 与合规提示摘要
    const fieldMeta = (c.field_meta && typeof c.field_meta === "object") ? c.field_meta : {};
    const expMeta = fieldMeta.high_commission_expiry;
    const hasKnownExpiry = Boolean(
      (expMeta && (expMeta.status === "returned" || expMeta.status === "verified_external") && expMeta.value)
      || (!expMeta && c.high_commission_expiry)
    );
    const showExpiryDropAlert = riskLevel === "high" && !hasKnownExpiry;

    const filingMeta = fieldMeta.filing_no;
    const hasFiling = Boolean(
      (filingMeta && (filingMeta.status === "returned" || filingMeta.status === "verified_external") && hasNonEmptyValue(filingMeta.value))
      || (!filingMeta && hasNonEmptyValue(c.filing_no))
    );
    const filingValue = filingMeta && hasNonEmptyValue(filingMeta.value) ? String(filingMeta.value) : String(c.filing_no || "");

    const priceMeta = fieldMeta.actual_price;
    const hasActualPrice = Boolean(
      priceMeta && (priceMeta.status === "returned" || priceMeta.status === "verified_external") && hasNonEmptyValue(priceMeta.value)
    );
    const actualPriceText = hasActualPrice ? formatMetaValue(priceMeta, "actual_price") : "";

    // 组合克制中性的合规提示列表
    const complianceHints = [];
    complianceHints.push(
      hasFiling
        ? `<span class="comp-pill is-ok">${iconSvg("shield")} 备案号已返回：${esc(filingValue)}</span>`
        : `<span class="comp-pill is-neutral">${iconSvg("info")} 备案/资质待核实</span>`
    );
    complianceHints.push(
      hasActualPrice
        ? `<span class="comp-pill is-ok">${iconSvg("check")} 到手价：${esc(actualPriceText)}</span>`
        : `<span class="comp-pill is-neutral">${iconSvg("info")} 到手价未返回（以详情页为准）</span>`
    );
    if (riskInfo) {
      complianceHints.push(
        `<span class="risk-badge ${riskInfo.cls}">${iconSvg(riskInfo.ic)} ${esc(riskInfo.text)}${gapVal ? `（${esc(gapVal)}）` : ""}</span>`
      );
    }

    const complianceNotes = [];
    if (showExpiryDropAlert) {
      complianceNotes.push("存在活动到期后佣金回落风险（高佣有效期未返回，请核实有效期或按常规公开佣金评估）。");
    } else if (c.commission_gap_risk_notice) {
      complianceNotes.push(String(c.commission_gap_risk_notice));
    }

    // 5) 全量字段明细（默认折叠在 <details> 内）
    const priorityKeys = [
      "actual_price",
      "daily_price",
      "price",
      "commission_rate",
      "sales_volume_7d",
      "sales_amount_7d",
      "sales_growth",
      "author_count_7d",
      "good_rate",
      "total_stock",
      "high_commission_expiry",
      "high_commission_days_remaining",
      "filing_no",
      "coupon_activity",
      "rank",
      "single_product_audience",
      "shop_score",
      "product_score",
      "merchant_score",
      "logistics_score",
    ];
    const metaKeys = Array.from(new Set([...priorityKeys.filter((k) => k in fieldMeta), ...Object.keys(fieldMeta)]));

    const fieldMetaHtml = metaKeys.length
      ? `<div class="cand-detail-section">
          <div class="cand-detail-heading">
            <span>全量字段明细（${metaKeys.length} 项）</span>
            <span class="subtle">接口未返回项保持空态，不做推定</span>
          </div>
          <div class="field-meta-grid">${metaKeys.map((k) => {
            const m = fieldMeta[k] || { value: null, status: "unverified", source: "none" };
            const label = getFieldLabel(k);
            const valText = formatMetaValue(m, k);
            const isMissingVal = m.status === "not_returned" || m.status === "unverified" || valText === "未返回" || valText === "待核实";
            const srcText = formatFieldSource(m.source);
            return `<div class="meta-row ${isMissingVal ? "is-missing" : ""}">
              <div class="meta-row-top">
                <span class="meta-key">${esc(label)}</span>
                ${renderFieldStatusBadge(m.status)}
              </div>
              <div class="meta-val-line">
                <strong class="num ${isMissingVal ? "is-muted-val" : ""}">${esc(valText)}</strong>
                <span class="meta-src">${esc(srcText)}</span>
              </div>
            </div>`;
          }).join("")}</div>
        </div>`
      : "";

    // 6) 5 项人工核对清单与补录表单（默认折叠在 <details> 内并始终保留在 DOM 中）
    const checklistRows = buildChecklistEntries(c).map(({ entry, inputs, layout }) => {
      const itemLinkValid = isValidHttpUrl(entry.detail_url);
      const itemVal = (entry.status === "not_returned" || entry.status === "unverified")
        ? "未返回"
        : (entry.value === null || entry.value === undefined || entry.value === ""
          ? "未返回"
          : (entry.value === 0 || entry.value === "0" ? "0" : String(entry.value)));
      const itemSrc = formatFieldSource(entry.source);

      return `<div class="chk-item">
        <div class="chk-head">
          <span class="chk-name">${esc(entry.item || "")}</span>
          <div class="row" style="gap:6px">
            ${renderFieldStatusBadge(entry.status)}
            ${itemLinkValid ? `<a class="subtle" href="${esc(entry.detail_url)}" target="_blank" rel="noopener noreferrer">${iconSvg("link")} 核对直链</a>` : ""}
          </div>
        </div>
        <div class="chk-existing num">当前值：<b>${esc(itemVal)}</b> · 来源：${esc(itemSrc)}</div>
        <div class="chk-inputs ${layout}">
          ${inputs.map((inp) => {
            const val = draft[inp.field] !== undefined ? draft[inp.field] : "";
            return `<div class="vf-field" data-vf-wrap="${esc(cid)}::${esc(inp.field)}">
              <label>${esc(inp.label)}</label>
              <input type="${inp.type}" data-vf-cid="${esc(cid)}" data-vf-field="${esc(inp.field)}" value="${esc(val)}" placeholder="${esc(inp.placeholder)}">
              <div class="field-err" data-vf-err="${esc(cid)}::${esc(inp.field)}"></div>
            </div>`;
          }).join("")}
        </div>
      </div>`;
    }).join("");

    const filledDraftCount = countDraftEntries(draft);

    return `<article class="cand-card" data-cand-card="${esc(cid)}">
      <div class="cand-head">
        <div class="cand-head-main">
          <h3 class="cand-title">${esc(title)}</h3>
          <div class="cand-meta-tags">
            ${brand ? `<span class="tag-chip">品牌：${esc(brand)}</span>` : ""}
            ${shopName ? `<span class="tag-chip">店铺：${esc(shopName)}</span>` : ""}
            ${c.category ? `<span class="tag-chip">${esc(c.category)}</span>` : ""}
            <span class="tag-chip is-subtle num">候选编号：${esc(cid.slice(0, 8))}</span>
          </div>
        </div>
        <div class="cand-head-action">
          <button type="button" class="btn confirm-select-btn" data-confirm-cid="${esc(cid)}">
            ${iconSvg("lock")}<span>选定为主推</span>
          </button>
        </div>
      </div>

      <div class="cand-inline-err" data-cand-err="${esc(cid)}"></div>

      <!-- 核心信息 4-6 项精简视图 -->
      <div class="cand-core-grid">
        <div class="core-metric-card">
          <div class="core-metric-label">佣金率口径</div>
          <div class="core-metric-val num">${esc(pubRate)}</div>
          <div class="core-metric-sub">${esc(pubCaliberNote)}${pubAmt !== "—" ? ` · 公开金额 ${esc(pubAmt)}` : ""}</div>
          ${actRate !== "—" ? `<div class="core-metric-sub num">活动高佣 ${esc(actRate)}${actSrc ? `（${esc(actSrc)}）` : ""}</div>` : ""}
        </div>

        <div class="core-metric-card">
          <div class="core-metric-label">近 7 日销量与销售额</div>
          <div class="core-metric-val num ${!salesAmtText && !salesVolText ? "is-muted-val" : ""}">${esc(salesAmtText || salesVolText || "接口未返回")}</div>
          <div class="core-metric-sub num">${
            salesAmtText && salesVolText
              ? `销量 ${esc(salesVolText)} · 销售额 ${esc(salesAmtText)}`
              : salesAmtText
                ? "近 7 日销售额（销量未返回）"
                : salesVolText
                  ? "近 7 日销量（销售额未返回）"
                  : "近 7 日销售数据暂未返回"
          }</div>
        </div>

        <div class="core-metric-card">
          <div class="core-metric-label">关联达人数</div>
          <div class="core-metric-val num ${!authorCountText ? "is-muted-val" : ""}">${esc(authorCountText || "接口未返回")}</div>
          <div class="core-metric-sub num">${esc(videoCountText || "近 7 日带货达人统计")}</div>
        </div>

        <div class="core-metric-card is-link-card">
          <div class="core-metric-label">商品详情页直链</div>
          <div class="core-link-slot">
            ${validLink
              ? `<a class="btn ghost small cand-detail-link" href="${esc(c.detail_url)}" target="_blank" rel="noopener noreferrer">${iconSvg("link")}<span>查看商品详情页</span></a>
                 <button type="button" class="btn ghost small cand-qr-btn" data-qr-url="${esc(c.detail_url)}" data-qr-title="${esc(c.title || c.full_name || "商品直链")}"><span>抖音扫码核价</span></button>`
              : `<span class="no-link-pill" aria-disabled="true">${iconSvg("nolink")}<span>无可用直链</span></span>`}
          </div>
          <div class="core-metric-sub">${validLink ? "核对到手价、库存与备案资质" : "接口未提供真实链接，禁止拼接"}</div>
        </div>
      </div>

      <!-- 克制合规提示条 -->
      <div class="cand-compliance-bar">
        <div class="cand-compliance-pills">${complianceHints.join("")}</div>
        ${complianceNotes.length ? `<div class="cand-compliance-note ${showExpiryDropAlert ? "is-risk" : ""}">${iconSvg(showExpiryDropAlert ? "warn" : "info")}<span>${esc(complianceNotes.join(" "))}</span></div>` : ""}
      </div>

      <!-- 全量字段明细与 5 项人工核对补录（默认折叠，保留在 DOM 中） -->
      <details class="cand-details" data-cand-details="${esc(cid)}">
        <summary class="cand-details-summary">
          <span class="cand-details-title">展开全量字段明细与 5 项人工核对补录</span>
          <span class="cand-details-count" data-cand-draft-count="${esc(cid)}">全量字段 ${metaKeys.length} 项 · 人工核对 5 项${filledDraftCount ? ` · 已补录 ${filledDraftCount} 项` : ""}</span>
        </summary>
        <div class="cand-details-body">
          ${fieldMetaHtml}
          <div class="checklist-box">
            <div class="checklist-title">
              <span>5 项人工核对补录（仅提交您实际核实填写的项）</span>
              <span class="subtle">未填写项保持留空，不做推断；折叠或展开均可直接点顶部「选定为主推」提交</span>
            </div>
            ${checklistRows}
          </div>
        </div>
      </details>
    </article>`;
  }

  function renderStage2(run) {
    const sel = (run.result && run.result.selection) ? run.result.selection : {};
    const titleEl = $("stage2Title");
    const planEl = $("stage2Plan");
    const planNoticeEl = $("stage2PlanNotice");
    const condEl = $("stage2Conditions");
    const gridEl = $("candidateGrid");

    if (titleEl) titleEl.textContent = `第 ${run.id} 轮 · 人工定品与核对清单`;
    if (planEl) planEl.textContent = sel.plan ? `初筛方案：${sel.plan}` : "已完成程序初筛，请人工核对并锁定主推商品。";
    if (planNoticeEl) planNoticeEl.textContent = sel.plan_notice || "";

    // 同步 effective_conditions 到阶段 1 槽位与阶段 2 顶部胶囊条
    if (sel.effective_conditions && typeof sel.effective_conditions === "object") {
      applyEffectiveConditionsToSlots(sel.effective_conditions);
      if (condEl) {
        condEl.innerHTML = CORE_SLOTS.map((def) => {
          const item = sel.effective_conditions[def.key] || { value: null, source: "unspecified" };
          const meta = getSourceMeta(item.source);
          const valText = formatSlotDisplay(def.key, item.value);
          return `<span class="cond-pill ${meta.cls === "unspecified" ? "is-unspecified" : ""}">
            <span>${esc(def.label)}：</span>
            <strong class="num">${esc(valText)}</strong>
            <span class="src-tag ${meta.cls}">${esc(meta.label)}</span>
          </span>`;
        }).join("");
      }
    } else if (condEl) {
      condEl.innerHTML = "";
    }

    const candidates = Array.isArray(sel.candidates) ? sel.candidates : [];
    if (!gridEl) return;

    if (!candidates.length) {
      gridEl.classList.remove("is-single");
      gridEl.innerHTML = `<div class="card">${renderNoticeHtml("warn", "当前轮次未返回可确认的候选商品，请返回新建选品需求或调整条件。")}</div>`;
      return;
    }

    gridEl.classList.toggle("is-single", candidates.length === 1);
    gridEl.innerHTML = candidates.map((c, idx) => renderCandidateCard(run.id, c, idx)).join("");

    // 绑定草稿实时留存，确保任何错误都不清空已录入表单
    gridEl.querySelectorAll("[data-vf-field]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const cid = inp.dataset.vfCid;
        const field = inp.dataset.vfField;
        const draft = getDraftMap(run.id, cid);
        draft[field] = inp.value;
        clearFieldError(cid, field);
        const countEl = gridEl.querySelector(`[data-cand-draft-count="${cssEsc(cid)}"]`);
        if (countEl) {
          const filled = countDraftEntries(draft);
          const baseText = countEl.textContent.replace(/\s*·\s*已补录\s*\d+\s*项$/, "");
          countEl.textContent = filled ? `${baseText} · 已补录 ${filled} 项` : baseText;
        }
      });
    });

    // 绑定「选定为主推」按钮
    gridEl.querySelectorAll("[data-confirm-cid]").forEach((btn) => {
      btn.onclick = () => handleConfirmSelection(run.id, btn.dataset.confirmCid);
    });
    // 绑定「抖音扫码核价」二维码弹窗
    gridEl.querySelectorAll("[data-qr-url]").forEach((btn) => {
      btn.onclick = () => {
        if (window.__WB_OPEN_QR__) {
          window.__WB_OPEN_QR__(btn.dataset.qrUrl, btn.dataset.qrTitle);
        }
      };
    });
  }

  function clearFieldError(cid, field) {
    const wrap = document.querySelector(`[data-vf-wrap="${cssEsc(cid + "::" + field)}"]`);
    const errEl = document.querySelector(`[data-vf-err="${cssEsc(cid + "::" + field)}"]`);
    if (wrap) wrap.classList.remove("has-error");
    if (errEl) errEl.textContent = "";
  }

  function setFieldError(cid, field, msg) {
    const wrap = document.querySelector(`[data-vf-wrap="${cssEsc(cid + "::" + field)}"]`);
    const errEl = document.querySelector(`[data-vf-err="${cssEsc(cid + "::" + field)}"]`);
    if (wrap) {
      wrap.classList.add("has-error");
      const det = wrap.closest("details");
      if (det && !det.open) det.open = true;
    }
    if (errEl) errEl.textContent = msg;
  }

  function clearCandidateErrors(cid) {
    VERIFIED_WHITELIST.forEach((f) => clearFieldError(cid, f));
    const cardErr = document.querySelector(`[data-cand-err="${cssEsc(cid)}"]`);
    if (cardErr) cardErr.innerHTML = "";
  }

  function isValidDateYmd(str) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(str)) return false;
    const [y, m, d] = str.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d));
    return dt.getUTCFullYear() === y && (dt.getUTCMonth() + 1) === m && dt.getUTCDate() === d;
  }

  function collectAndValidateVerifiedFields(runId, cid) {
    const draft = getDraftMap(runId, cid);
    const packed = {};
    const errors = [];

    for (const field of VERIFIED_WHITELIST) {
      const domInp = document.querySelector(`[data-vf-cid="${cssEsc(cid)}"][data-vf-field="${cssEsc(field)}"]`);
      const sourceVal = domInp ? domInp.value : draft[field];
      if (domInp && sourceVal !== undefined) {
        draft[field] = sourceVal;
      }
      const raw = sourceVal !== undefined && sourceVal !== null ? String(sourceVal).trim() : "";
      if (!raw) continue;

      if (field === "actual_price") {
        if (!/^\d+(\.\d{1,2})?$/.test(raw)) {
          errors.push({ field, msg: "须为非负数字且最多保留两位小数（如 59.90）" });
        } else {
          packed.actual_price = Number(raw);
        }
      } else if (field === "total_stock") {
        if (!/^\d+$/.test(raw)) {
          errors.push({ field, msg: "须为非负整数（允许 0）" });
        } else {
          packed.total_stock = parseInt(raw, 10);
        }
      } else if (field === "high_commission_expiry") {
        if (!isValidDateYmd(raw)) {
          errors.push({ field, msg: "日期格式须为 YYYY-MM-DD 且为有效日期" });
        } else {
          packed.high_commission_expiry = raw;
        }
      } else if (field === "filing_no" || field === "coupon_activity") {
        if (raw.length > 200) {
          errors.push({ field, msg: "文本长度不能超过 200 个字符" });
        } else {
          packed[field] = raw;
        }
      } else if (field.endsWith("_score")) {
        const num = Number(raw);
        if (!Number.isFinite(num) || num < 0 || num > 5) {
          errors.push({ field, msg: "体验分须在 0–5 之间" });
        } else {
          packed[field] = num;
        }
      }
    }

    return { packed, errors };
  }

  function highlightBackendFieldErrors(cid, err) {
    let matched = 0;
    const msgText = String(err.message || "");
    const detail = err.detail;

    if (detail && typeof detail === "object") {
      if (detail.fields && typeof detail.fields === "object") {
        for (const [f, reason] of Object.entries(detail.fields)) {
          if (VERIFIED_WHITELIST.includes(f)) {
            setFieldError(cid, f, String(reason || "字段校验未通过"));
            matched++;
          }
        }
      }
      if (Array.isArray(detail.invalid_fields)) {
        detail.invalid_fields.forEach((f) => {
          if (VERIFIED_WHITELIST.includes(f)) {
            setFieldError(cid, f, "格式或范围不符合要求");
            matched++;
          }
        });
      }
    }

    // 兜底：从错误文案中定位具体白名单字段名
    if (!matched) {
      VERIFIED_WHITELIST.forEach((f) => {
        if (msgText.includes(f)) {
          setFieldError(cid, f, msgText);
          matched++;
        }
      });
    }
    return matched;
  }

  async function handleConfirmSelection(runId, cid) {
    if (confirmSubmitting) return;
    clearCandidateErrors(cid);
    const noticeEl = $("confirmNotice");
    if (noticeEl) noticeEl.innerHTML = "";

    const { packed, errors } = collectAndValidateVerifiedFields(runId, cid);
    if (errors.length) {
      errors.forEach((e) => setFieldError(cid, e.field, e.msg));
      const cardErr = document.querySelector(`[data-cand-err="${cssEsc(cid)}"]`);
      if (cardErr) {
        cardErr.innerHTML = renderNoticeHtml("err", "请先修正高亮字段的格式后再锁定主推品，其余已填内容已为您保留。");
      }
      return;
    }

    confirmSubmitting = true;
    const allBtns = document.querySelectorAll(".confirm-select-btn");
    allBtns.forEach((b) => {
      b.disabled = true;
      if (b.dataset.confirmCid === cid) {
        b.innerHTML = `${iconSvg("spin", "ic spin-soft")}<span>正在锁定并进入生成…</span>`;
      }
    });

    try {
      const payload = Object.keys(packed).length
        ? { candidate_id: cid, verified_fields: packed }
        : { candidate_id: cid };
      await api("/api/runs/" + runId + "/confirm-selection", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      runModeCache[runId] = "two_stage";
      if (noticeEl) {
        noticeEl.innerHTML = renderNoticeHtml("ok", "已锁定主推商品，已进入全案生成中…");
      }

      // 切换到阶段 3 并开始轮询
      currentRun = normalizeRun({
        id: runId,
        status: "running",
        selection_mode: "two_stage",
        board_available: false,
        result: { selection: { confirmed_candidate_id: cid } },
      }, runId);
      renderStage3(currentRun);
      switchStage(3);
      pollRun(runId);
    } catch (e) {
      // 保留全部候选池与已录入核对值，绝不清空、不跳转、不伪装成功
      const cardErr = document.querySelector(`[data-cand-err="${cssEsc(cid)}"]`);
      if (e.status === 422) {
        highlightBackendFieldErrors(cid, e);
        const html = renderNoticeHtml("err", `核对字段校验未通过：${esc(e.message)}（已保留您录入的其余内容，请调整后重试）`);
        if (cardErr) cardErr.innerHTML = html;
      } else if (e.status === 409) {
        const html = renderNoticeHtml("warn", `暂未锁定：${esc(e.message)}。当前候选池与已填核对值均已保留，您可改选其他候选或补充核实后重试。`);
        if (cardErr) cardErr.innerHTML = html;
        if (noticeEl) noticeEl.innerHTML = html;
      } else if (e.status === 403) {
        const html = renderNoticeHtml("err", `权限不足：${esc(e.message || "仅任务发起人可确认本轮选品。")}`);
        if (noticeEl) noticeEl.innerHTML = html;
      } else if (e.status === 404 || e.status === 503) {
        const html = renderNoticeHtml("warn", `提交暂未完成（${e.status}）：${esc(e.message)}。您的候选选择与表单录入未丢失，请稍后重试。`);
        if (cardErr) cardErr.innerHTML = html;
        if (noticeEl) noticeEl.innerHTML = html;
      } else if (e.status !== 401) {
        const html = renderNoticeHtml("err", `确认失败：${esc(e.message)}`);
        if (cardErr) cardErr.innerHTML = html;
      }
    } finally {
      confirmSubmitting = false;
      document.querySelectorAll(".confirm-select-btn").forEach((b) => {
        b.disabled = false;
        b.innerHTML = `${iconSvg("lock")}<span>选定为主推</span>`;
      });
    }
  }

  // =========================================================================
  // 7. 阶段 3｜过程态渲染与终态分流
  // =========================================================================
  function getStatusLabel(status) {
    return {
      success: "已完成",
      failed: "运行失败",
      validation_failed: "合规终检未通过",
      no_qualified_product: "未找到达标商品",
      awaiting_confirmation: "待人工定品",
      running: "生成中",
    }[status] || status;
  }

  function formatStepStatus(status) {
    const map = {
      success: "已完成",
      done: "已完成",
      running: "进行中",
      pending: "等待中",
      failed: "失败",
      skipped: "已跳过",
      queued: "排队中",
    };
    return Object.prototype.hasOwnProperty.call(map, status) ? map[status] : status;
  }

  function formatDurationFriendly(ms) {
    if (ms === null || ms === undefined || ms === "") return "—";
    const num = Number(ms);
    if (!Number.isFinite(num) || num < 0) return "—";
    if (num < 1000) return `${Math.round(num)} 毫秒`;
    const sec = num / 1000;
    if (sec < 60) return `${sec.toFixed(1)} 秒`;
    const mins = Math.floor(sec / 60);
    const rem = Math.round(sec % 60);
    return rem ? `${mins} 分 ${rem} 秒` : `${mins} 分钟`;
  }

  function resolveActiveStepInfo(run) {
    if (!run || run.status !== "running") {
      activeStepTrack = { runId: null, stepKey: "", startedAt: 0 };
      return null;
    }
    const steps = Array.isArray(run.steps) ? run.steps : [];
    const explicitRunning = steps.find((s) => s && s.status === "running");
    let stepKey = "";
    let explicitMs = null;

    if (explicitRunning && explicitRunning.step) {
      stepKey = String(explicitRunning.step);
      if (explicitRunning.duration_ms != null && Number(explicitRunning.duration_ms) > 0) {
        explicitMs = Number(explicitRunning.duration_ms);
      }
    } else if (isAdmin) {
      const qScope = (run.inputs && run.inputs.query_scope) || (run.result && run.result.query_scope) || "selection";
      if (qScope !== "trend") {
        const planned = run.is_two_stage ? PLANNED_STEPS_TWO_STAGE : PLANNED_STEPS_SINGLE;
        const finished = new Set(
          steps.filter((s) => s && (s.status === "success" || s.status === "done" || s.status === "failed")).map((s) => s.step)
        );
        stepKey = planned.find((k) => !finished.has(k)) || "";
      }
    } else {
      const sel = (run.result && run.result.selection) ? run.result.selection : {};
      stepKey = run.is_two_stage
        ? (sel.confirmed_candidate_id ? "rewrite_script" : "auto_select")
        : "auto_select";
    }

    const trackKey = stepKey || "__running__";
    if (activeStepTrack.runId !== run.id || activeStepTrack.stepKey !== trackKey) {
      activeStepTrack = { runId: run.id, stepKey: trackKey, startedAt: Date.now() };
    }
    const liveElapsedMs = explicitMs !== null ? explicitMs : Math.max(0, Date.now() - activeStepTrack.startedAt);
    return {
      stepKey,
      hasExplicitRow: Boolean(explicitRunning),
      label: stepKey ? formatStepName(stepKey) : "智能编排处理中",
      elapsedMs: liveElapsedMs,
    };
  }

  function renderStage3(run) {
    const statusCard = $("statusCard");
    if (!statusCard) return;
    statusCard.style.display = "block";

    const res = run.result || {};
    const label = getStatusLabel(run.status);
    const statusProgress = run.progress || {};
    const isRunning = run.status === "running";

    // 呼吸脉冲光晕与高光浮动仅在运行态激活
    statusCard.classList.toggle("pulse-aura", isRunning);
    const orb = $("statusOrb");
    if (orb) {
      orb.innerHTML = isRunning
        ? iconSvg("spin", "ic-hero spin-soft")
        : run.status === "success"
          ? iconSvg("check", "ic-hero")
          : run.status === "no_qualified_product"
            ? iconSvg("warn", "ic-hero")
            : iconSvg("err", "ic-hero");
    }

    const heading = $("stage3Heading");
    if (heading) {
      heading.textContent = isRunning
        ? (run.is_two_stage ? "全案智能生成中" : "正在执行选品与生成")
        : `第 ${run.id} 轮 · ${label}`;
    }

    // 保留离线冒烟断言所需的确切模板片段
    const progress = run.status === "running" && statusProgress.total
      ? ` · 已完成 ${statusProgress.completed} / ${statusProgress.total} 步`
      : "";

    const runStatusEl = $("runStatus");
    if (runStatusEl) {
      let errHtml = "";
      if (run.error) {
        const sug = Array.isArray(res.suggestions) && res.suggestions.length
          ? `<br>建议：${res.suggestions.map(esc).join("；")}`
          : "";
        errHtml = renderNoticeHtml(run.status === "no_qualified_product" ? "warn" : "err", `${esc(run.error)}${sug}`);
      } else if (run.status === "no_qualified_product") {
        const sug = Array.isArray(res.suggestions) && res.suggestions.length
          ? `<br>建议：${res.suggestions.map(esc).join("；")}`
          : "";
        errHtml = renderNoticeHtml("warn", `当前条件下未检索到符合准入门槛的候选商品，未进入人工定品阶段。${sug}`);
      }
      runStatusEl.innerHTML = `第 <span class="num">${esc(run.id)}</span> 轮 · 状态：<b>${esc(label)}</b>${esc(progress)}${errHtml}`;
    }

    // 管理员真实进度条（不虚构百分比）
    const progWrap = $("adminProgressWrap");
    const progFill = $("adminProgressFill");
    if (progWrap && progFill) {
      if (isAdmin && isRunning && statusProgress.total > 0) {
        const pct = Math.max(0, Math.min(100, Math.round((Number(statusProgress.completed || 0) / Number(statusProgress.total)) * 100)));
        progWrap.style.display = "block";
        progFill.style.width = pct + "%";
      } else {
        progWrap.style.display = "none";
      }
    }

    const activeStepInfo = resolveActiveStepInfo(run);

    // 业务阶段说明 / 运行中呼吸提示条（仅展示真实阶段与已耗时，不虚构百分比）
    const staffBox = $("staffStageBox");
    if (staffBox) {
      if (isRunning) {
        const sel = res.selection || {};
        const phaseDesc = isAdmin
          ? `当前步骤：${activeStepInfo ? activeStepInfo.label : "全案智能生成中"}`
          : (run.is_two_stage
              ? (sel.confirmed_candidate_id
                  ? "已锁定主推商品，正在基于核实信息生成口播脚本、拍摄执行单与合规终检。"
                  : "正在执行第一阶段程序初筛，完成后将自动进入「人工定品」核对页面。")
              : "正在拉取候选数据、生成全案文案并执行合规终检，请稍候。");
        const stepWaitSec = activeStepInfo ? Math.max(1, Math.round(activeStepInfo.elapsedMs / 1000)) : 0;
        const accDurationMs = statusProgress.duration_ms > 0 ? statusProgress.duration_ms : (run.duration_ms > 0 ? run.duration_ms : 0);
        const elapsedText = accDurationMs > 0
          ? `当前步骤已等待 ${stepWaitSec} 秒 · 累计 ${formatDurationFriendly(accDurationMs)}`
          : (stepWaitSec ? `当前步骤已等待 ${stepWaitSec} 秒 · 预计需 15–45 秒` : "处理中 · 预计需 15–45 秒");
        staffBox.style.display = "block";
        staffBox.innerHTML = `<div class="running-step-banner">
          <div class="running-step-main">
            <span class="rose-pulse-dot" aria-hidden="true"></span>
            <span class="running-step-text">${esc(phaseDesc)}</span>
          </div>
          <span class="running-step-eta num">${esc(elapsedText)}</span>
        </div>`;
      } else {
        staffBox.style.display = "none";
      }
    }

    // 两阶段下严格隐藏「重试生成」入口（后端返回 409 TWO_STAGE_RETRY_DISABLED）
    const retryBtn = $("retryBtn");
    if (retryBtn) {
      const canRetry = !run.is_two_stage && (run.status === "failed" || run.status === "validation_failed");
      retryBtn.style.display = canRetry ? "" : "none";
      retryBtn.textContent = run.can_resume
        ? "一键重试（复用已取数，不再扣分）"
        : "一键重试（无快照，会重新取数）";
    }

    // 淘汰原因分布可视化（no_qualified_product 时直观展示卡在哪里）
    const rejBox = $("rejectionDistBox");
    if (rejBox) {
      const dist = res.rejection_distribution && typeof res.rejection_distribution === "object"
        ? res.rejection_distribution
        : null;
      const entries = dist ? Object.entries(dist).filter(([, cnt]) => Number(cnt) > 0) : [];
      if (entries.length && (run.status === "no_qualified_product" || run.status === "failed")) {
        const REJ_LABELS = {
          commission_below_minimum: "佣金低于设定门槛",
          sales_below_minimum: "近7日销额未达标",
          no_video_orders: "缺少短视频带货出单",
          price_out_of_range: "价格超出设定区间",
          price_missing: "到手价待核验",
          sales_missing: "缺少对应周期销额",
          category_mismatch: "类目或细分词不符",
          efficacy_mismatch: "功效标签不匹配",
          compliance_blocked: "合规硬红线拦截",
          compliance_manual_review: "高危资质需人工严审",
          manual_verification_required: "到手价/公开佣金待人工核对",
          search_commission_missing: "旧缓存未带v2佣金状态",
          commission_missing: "常规公开佣金率待核实",
          experience_score_low: "店铺体验分偏低",
          stock_insufficient: "库存不足",
        };
        const pills = entries
          .sort((a, b) => Number(b[1]) - Number(a[1]))
          .map(([k, cnt]) => `<span class="rej-pill"><span>${esc(REJ_LABELS[k] || k)}</span><strong class="num">${esc(cnt)} 款</strong></span>`)
          .join("");
        rejBox.style.display = "block";
        rejBox.innerHTML = `<div class="rej-dist-wrap">
          <div style="font-size:12.5px;font-weight:600;color:var(--ink-primary)">候选池淘汰分布诊断（可针对性放宽对应门槛后 0 积分缓存重筛）</div>
          <div class="rej-pills">${pills}</div>
        </div>`;
      } else {
        rejBox.style.display = "none";
        rejBox.innerHTML = "";
      }
    }

    // 终态空结果/失败：单阶段与两阶段均提供返回微调条件入口（保留当前槽位条件，便于快速调整重跑）
    const tuneBackBox = $("tuneBackBox");
    if (tuneBackBox) {
      const needsTuneBack = run.status === "no_qualified_product" || run.status === "failed" || run.status === "validation_failed";
      tuneBackBox.style.display = needsTuneBack ? "block" : "none";
    }

    const snapshotBtn = $("snapshotBtn");
    if (snapshotBtn) {
      snapshotBtn.style.display = (isAdmin && run.pull && run.pull.products && !isRunning) ? "" : "none";
    }

    const goToBoardBtn = $("goToBoardBtn");
    if (goToBoardBtn) {
      goToBoardBtn.style.display = canOpenBoard(run) ? "" : "none";
    }

    const issuesEl = $("runIssues");
    if (issuesEl) {
      issuesEl.innerHTML = (res.issues && res.issues.length)
        ? renderNoticeHtml("err", `<b>校验未通过：</b><br>${res.issues.map(esc).join("<br>")}`)
        : "";
    }

    const repairsEl = $("runRepairs");
    if (repairsEl) {
      repairsEl.innerHTML = (res.repairs && res.repairs.length)
        ? renderNoticeHtml("warn", `<b>价格自动修正（按候选表改回）：</b><br>${res.repairs.map(esc).join("<br>")}`)
        : "";
    }

    const ds = res.data_source || {};
    const duration = isRunning ? (statusProgress.duration_ms ?? run.duration_ms) : run.duration_ms;
    const tokens = isRunning ? (statusProgress.tokens ?? run.total_tokens) : run.total_tokens;
    const runMetaEl = $("runMeta");
    if (runMetaEl) {
      const parts = [
        `耗时 ${duration == null ? "—" : (duration / 1000).toFixed(1) + " 秒"}`,
      ];
      if (isAdmin || tokens) parts.push(`Token ${tokens || 0}`);
      if (ds.note) parts.push(`数据来源：${ds.note}`);
      runMetaEl.textContent = parts.join(" · ");
    }

    const runCreditsEl = $("runCredits");
    if (runCreditsEl) {
      const cr = ds.credits;
      if (cr && cr.spent !== null && cr.spent !== undefined) {
        runCreditsEl.innerHTML =
          `<div class="muted num" style="margin-top:6px">本轮蝉妈妈实耗 <b>${esc(cr.spent)}</b> 分` +
          `（${esc(cr.calls || 0)} 次计费调用${cr.remaining_after !== null && cr.remaining_after !== undefined ? `，结束后余额 ${esc(cr.remaining_after)} 分` : ""}）` +
          (ds.resumed_from ? ` · 断点续跑自第 ${esc(ds.resumed_from)} 轮` : "") + `</div>`;
      } else if (ds.resumed_from) {
        runCreditsEl.innerHTML = `<div class="muted" style="margin-top:6px">断点续跑自第 ${esc(ds.resumed_from)} 轮，本轮未调用蝉妈妈。</div>`;
      } else {
        runCreditsEl.innerHTML = "";
      }
    }

    // 管理员展示真实 steps[] 与模型顺延观测信息（展示层全映射中文，不改后端原值）
    const stepsEl = $("runSteps");
    if (stepsEl) {
      const rawSteps = Array.isArray(run.steps) ? run.steps : [];
      const shouldAppendActiveRow = Boolean(
        isAdmin && isRunning && activeStepInfo && activeStepInfo.stepKey && !activeStepInfo.hasExplicitRow
      );
      if (isAdmin && (rawSteps.length || shouldAppendActiveRow)) {
        const rowsHtml = rawSteps.map((s) => {
          const calls = Array.isArray(s.model_calls) ? s.model_calls : [];
          const callSummary = calls.length
            ? calls.map((mc) => `${mc.actual_model || "—"}${mc.failover_used ? `（顺延 ${mc.failover_count || 0} 次）` : ""}`).join("；")
            : "—";
          const isStepDone = s.status === "done" || s.status === "success";
          const isStepRunning = s.status === "running";
          const stepChipClass = isStepDone
            ? "is-done"
            : isStepRunning
              ? "is-running"
              : s.status === "failed"
                ? "is-failed"
                : "is-pending";
          const durDisplay = isStepRunning
            ? (s.duration_ms > 0 ? `已耗时 ${formatDurationFriendly(s.duration_ms)}` : `处理中 · 已等待 ${Math.max(1, Math.round((activeStepInfo ? activeStepInfo.elapsedMs : 0) / 1000))} 秒`)
            : formatDurationFriendly(s.duration_ms ?? 0);
          return `<tr class="${isStepRunning ? "step-row-running" : ""}">
            <td>
              <div class="step-name-cell">
                ${isStepRunning ? '<span class="rose-pulse-dot" aria-hidden="true"></span>' : ""}
                <span>${esc(formatStepName(s.step))}</span>
              </div>
            </td>
            <td><span class="step-chip ${stepChipClass}">${isStepRunning ? '<span class="rose-pulse-dot is-mini" aria-hidden="true"></span>' : ""}${esc(formatStepStatus(s.status))}</span></td>
            <td class="num">${esc(durDisplay)}</td>
            <td class="num">${esc(s.tokens || 0)}</td>
            <td>${esc(callSummary)}</td>
          </tr>`;
        }).join("");

        const activeRowHtml = shouldAppendActiveRow
          ? `<tr class="step-row-running">
              <td>
                <div class="step-name-cell">
                  <span class="rose-pulse-dot" aria-hidden="true"></span>
                  <span>${esc(activeStepInfo.label)}</span>
                </div>
              </td>
              <td><span class="step-chip is-running"><span class="rose-pulse-dot is-mini" aria-hidden="true"></span>进行中</span></td>
              <td class="num">已等待 ${Math.max(1, Math.round(activeStepInfo.elapsedMs / 1000))} 秒 · 请稍候</td>
              <td class="num">—</td>
              <td class="subtle">正在执行中…</td>
            </tr>`
          : "";

        stepsEl.innerHTML = `<table>
          <thead><tr><th>步骤</th><th>状态</th><th>耗时</th><th>Token</th><th>模型观测</th></tr></thead>
          <tbody>${rowsHtml}${activeRowHtml}</tbody>
        </table>`;
      } else {
        stepsEl.innerHTML = "";
      }
    }
  }

  // =========================================================================
  // 8. 阶段 4｜全屏沉浸式看板、交付文案与四大闭环预留入口
  // =========================================================================
  async function ensureBoardRendered(run) {
    const resultCard = $("resultCard");
    const boardFrame = $("boardFrame");
    const guideTip = $("guideTip");
    const deliverable = $("deliverable");

    if (!canOpenBoard(run)) {
      if (resultCard) resultCard.style.display = "none";
      return;
    }

    if (resultCard) resultCard.style.display = "block";
    const res = run.result || {};
    if (guideTip) guideTip.textContent = res.guide_tip || "";
    if (deliverable) {
      deliverable.innerHTML = res.final_deliverable
        ? mdLite(res.final_deliverable)
        : "<p class='muted'>本轮未返回独立 Markdown 文案，请在执行看板中查看完整方案。</p>";
    }

    if (!boardFrame) return;
    if (res.dashboard_html) {
      if (lastLoadedBoardRunId !== run.id || !boardFrame.srcdoc) {
        boardFrame.srcdoc = res.dashboard_html;
        lastLoadedBoardRunId = run.id;
      }
      return;
    }

    // 员工态仅有 board_available=true 时，仅在此处（status===success）按需拉取 /board HTML
    if (lastLoadedBoardRunId === run.id && boardFrame.srcdoc) return;
    try {
      const resp = await fetch("/api/runs/" + run.id + "/board", {
        headers: token ? { Authorization: "Bearer " + token } : {},
      });
      if (resp.ok) {
        const html = await resp.text();
        boardFrame.srcdoc = html;
        lastLoadedBoardRunId = run.id;
      } else if (resp.status === 401) {
        fallbackToAuth("expired", "会话已失效，请重新登录后查看看板。");
      } else {
        boardFrame.srcdoc = "";
      }
    } catch (_e) {
      // 网络波动保持现有展示
    }
  }

  function setStage4SubView(view) {
    const boardPane = $("boardPane");
    const delivCard = $("deliverableCard");
    const tabs = $("stage4ViewTabs");
    if (tabs) {
      tabs.querySelectorAll("button").forEach((b) => {
        b.classList.toggle("on", b.dataset.view === view);
      });
    }
    if (boardPane) boardPane.style.display = view === "board" ? "block" : "none";
    if (delivCard) delivCard.style.display = view === "deliverable" ? "block" : "none";
  }

  function enterBoardFullscreen() {
    const card = $("resultCard");
    const txt = $("fullscreenBtnText");
    if (!card) return;
    isBoardFullscreen = true;
    card.classList.add("board-overlay-active");
    if (txt) txt.textContent = "退出沉浸";
  }

  function exitBoardFullscreen() {
    const card = $("resultCard");
    const txt = $("fullscreenBtnText");
    if (!card) return;
    isBoardFullscreen = false;
    card.classList.remove("board-overlay-active");
    if (txt) txt.textContent = "全屏沉浸";
  }

  function jumpToBoardRetroFill() {
    const notice = $("closedLoopNotice");
    const boardFrame = $("boardFrame");

    // 若当前停留在「完整交付文案」子视图，先切回执行看板以便可见滚动
    setStage4SubView("board");

    if (!boardFrame || !boardFrame.srcdoc) {
      if (notice) {
        notice.innerHTML = renderNoticeHtml(
          "info",
          "<b>看板尚未就绪</b>：请等待下方执行看板加载完成后，再点击「复盘回填」跳转至运营复盘表。"
        );
      }
      return;
    }

    let doc = null;
    try {
      doc = boardFrame.contentDocument;
    } catch (_e) {
      doc = null;
    }

    if (!doc || !doc.body || doc.readyState === "loading") {
      if (notice) {
        notice.innerHTML = renderNoticeHtml(
          "info",
          "<b>看板仍在渲染中</b>：请稍候片刻待看板加载完成后再点击「复盘回填」。"
        );
      }
      return;
    }

    const opsBtn = doc.querySelector('[data-view-btn="ops"]');
    const hasReviewAnchor = Boolean(doc.querySelector("#reviewCard") || doc.querySelector("#s10"));
    if (!opsBtn && !hasReviewAnchor) {
      if (notice) {
        notice.innerHTML = renderNoticeHtml(
          "info",
          "<b>当前看板暂不含运营复盘表</b>：大盘趋势速览仅输出商品销量榜，无复盘回填区块。"
        );
      }
      return;
    }

    // 先触发同源看板切换至「运营审核版」
    if (opsBtn) {
      opsBtn.click();
    }
    if (doc.body.getAttribute("data-view") !== "ops") {
      doc.body.setAttribute("data-view", "ops");
    }

    const raf = (boardFrame.contentWindow && typeof boardFrame.contentWindow.requestAnimationFrame === "function")
      ? boardFrame.contentWindow.requestAnimationFrame.bind(boardFrame.contentWindow)
      : window.requestAnimationFrame.bind(window);

    raf(() => {
      const target = doc.querySelector("#reviewCard") || doc.querySelector("#s10");
      if (!target) {
        if (notice) {
          notice.innerHTML = renderNoticeHtml(
            "info",
            "<b>未定位到复盘回填区</b>：当前看板未渲染运营复盘表，请稍候重试。"
          );
        }
        return;
      }

      const reduced = Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
      try {
        target.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" });
      } catch (_e) {
        target.scrollIntoView();
      }

      // 清理上一次残留高亮并短暂施加柔雾玫瑰紫高亮环，结束后完整恢复原内联样式
      if (retroHighlightTimer) {
        clearTimeout(retroHighlightTimer);
        retroHighlightTimer = null;
      }
      if (typeof retroHighlightRestore === "function") {
        retroHighlightRestore();
        retroHighlightRestore = null;
      }

      const prevTransition = target.style.transition;
      const prevBoxShadow = target.style.boxShadow;
      const prevBorderColor = target.style.borderColor;
      if (!reduced) {
        target.style.transition = "box-shadow 260ms ease, border-color 260ms ease";
      }
      target.style.borderColor = "#C23B6D";
      target.style.boxShadow = "0 0 0 4px rgba(194, 59, 109, 0.22), 0 12px 32px -8px rgba(124, 68, 184, 0.28)";

      retroHighlightRestore = () => {
        target.style.boxShadow = prevBoxShadow;
        target.style.borderColor = prevBorderColor;
        target.style.transition = prevTransition;
      };
      retroHighlightTimer = setTimeout(() => {
        if (typeof retroHighlightRestore === "function") {
          retroHighlightRestore();
          retroHighlightRestore = null;
        }
        retroHighlightTimer = null;
      }, 1800);

      if (notice) {
        notice.innerHTML = renderNoticeHtml(
          "ok",
          "已切换至「运营审核版」并定位到下方运营复盘表，可直接填写复盘数据并导出 CSV。"
        );
      }
    });
  }

  async function downloadJianyingPack(notice, plan = "all", edition = "professional") {
    const btn = $("downloadJianyingBtn");
    if (!btn || btn.disabled) return;
    const runId = currentRunId;
    if (!runId || !canOpenBoard(currentRun)) {
      notice.innerHTML = renderNoticeHtml("warn", "请先打开已通过终检的全案执行看板，再导出剪映工程包。");
      return;
    }

    const label = btn.querySelector("span");
    const original = label.textContent;
    btn.disabled = true;
    label.textContent = "打包中…";
    try {
      const edLabel = edition === "professional" ? "Pro 导演版（含免版权配乐音效 + 分镜提词占位卡）" : "极简骨架版";
      notice.innerHTML = renderNoticeHtml("info", `正在打包 ${esc(plan === "all" ? "A/B/C 三套" : ("方案 " + plan))} · ${edLabel}，请稍候…`);
      const res = await fetch(`/api/runs/${runId}/jianying-pack?plan=${encodeURIComponent(plan)}&edition=${encodeURIComponent(edition)}`, {
        headers: token ? { Authorization: "Bearer " + token } : {},
      });
      if (res.status === 401) {
        fallbackToAuth("expired", "会话已失效，请重新登录。");
        return;
      }
      if (!res.ok) {
        const error = await res.json().catch(() => null);
        if (currentRunId !== runId) return;
        const message = error?.detail?.code === "JIANYING_PACK_NOT_AVAILABLE"
          ? "本次运行尚未通过终检，暂时无法导出剪映工程包。"
          : res.status === 404 ? "运行记录不存在或无权访问，请重新打开看板。"
          : res.status === 403 ? "暂无导出权限，请先确认已修改初始密码。"
          : `剪映工程包导出失败（${res.status}），请稍后重试。`;
        notice.innerHTML = renderNoticeHtml("err", message);
        return;
      }
      let fname = `jianying-run-${runId}-${plan}.zip`;
      const cd = res.headers.get("Content-Disposition") || "";
      const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
      if (m) {
        try { fname = decodeURIComponent(m[1]); } catch (_e) { /* 保留回退名 */ }
      }
      const blob = await res.blob();
      if (currentRunId !== runId) return;
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = fname;
      setTimeout(() => URL.revokeObjectURL(a.href), 1500);
      a.click();
      notice.innerHTML = renderNoticeHtml(
        "ok",
        edition === "professional"
          ? "已下载 Pro 导演版剪映工程包！解压到桌面后双击「一键导入本机剪映.bat」，在剪映中右键分镜提词卡点「替换素材」即可成片。"
          : "已下载极简剪映骨架包，解压后请查看各方案的 README.md。"
      );
    } catch (_e) {
      if (currentRunId === runId) {
        notice.innerHTML = renderNoticeHtml("err", "剪映工程包下载失败，请检查网络或浏览器下载设置后重试。");
      }
    } finally {
      label.textContent = original;
      btn.disabled = false;
    }
  }

  function handleReservedAction(action) {
    const notice = $("closedLoopNotice");
    if (!notice) return;

    if (action === "partial_edit") {
      if (!currentRunId || !currentRun || currentRun.status !== "success") {
        notice.innerHTML = renderNoticeHtml("warn", "当前轮次尚未生成完成，请先等待生成成功后再发起局部改稿。");
        return;
      }
      notice.innerHTML = `
        <div class="glass-l2" style="padding:16px 18px;margin-top:10px;text-align:left">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:10px">
            <strong>局部改稿（改稿后自动触发价格/红线/违禁词终检并重渲看板）</strong>
            <button type="button" class="btn ghost small" id="peCloseBtn">收起</button>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px">
            <div>
              <label style="display:block;font-size:12px;margin-bottom:4px">改写目标</label>
              <select id="peTarget" style="width:100%">
                <option value="script">口播脚本（0-58s 分段口播）</option>
                <option value="template_a">剪辑方案 A（痛点实测流）</option>
                <option value="template_b">剪辑方案 B（成分拆解流）</option>
                <option value="template_c">剪辑方案 C（场景沉浸流）</option>
              </select>
            </div>
            <div>
              <label style="display:block;font-size:12px;margin-bottom:4px">定位小节（可选）</label>
              <input id="peSection" placeholder="如：0-3s钩子 / 痛点 / 结尾CTA（留空改整段）" style="width:100%">
            </div>
          </div>
          <label style="display:block;font-size:12px;margin-bottom:4px">微调要求（2~500 字）</label>
          <textarea id="peInstruction" rows="3" style="width:100%" placeholder="例：把 0-3 秒钩子改得更适合换季敏肌，语言更口语自然，保留商品原名与核实价格。"></textarea>
          <div style="display:flex;align-items:center;gap:10px;margin-top:10px">
            <button type="button" class="btn small" id="peSubmitBtn">提交局部改稿并复检</button>
            <span class="subtle" id="peHint">仅调用 1 次当前锁定模型，不重新拉取蝉妈妈数据（0 蝉妈妈积分）</span>
          </div>
          <div id="peResult" style="margin-top:10px"></div>
        </div>
      `;
      const closeBtn = $("peCloseBtn");
      if (closeBtn) closeBtn.onclick = () => { notice.innerHTML = ""; };
      const submitBtn = $("peSubmitBtn");
      if (submitBtn) {
        submitBtn.onclick = async () => {
          const target = $("peTarget") ? $("peTarget").value : "script";
          const section = $("peSection") ? $("peSection").value.trim() : "";
          const instruction = $("peInstruction") ? $("peInstruction").value.trim() : "";
          const peResult = $("peResult");
          if (instruction.length < 2) {
            if (peResult) peResult.innerHTML = renderNoticeHtml("err", "请填写至少 2 个字的微调要求。");
            return;
          }
          submitBtn.disabled = true;
          submitBtn.textContent = "改稿与复检中…";
          try {
            const resp = await api("/api/runs/" + currentRunId + "/partial-edit", {
              method: "POST",
              body: JSON.stringify({
                target,
                section: section || null,
                instruction,
              }),
            });
            const fixes = Array.isArray(resp.wording_fixes) && resp.wording_fixes.length
              ? `；自动替换提示词 ${resp.wording_fixes.length} 处` : "";
            const repairs = Array.isArray(resp.repairs) && resp.repairs.length
              ? `；价格纠偏 ${resp.repairs.length} 处` : "";
            const issues = Array.isArray(resp.issues) && resp.issues.length
              ? `<br><span class="subtle">合规提醒：${resp.issues.map(esc).join("；")}</span>` : "";
            if (peResult) {
              peResult.innerHTML = renderNoticeHtml(
                "ok",
                `<b>局部改稿已落库并完成终检</b>（累计改稿 ${resp.edit_history_count || 1} 次${fixes}${repairs}）。${issues}`
              );
            }
            const freshRun = await api("/api/runs/" + currentRunId);
            lastLoadedBoardRunId = null;
            renderRun(normalizeRun(freshRun, currentRunId), { autoRoute: false });
          } catch (e) {
            if (peResult) peResult.innerHTML = renderNoticeHtml("err", "改稿未通过：" + esc(e.message));
          } finally {
            submitBtn.disabled = false;
            submitBtn.textContent = "提交局部改稿并复检";
          }
        };
      }
    } else if (action === "compliance_review") {
      const res = (currentRun && currentRun.result) ? currentRun.result : {};
      const issues = Array.isArray(res.issues) ? res.issues : [];
      const repairs = Array.isArray(res.repairs) ? res.repairs : [];
      const summary = issues.length
        ? `后端终检提示 ${issues.length} 项：${issues.map(esc).join("；")}`
        : (repairs.length
            ? `后端终检已通过，价格自动修正 ${repairs.length} 项：${repairs.map(esc).join("；")}`
            : "后端合规终检已通过，未检出阻断类违禁词或红词项。");
      notice.innerHTML = renderNoticeHtml(
        issues.length ? "warn" : "ok",
        `<b>合规核对（当前展示后端终检结果）</b>：${summary}<br><span class="subtle">独立人工复核抽屉即将开放，前端不改写后端终检判定。</span>`
      );
    } else if (action === "jianying_export") {
      if (!currentRunId || !canOpenBoard(currentRun)) {
        notice.innerHTML = renderNoticeHtml("warn", "请先打开已通过终检的全案执行看板，再导出剪映工程包。");
        return;
      }
      notice.innerHTML = `
        <div class="glass-l2" style="padding:14px 16px;margin-top:10px;text-align:left">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px">
            <strong>选择剪映工程包规格（0 积分本地合成）</strong>
            <button type="button" class="btn ghost small" id="jyPanelCloseBtn">收起</button>
          </div>
          <p class="subtle" style="margin:0 0 10px">Pro 导演版内置 -15.5dB 免版权铺底配乐、卡点音效、防遮挡三轨花字字幕与分镜提词占位图，解压双击「一键导入本机剪映.bat」后右键替换实拍素材即可出片。</p>
          <div class="row" style="gap:8px;flex-wrap:wrap">
            <select id="jyEditionSelect" style="width:auto">
              <option value="professional" selected>Pro 导演填空版（含配乐音效 + 分镜提词卡 · 推荐）</option>
              <option value="legacy">极简无媒体骨架版（纯字幕时间轴）</option>
            </select>
            <select id="jyPlanSelect" style="width:auto">
              <option value="all" selected>一次导出 A + B + C 三套方案</option>
              <option value="A">仅方案 A（强钩子·痛点对比）</option>
              <option value="B">仅方案 B（成分质地测评）</option>
              <option value="C">仅方案 C（情绪故事·日常陪伴）</option>
            </select>
            <button type="button" class="btn small" id="jyConfirmExportBtn">立即打包下载 ZIP</button>
          </div>
        </div>`;
      if ($("jyPanelCloseBtn")) $("jyPanelCloseBtn").onclick = () => { notice.innerHTML = ""; };
      if ($("jyConfirmExportBtn")) {
        $("jyConfirmExportBtn").onclick = () => {
          const ed = $("jyEditionSelect") ? $("jyEditionSelect").value : "professional";
          const pl = $("jyPlanSelect") ? $("jyPlanSelect").value : "all";
          downloadJianyingPack(notice, pl, ed);
        };
      }
      return;
    } else if (action === "retro_fill") {
      jumpToBoardRetroFill();
    }
  }

  // =========================================================================
  // 9. 运行态总调度（renderRun / loadRun / pollRun / startRun）
  // =========================================================================
  function renderRun(run, opts = {}) {
    currentRunId = run.id;
    currentRun = run;

    // 更新员工本地历史索引
    if (!isAdmin) {
      saveStaffRunRecord({
        id: run.id,
        status: run.status,
        selection_mode: run.is_two_stage ? "two_stage" : "single_stage",
        updated_at: new Date().toISOString().slice(0, 16).replace("T", " "),
      });
    }

    // 严格遵守看板可见门禁：非 success 或 board_available=false 时隐藏看板
    if (!canOpenBoard(run)) {
      const resultCard = $("resultCard");
      if (resultCard) resultCard.style.display = "none";
      const delivCard = $("deliverableCard");
      if (delivCard) delivCard.style.display = "none";
      exitBoardFullscreen();
    }

    renderStage3(run);

    if (run.status === "awaiting_confirmation") {
      renderStage2(run);
      if (opts.autoRoute !== false) switchStage(2);
    } else if (run.status === "success" && canOpenBoard(run)) {
      ensureBoardRendered(run);
      if (opts.autoRoute !== false) switchStage(4);
    } else {
      if (opts.autoRoute !== false) switchStage(3);
    }
    updateStepper();
  }

  async function loadRun(id) {
    stopPolling();
    const runErr = $("runErr");
    if (runErr) runErr.innerHTML = "";
    try {
      const run = await fetchRunByRole(id);
      renderRun(run, { autoRoute: true });
      closeHistoryDrawer();
      if (run.status === "running") {
        pollRun(id);
      }
    } catch (e) {
      if (runErr) runErr.innerHTML = renderNoticeHtml("err", esc(e.message));
    }
  }

  function pollRun(id) {
    stopPolling();
    let pending = false;
    pollTimer = setInterval(async () => {
      const timer = pollTimer;
      if (pending) return;
      pending = true;
      try {
        const run = await fetchRunByRole(id);
        if (timer !== pollTimer) return;
        renderRun(run, { autoRoute: true });
        if (run.status !== "running") {
          stopPolling();
          resetRunBtn();
          loadHistory();
          loadChanmamaNote();
        }
      } catch (e) {
        if (e && (e.status === 401 || (e.status === 403 && e.code === "MUST_CHANGE_PASSWORD"))) {
          stopPolling();
        }
        // 临时网络波动不停止轮询；下一次读取最新进度。
      } finally {
        pending = false;
      }
    }, 1000);
  }

  async function startRun(body, opts = {}) {
    const runErr = $("runErr") || $("runErrInner");
    if (runErr) runErr.innerHTML = "";
    lastBody = body;
    lastBodyRunId = null;
    setRunBtnBusy(true, body);
    try {
      const r = await api("/api/runs", { method: "POST", body: JSON.stringify(body) });
      lastBodyRunId = r.run_id;
      runModeCache[r.run_id] = body.selection_mode;
      if (!isAdmin) {
        saveStaffRunRecord({
          id: r.run_id,
          status: r.status || "running",
          selection_mode: body.selection_mode,
          summary: (body.selection_criteria || body.category || "").slice(0, 28),
          updated_at: new Date().toISOString().slice(0, 16).replace("T", " "),
        });
      }
      const initialRun = normalizeRun({
        id: r.run_id,
        status: r.status || "running",
        selection_mode: body.selection_mode,
        board_available: false,
      }, r.run_id);
      renderRun(initialRun, { autoRoute: true });
      pollRun(r.run_id);
    } catch (e) {
      setRunBtnBusy(false);
      // 409 低余额二次确认：用户确认后带 "allow_low_credit":"1" 重发
      if (e.status === 409 && !opts.confirmed) {
        if (confirm(e.message + "\n\n确定仍要继续实时取数吗？")) {
          return startRun({ ...body, "allow_low_credit": "1" }, { confirmed: true });
        }
        if (runErr) {
          runErr.innerHTML = renderNoticeHtml("warn", "已取消。可勾选「复用本地缓存数据」或切换数据源模式后继续。");
        }
        return;
      }
      if (runErr) runErr.innerHTML = renderNoticeHtml("err", esc(e.message));
    }
  }

  // =========================================================================
  // 10. 历史记录抽屉（管理员 /api/runs，员工自动降级 localStorage）
  // =========================================================================
  function openHistoryDrawer() {
    const bd = $("historyBackdrop");
    const dr = $("historyDrawer");
    if (bd) bd.classList.add("is-open");
    if (dr) dr.classList.add("is-open");
    loadHistory();
  }

  function closeHistoryDrawer() {
    const bd = $("historyBackdrop");
    const dr = $("historyDrawer");
    if (bd) bd.classList.remove("is-open");
    if (dr) dr.classList.remove("is-open");
  }

  function renderHistoryItems(rows, isLocalFallback) {
    const listEl = $("historyList");
    const hintEl = $("historyHint");
    if (!listEl) return;

    if (hintEl) {
      hintEl.textContent = isLocalFallback
        ? "当前展示本机最近发起的轮次索引，点击可恢复对应阶段。"
        : "点击任意轮次可自动恢复至对应阶段（待定品 / 生成中 / 看板）。";
    }

    if (!rows.length) {
      listEl.innerHTML = `<p class="muted">暂无运行记录。</p>`;
      return;
    }

    listEl.innerHTML = rows.map((r) => {
      const label = getStatusLabel(r.status);
      const timeStr = (r.created_at || r.updated_at || "").slice(0, 16);
      const metaExtra = r.total_tokens !== undefined
        ? `${r.total_tokens || 0} Tokens`
        : (r.summary || (r.selection_mode === "two_stage" ? "两阶段人工定品" : "单阶段"));
      return `<div class="hist hist-item" data-id="${esc(r.id)}">
        <div class="hist-item-top">
          <span class="num">#${esc(r.id)} · ${esc(label)}</span>
          <span class="subtle num">${esc(timeStr)}</span>
        </div>
        <div class="hist-item-meta">${esc(metaExtra)}</div>
      </div>`;
    }).join("");

    listEl.querySelectorAll(".hist").forEach((el) => {
      el.onclick = () => loadRun(parseInt(el.dataset.id, 10));
    });
  }

  async function loadHistory() {
    const listEl = $("historyList");
    if (!listEl) return;

    if (!isAdmin) {
      renderHistoryItems(loadStaffRunRecords(), true);
      return;
    }

    try {
      const rows = await api("/api/runs?limit=20", { skipAuthFallback: false });
      renderHistoryItems(Array.isArray(rows) ? rows : [], false);
    } catch (e) {
      if (e && e.status === 403) {
        renderHistoryItems(loadStaffRunRecords(), true);
      } else {
        listEl.innerHTML = renderNoticeHtml("warn", "历史记录加载失败：" + esc(e.message));
      }
    }
  }

  // =========================================================================
  // 10b. V6 同步：29 三级美妆类目可搜索直达 & 本地商品池 0 积分抽屉
  // =========================================================================
  function renderSubCategoryBadge() {
    const badge = $("subCategoryBadge");
    if (!badge) return;
    if (!subCategory) {
      badge.style.display = "none";
      badge.innerHTML = "";
      return;
    }
    badge.style.display = "inline-flex";
    badge.innerHTML = `<span>已锁细分：${esc(subCategory)}</span><button type="button" id="clearSubCatBtn" title="清除细分锁定" aria-label="清除细分锁定">×</button>`;
    const clearBtn = $("clearSubCatBtn");
    if (clearBtn) {
      clearBtn.onclick = (e) => {
        e.stopPropagation();
        subCategory = "";
        renderSubCategoryBadge();
        renderTaxonomyGrid();
        saveDraft();
      };
    }
  }

  async function loadTaxonomy() {
    if (taxonomyTree) {
      renderTaxonomyGrid();
      return;
    }
    try {
      const data = await api("/api/chanmama/taxonomy");
      if (data && Array.isArray(data.branches)) {
        taxonomyTree = data;
        renderTaxonomyGrid();
      }
    } catch (_e) {
      // 静默降级，不影响主流程
    }
  }

  function selectTaxonomyTerm(term, branch) {
    subCategory = String(term || "").trim();
    const catEl = $("category");
    if (catEl && branch) {
      const formCat = branch.form_category || (branch.name === "护肤品" ? "美妆护肤" : branch.name === "彩妆/香水" ? "彩妆香氛" : "美妆全类");
      catEl.value = formCat;
      if (formCat !== "美妆全类") {
        slotState.category = { value: formCat, source: "user_override" };
      } else {
        slotState.category = { value: null, source: "unspecified" };
      }
      renderSlotCards();
    }
    const critEl = $("selection_criteria");
    if (critEl && !critEl.value.trim() && subCategory) {
      critEl.value = subCategory;
    }
    setStage1Split(true);
    renderSubCategoryBadge();
    renderTaxonomyGrid();
    saveDraft();
  }

  function renderTaxonomyGrid() {
    const grid = $("taxonomyLeafGrid");
    const searchEl = $("subCategorySearch");
    const toggleBtn = $("taxToggleAllBtn");
    if (!grid) return;

    const q = searchEl ? searchEl.value.trim().toLowerCase() : "";
    const shouldShow = Boolean(q) || taxExpanded || Boolean(taxSelectedBranch);
    if (toggleBtn) {
      toggleBtn.textContent = shouldShow && !q ? "收起类目" : "展开类目";
    }
    if (!shouldShow || !taxonomyTree || !Array.isArray(taxonomyTree.branches)) {
      grid.style.display = "none";
      return;
    }

    const chips = [];
    for (const branch of taxonomyTree.branches) {
      if (taxSelectedBranch && branch.name !== taxSelectedBranch) continue;
      const leaves = Array.isArray(branch.leaves) ? branch.leaves : [];
      for (const leaf of leaves) {
        const aliases = Array.isArray(leaf.aliases) ? leaf.aliases : [];
        const pains = Array.isArray(leaf.pain_points) ? leaf.pain_points : [];
        const scenes = Array.isArray(leaf.crowd_scenes) ? leaf.crowd_scenes : [];
        let matchedAlias = "";
        if (q) {
          const nameHit = leaf.name.toLowerCase().includes(q) || branch.name.toLowerCase().includes(q);
          const aliasHit = aliases.find((a) => String(a).toLowerCase().includes(q));
          const painHit = pains.find((p) => String(p).toLowerCase().includes(q)) || scenes.find((s) => String(s).toLowerCase().includes(q));
          if (!nameHit && !aliasHit && !painHit) continue;
          if (aliasHit && aliasHit !== leaf.name) matchedAlias = aliasHit;
          else if (painHit) matchedAlias = painHit;
        }
        const pickTerm = matchedAlias && aliases.includes(matchedAlias) ? matchedAlias : leaf.name;
        const isSel = subCategory && (subCategory === leaf.name || subCategory === pickTerm);
        const strictTag = leaf.compliance_strict ? `<span class="tax-strict">严审资质</span>` : "";
        const hitTag = matchedAlias
          ? `<span class="tax-hit">· 命中「${esc(matchedAlias)}」</span>`
          : "";
        chips.push(
          `<button type="button" class="tax-leaf-chip ${isSel ? "is-selected" : ""}" data-tax-pick="${esc(pickTerm)}" data-tax-bname="${esc(branch.name)}" title="${esc(branch.name)} → ${esc(leaf.name)}${aliases.length ? "（涵盖：" + esc(aliases.slice(0, 8).join("、")) + "）" : ""}">` +
          `<span>${esc(leaf.name)}</span>${hitTag}${strictTag}` +
          `</button>`
        );
      }
    }

    grid.style.display = "flex";
    if (!chips.length) {
      grid.innerHTML = `<span class="subtle">未匹配到对应美妆三级类目，可直接输入大白话由系统解析。</span>`;
      return;
    }
    grid.innerHTML = chips.join("");
    grid.querySelectorAll("[data-tax-pick]").forEach((btn) => {
      btn.onclick = () => {
        const term = btn.dataset.taxPick || "";
        const bname = btn.dataset.taxBname || "";
        const branch = taxonomyTree.branches.find((b) => b.name === bname) || null;
        selectTaxonomyTerm(term, branch);
      };
    });
  }

  function openPoolDrawer() {
    closeHistoryDrawer();
    const bd = $("poolBackdrop");
    const dr = $("poolDrawer");
    if (bd) bd.classList.add("is-open");
    if (dr) dr.classList.add("is-open");
    loadLocalPool(false);
  }

  function closePoolDrawer() {
    const bd = $("poolBackdrop");
    const dr = $("poolDrawer");
    if (bd) bd.classList.remove("is-open");
    if (dr) dr.classList.remove("is-open");
  }

  function parseRateNumeric(val) {
    if (val === null || val === undefined || val === "") return 0;
    if (typeof val === "number") return val > 0 && val < 1 ? val * 100 : val;
    const m = String(val).match(/(\d+(?:\.\d+)?)/);
    if (!m) return 0;
    const n = Number(m[1]);
    return String(val).includes("%") ? n : (n > 0 && n < 1 ? n * 100 : n);
  }

  async function loadLocalPool(force = false) {
    const listEl = $("poolList");
    const hintEl = $("poolMetaHint");
    if (!listEl) return;
    if (!poolSnapshot || force) {
      listEl.innerHTML = `<p class="muted">正在读取本机历史缓存商品池（0 积分）…</p>`;
      try {
        poolSnapshot = await api("/api/chanmama/pool");
      } catch (e) {
        listEl.innerHTML = renderNoticeHtml("warn", "本地商品池读取失败：" + esc(e.message));
        return;
      }
    }
    if (hintEl && poolSnapshot && poolSnapshot.note) {
      hintEl.textContent = poolSnapshot.note;
    }
    renderPoolList();
  }

  function renderPoolList() {
    const listEl = $("poolList");
    if (!listEl) return;
    const all = (poolSnapshot && Array.isArray(poolSnapshot.products)) ? poolSnapshot.products : [];
    if (!all.length) {
      listEl.innerHTML = `<div class="glass-l2" style="padding:14px"><p class="muted" style="margin:0">${esc((poolSnapshot && poolSnapshot.note) || "暂无本地真实历史商品缓存。")}</p></div>`;
      return;
    }
    const kw = ($("poolKeywordInput") ? $("poolKeywordInput").value.trim().toLowerCase() : "");
    const branch = ($("poolBranchSelect") ? $("poolBranchSelect").value : "");
    const minComm = Number($("poolMinCommInput") && $("poolMinCommInput").value ? $("poolMinCommInput").value : 0);

    const filtered = all.filter((p) => {
      if (branch) {
        const bList = Array.isArray(p.taxonomy_branches) ? p.taxonomy_branches : [];
        if (!bList.includes(branch) && !String(p.category || "").includes(branch)) return false;
      }
      if (minComm > 0) {
        const bestRate = Math.max(
          parseRateNumeric(p.public_commission_rate),
          parseRateNumeric(p.activity_commission_rate),
          parseRateNumeric(p.commission_rate)
        );
        if (bestRate < minComm) return false;
      }
      if (kw) {
        const hay = [
          p.title, p.brand, p.shop_name, p.category,
          ...(Array.isArray(p.taxonomy_leaves) ? p.taxonomy_leaves : []),
        ].filter(Boolean).join(" ").toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });

    const summaryHtml = `<div class="subtle num" style="margin-bottom:8px">当前筛出 <b>${filtered.length}</b> / ${all.length} 件真实缓存商品 · 点击「0分带入重筛」自动勾选复用本地缓存</div>`;
    if (!filtered.length) {
      listEl.innerHTML = summaryHtml + `<p class="muted">没有命中当前筛选条件的缓存商品，请放宽关键词或最低佣金。</p>`;
      return;
    }

    listEl.innerHTML = summaryHtml + filtered.slice(0, 60).map((p, idx) => {
      const title = p.title || p.full_name || `缓存商品 #${idx + 1}`;
      const priceVal = hasNonEmptyValue(p.actual_price) ? `¥${p.actual_price}` : (hasNonEmptyValue(p.price) ? `¥${p.price}` : "价格待核");
      const pubComm = formatRateDisplay(p.public_commission_rate || p.commission_rate);
      const actComm = hasNonEmptyValue(p.activity_commission_rate) ? formatRateDisplay(p.activity_commission_rate) : "";
      const sales7d = p.sales_amount_7d || p.period_sales_amount || "—";
      const leafLabel = (Array.isArray(p.taxonomy_leaves) && p.taxonomy_leaves[0]) || p.category || "美妆";
      return `<div class="pool-card">
        <div class="pool-card-title">${esc(title)}</div>
        <div class="pool-card-badges num">
          <span class="pool-pill">${esc(leafLabel)}</span>
          <span class="pool-pill">参考价 ${esc(priceVal)}</span>
          <span class="pool-pill is-comm">公开佣金 ${esc(pubComm)}</span>
          ${actComm && actComm !== "—" ? `<span class="pool-pill is-comm">高佣 ${esc(actComm)}</span>` : ""}
          <span class="pool-pill">销额 ${esc(sales7d)}</span>
        </div>
        <div class="row" style="justify-content:space-between;margin-top:8px">
          <span class="subtle">${esc(p.brand ? "品牌：" + p.brand : (p.shop_name || ""))}</span>
          <button type="button" class="btn ghost small" data-pool-idx="${idx}">0分带入重筛</button>
        </div>
      </div>`;
    }).join("");

    listEl.querySelectorAll("[data-pool-idx]").forEach((btn) => {
      btn.onclick = () => {
        const item = filtered[Number(btn.dataset.poolIdx)];
        if (!item) return;
        const leaf = (Array.isArray(item.taxonomy_leaves) && item.taxonomy_leaves[0]) || "";
        const branchName = (Array.isArray(item.taxonomy_branches) && item.taxonomy_branches[0]) || "";
        const queryTitle = (item.brand ? item.brand + " " : "") + (leaf || (item.title || "").slice(0, 18));
        if ($("chatRequest")) $("chatRequest").value = `从本地缓存池挑品：${queryTitle}`;
        if ($("selection_criteria")) $("selection_criteria").value = item.brand || leaf || (item.title || "").slice(0, 16);
        if (leaf) subCategory = leaf;
        if ($("category")) {
          $("category").value = branchName === "护肤品" ? "美妆护肤" : branchName === "彩妆/香水" ? "彩妆香氛" : "美妆全类";
        }
        if ($("reuseCache")) $("reuseCache").checked = true;
        setStage1Split(true);
        renderSubCategoryBadge();
        renderSlotCards();
        saveDraft();
        closePoolDrawer();
        switchStage(1);
        const parseNote = $("parseNote");
        if (parseNote) {
          parseNote.innerHTML = renderNoticeHtml(
            "ok",
            `已从本地商品池带入「<b>${esc((item.title || "").slice(0, 28))}</b>」条件，并自动开启<b>复用本地缓存数据（0 蝉妈妈积分）</b>，可直接点击下方「生成内容」进入定品。`
          );
        }
      };
    });
  }

  function relaxAndRerunZeroCredit() {
    try {
      const bodyMatchesCurrent = Boolean(
        lastBody && (!currentRun || !lastBodyRunId || String(lastBodyRunId) === String(currentRun.id))
      );
      if (bodyMatchesCurrent) restoreBodyToStage1(lastBody);
      else if (currentRun) restoreRunToStage1(currentRun);
      else if (lastBody) restoreBodyToStage1(lastBody);
    } catch (_e) {
      // 忽略还原异常
    }
    const commEl = $("filter_min_commission");
    if (commEl && commEl.value.trim()) {
      const cur = Number(commEl.value);
      commEl.value = Number.isFinite(cur) && cur > 15 ? String(Math.max(10, cur - 5)) : "";
      syncSlotFromForm("min_commission", commEl.value ? "user_override" : "unspecified");
    }
    const salesEl = $("filter_min_sales");
    if (salesEl && salesEl.value.trim()) {
      salesEl.value = "";
      syncSlotFromForm("min_sales", "unspecified");
    }
    const priceEl = $("filter_price_range");
    if (priceEl && priceEl.value.trim()) {
      priceEl.value = "";
      priceIsDefault = false;
      syncSlotFromForm("price_range", "unspecified");
    }
    if ($("reuseCache")) $("reuseCache").checked = true;
    renderSlotCards();
    saveDraft();
    startRun(collectForm());
  }

  // =========================================================================
  // 10c. Step 2.5B：阶段 1 居中多轮聊天 ↔ 左右分屏 & 增量改参
  // =========================================================================
  function applyStage1SplitClass() {
    const shell = $("stage1Shell");
    const toggleBtn = $("toggleSplitBtn");
    if (shell) {
      shell.classList.toggle("stage1-split", Boolean(isSplitMode));
      shell.classList.toggle("stage1-center", !isSplitMode);
    }
    if (toggleBtn) {
      toggleBtn.textContent = isSplitMode ? "收起参数" : "展开参数";
    }
  }

  function setStage1Split(split) {
    isSplitMode = Boolean(split);
    applyStage1SplitClass();
    saveDraft();
  }

  function formatBubbleHtml(text) {
    return esc(text || "")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\n/g, "<br>");
  }

  function renderChatStream() {
    const stream = $("chatStream");
    if (!stream) return;
    const welcomeHtml = `<div class="chat-msg is-assistant">
      <div class="chat-bubble">
        嗨！我是您的<strong>美妆带货选品顾问</strong>。您可以像平时聊选题一样，问我近期美妆大盘趋势、达人起号方向，或直接告诉我「想带什么品、预算、佣金门槛」——聊到具体选品时会自动展开右侧条件卡，核对后再点「生成内容」（聊天全程 0 蝉妈妈积分）。
      </div>
    </div>`;

    const historyHtml = chatHistory.map((m, idx) => {
      const isUser = m.role === "user";
      const exploreBtn = (!isUser && m.intent === "explore")
        ? `<button type="button" class="explore-to-select-btn" data-explore-idx="${idx}">
             <span>按此方向进入选品 →</span>
           </button>`
        : "";
      return `<div class="chat-msg ${isUser ? "is-user" : "is-assistant"}">
        <div class="chat-bubble">${formatBubbleHtml(m.content)}</div>
        ${exploreBtn}
      </div>`;
    }).join("");

    const typingHtml = chatBusy
      ? `<div class="chat-msg is-assistant"><div class="chat-bubble muted">顾问正在思考…</div></div>`
      : "";

    stream.innerHTML = welcomeHtml + historyHtml + typingHtml;
    stream.scrollTop = stream.scrollHeight;

    stream.querySelectorAll("[data-explore-idx]").forEach((btn) => {
      btn.onclick = () => {
        const msg = chatHistory[Number(btn.dataset.exploreIdx)];
        setStage1Split(true);
        if (msg && msg.params && typeof msg.params === "object") {
          applyIncrementalChatParams(msg.params, { respectManualLock: true });
        }
      };
    });

    const turnHint = $("chatTurnHint");
    if (turnHint) {
      const turns = Math.ceil(chatHistory.filter((m) => m.role === "user").length);
      turnHint.textContent = turns > 0
        ? `当前对话第 ${Math.min(turns, 10)} / 10 轮（自动滑动保留最近 10 轮）· 按 Enter 发送`
        : "保留最近 10 轮上下文 · 按 Enter 发送（Shift+Enter 换行）";
    }
  }

  function applyIncrementalChatParams(inc, { respectManualLock = true } = {}) {
    if (!inc || typeof inc !== "object") return;
    const updatedKeys = new Set();

    // 1) 全量重置或指定槽位重置
    if (inc.reset_selection_all) {
      manualEditedSlots.clear();
      CORE_SLOTS.forEach((def) => {
        const el = $(def.inputId);
        if (el) el.value = def.key === "category" ? "美妆全类" : "";
        slotState[def.key] = { value: null, source: "unspecified" };
        updatedKeys.add(def.key);
      });
      subCategory = "";
      priceIsDefault = false;
      renderSubCategoryBadge();
    } else if (Array.isArray(inc.reset_selection_slots)) {
      inc.reset_selection_slots.forEach((slotKey) => {
        const def = CORE_SLOTS.find((s) => s.key === slotKey);
        if (!def) return;
        manualEditedSlots.delete(slotKey);
        const el = $(def.inputId);
        if (el) el.value = slotKey === "category" ? "美妆全类" : "";
        slotState[slotKey] = { value: null, source: "unspecified" };
        if (slotKey === "category") {
          subCategory = "";
          renderSubCategoryBadge();
        }
        updatedKeys.add(slotKey);
      });
    }

    // 2) 细分类目与二级大类增量更新（如“不要面霜要防晒”只改品类，不冲掉预算和佣金）
    const hasCatChange = Object.prototype.hasOwnProperty.call(inc, "category") || Object.prototype.hasOwnProperty.call(inc, "sub_category");
    if (hasCatChange && (!respectManualLock || !manualEditedSlots.has("category") || inc.sub_category)) {
      if (typeof inc.sub_category === "string") {
        subCategory = inc.sub_category;
        renderSubCategoryBadge();
      }
      if (inc.category) {
        const catEl = $("category");
        const explicit = inc.category_explicit === "1" || inc.category === "彩妆香氛" || inc.category === "美妆护肤";
        const formCat = inc.category === "彩妆香氛" ? "彩妆香氛" : (inc.category === "美妆护肤" && inc.category_explicit === "1" ? "美妆护肤" : "美妆全类");
        if (catEl) catEl.value = formCat;
        if ($("target_categories") && inc.target_categories) $("target_categories").value = inc.target_categories;
        slotState.category = (explicit && formCat !== "美妆全类")
          ? { value: formCat, source: "user_override" }
          : { value: null, source: "unspecified" };
        updatedKeys.add("category");
      }
    }

    // 3) 其余 5 个核心槽位增量更新（未在本轮提及的槽位保持原值，达人手动锁定的未提及槽位严格保留）
    const slotMapping = [
      { slot: "price_range", param: "filter_price_range" },
      { slot: "efficacy", param: "filter_efficacy" },
      { slot: "min_commission", param: "filter_min_commission" },
      { slot: "min_sales", param: "filter_min_sales" },
      { slot: "scenario", param: "selection_scenario" },
    ];
    for (const { slot, param } of slotMapping) {
      if (!Object.prototype.hasOwnProperty.call(inc, param)) continue;
      const newVal = String(inc[param] ?? "").trim();
      if (!newVal) continue;
      const def = CORE_SLOTS.find((s) => s.key === slot);
      if (def && $(def.inputId)) {
        $(def.inputId).value = newVal;
      }
      if (slot === "price_range") priceIsDefault = false;
      slotState[slot] = { value: newVal, source: "user_override" };
      updatedKeys.add(slot);
    }

    // 4) 其它辅助字段增量同步
    ["selection_criteria", "reference_brand", "filter_sales_period", "product_rank", "video_rank", "rank_period", "benchmark_1", "benchmark_2", "benchmark_3", "finished_video"].forEach((k) => {
      if (inc[k] && $(k)) {
        $(k).value = String(inc[k]);
      }
    });

    recentlyUpdatedSlots = updatedKeys;
    renderSlotCards();
    syncSelectionModeControl();
    saveDraft();
    if (updatedKeys.size) {
      setTimeout(() => {
        recentlyUpdatedSlots = new Set();
        document.querySelectorAll(".slot-card.is-updated").forEach((el) => el.classList.remove("is-updated"));
      }, 1700);
    }
  }

  async function sendChatMessage(textOverride) {
    if (chatBusy) return;
    const chatEl = $("chatRequest");
    const rawText = typeof textOverride === "string" ? textOverride.trim() : (chatEl ? chatEl.value.trim() : "");
    if (!rawText) return;

    chatHistory.push({ role: "user", content: rawText });
    if (chatHistory.length > MAX_CHAT_MESSAGES) {
      chatHistory = chatHistory.slice(-MAX_CHAT_MESSAGES);
    }
    if (chatEl && typeof textOverride !== "string") {
      chatEl.value = "";
    }
    lastParsedChatText = "";
    chatBusy = true;
    const sendBtn = $("chatSendBtn");
    if (sendBtn) sendBtn.disabled = true;
    renderChatStream();

    try {
      const payloadMessages = chatHistory
        .slice(-MAX_CHAT_MESSAGES)
        .map((m) => ({ role: m.role, content: m.content }));
      const res = await api("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          messages: payloadMessages,
          current_params: collectForm(),
          in_split_mode: isSplitMode,
        }),
      });
      const reply = res.reply || "收到，我们继续完善选品方向。";
      const intent = res.intent || "chat";
      const extracted = (res.extracted_params && typeof res.extracted_params === "object") ? res.extracted_params : {};

      chatHistory.push({ role: "assistant", content: reply, intent, params: extracted });
      if (chatHistory.length > MAX_CHAT_MESSAGES) {
        chatHistory = chatHistory.slice(-MAX_CHAT_MESSAGES);
      }

      if (intent === "select") {
        setStage1Split(true);
        applyIncrementalChatParams(extracted, { respectManualLock: true });
      }
    } catch (e) {
      chatHistory.push({
        role: "assistant",
        content: "网络或模型响应稍慢，您也可以直接点「展开参数」核对右侧条件卡片（" + (e.message || "请求异常") + "）。",
        intent: "chat",
        params: {},
      });
    } finally {
      chatBusy = false;
      if (sendBtn) sendBtn.disabled = false;
      renderChatStream();
      saveDraft();
    }
  }

  function startNewChatSession() {
    chatHistory = [];
    manualEditedSlots.clear();
    recentlyUpdatedSlots = new Set();
    subCategory = "";
    priceIsDefault = false;
    lastParsedChatText = "";
    CORE_SLOTS.forEach((def) => {
      const el = $(def.inputId);
      if (el) el.value = def.key === "category" ? "美妆全类" : "";
      slotState[def.key] = { value: null, source: "unspecified" };
    });
    if ($("selection_criteria")) $("selection_criteria").value = "";
    if ($("chatRequest")) $("chatRequest").value = "";
    if ($("parseNote")) $("parseNote").innerHTML = "";
    if ($("runErr")) $("runErr").innerHTML = "";
    renderSubCategoryBadge();
    renderSlotCards();
    renderChatStream();
    setStage1Split(false);
  }

  // =========================================================================
  // 11. 事件绑定（全部加 DOM 守卫）
  // =========================================================================
  function bindEvents() {
    // 顶部四阶段步进导航
    [1, 2, 3, 4].forEach((n) => {
      const btn = $("stepNav" + n);
      if (btn) btn.onclick = () => switchStage(n);
    });

    // 返回阶段 1 快捷按钮（新建需求 / 微调条件）
    ["backToStage1From2Btn", "backToStage1From3Btn", "backToStage1From4Btn"].forEach((id) => {
      const btn = $(id);
      if (btn) btn.onclick = () => switchStage(1);
    });
    const tuneBackBtn = $("tuneBackBtn");
    if (tuneBackBtn) {
      tuneBackBtn.onclick = () => {
        try {
          const bodyMatchesCurrent = Boolean(
            lastBody && (!currentRun || !lastBodyRunId || String(lastBodyRunId) === String(currentRun.id))
          );
          if (bodyMatchesCurrent) {
            restoreBodyToStage1(lastBody);
          } else if (currentRun) {
            restoreRunToStage1(currentRun);
          } else if (lastBody) {
            restoreBodyToStage1(lastBody);
          }
        } catch (_e) {
          // 还原条件异常时不阻断切回阶段 1
        }
        setStage1Split(true);
        switchStage(1);
      };
    }

    const goToBoardBtn = $("goToBoardBtn");
    if (goToBoardBtn) goToBoardBtn.onclick = () => switchStage(4);

    // 历史抽屉开关
    const histToggle = $("historyToggleBtn");
    if (histToggle) histToggle.onclick = openHistoryDrawer;
    const histClose = $("historyCloseBtn");
    if (histClose) histClose.onclick = closeHistoryDrawer;
    const histBackdrop = $("historyBackdrop");
    if (histBackdrop) histBackdrop.onclick = closeHistoryDrawer;

    // 本地商品池（0 积分二次筛洗）抽屉开关与筛选联动
    ["poolToggleBtn", "stage1PoolBtn", "stage2PoolBtn", "stage3PoolBtn"].forEach((id) => {
      const btn = $(id);
      if (btn) btn.onclick = openPoolDrawer;
    });
    const poolClose = $("poolCloseBtn");
    if (poolClose) poolClose.onclick = closePoolDrawer;
    const poolBackdrop = $("poolBackdrop");
    if (poolBackdrop) poolBackdrop.onclick = closePoolDrawer;
    const poolRefresh = $("poolRefreshBtn");
    if (poolRefresh) poolRefresh.onclick = () => loadLocalPool(true);
    ["poolKeywordInput", "poolMinCommInput"].forEach((id) => {
      const el = $(id);
      if (el) el.addEventListener("input", renderPoolList);
    });
    const poolBranch = $("poolBranchSelect");
    if (poolBranch) poolBranch.addEventListener("change", renderPoolList);

    // 一键放宽门槛并复用本机缓存重筛（0 蝉妈妈积分）
    const relaxBtn = $("relaxRerunBtn");
    if (relaxBtn) relaxBtn.onclick = relaxAndRerunZeroCredit;

    // 29 三级美妆类目可搜索选择器联动
    const subSearch = $("subCategorySearch");
    if (subSearch) {
      subSearch.addEventListener("input", () => renderTaxonomyGrid());
      subSearch.addEventListener("focus", () => {
        if (!taxonomyTree) loadTaxonomy();
      });
    }
    const taxToggleAll = $("taxToggleAllBtn");
    if (taxToggleAll) {
      taxToggleAll.onclick = () => {
        taxExpanded = !taxExpanded;
        if (!taxExpanded && subSearch) subSearch.value = "";
        renderTaxonomyGrid();
      };
    }
    const taxBranchTabs = $("taxonomyBranchTabs");
    if (taxBranchTabs) {
      taxBranchTabs.querySelectorAll("[data-tax-branch]").forEach((btn) => {
        btn.onclick = () => {
          taxSelectedBranch = btn.dataset.taxBranch || "";
          if (taxSelectedBranch) taxExpanded = true;
          taxBranchTabs.querySelectorAll(".tax-tab").forEach((b) => b.classList.toggle("is-on", b === btn));
          renderTaxonomyGrid();
        };
      });
    }

    // 示例短句胶囊点击：直接发起顾问对话（咨询句进 explore 气泡，选品句自动左右分屏）
    const chips = $("promptChips");
    if (chips) {
      chips.querySelectorAll("[data-sample]").forEach((btn) => {
        btn.onclick = () => {
          const sample = btn.dataset.sample || "";
          if (sample) sendChatMessage(sample);
        };
      });
    }

    // Step 2.5B：发送对话、回车发送、开启新对话、手动展开/收起右侧参数面板
    const chatSendBtn = $("chatSendBtn");
    if (chatSendBtn) {
      chatSendBtn.onclick = () => sendChatMessage();
    }
    const chatInputEl = $("chatRequest");
    if (chatInputEl) {
      chatInputEl.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
          e.preventDefault();
          sendChatMessage();
        }
      });
    }
    const newChatBtn = $("newChatBtn");
    if (newChatBtn) {
      newChatBtn.onclick = startNewChatSession;
    }
    const toggleSplitBtn = $("toggleSplitBtn");
    if (toggleSplitBtn) {
      toggleSplitBtn.onclick = () => setStage1Split(!isSplitMode);
    }

    // 阶段 1 草稿实时保存（切去后台管理再返回时不丢条件）
    const stage1El = $("stage1");
    if (stage1El) {
      stage1El.addEventListener("input", saveDraft);
      stage1El.addEventListener("change", saveDraft);
    }
    const adminLinkEl = $("adminLink");
    if (adminLinkEl) {
      adminLinkEl.addEventListener("click", saveDraft);
    }

    // 表单字段变更双向同步到 6 张槽位确认卡
    CORE_SLOTS.forEach((def) => {
      const el = $(def.inputId);
      if (!el) return;
      const evt = el.tagName === "SELECT" ? "change" : "input";
      el.addEventListener(evt, () => {
        if (def.key === "price_range") priceIsDefault = false;
        if (String(el.value || "").trim() && el.value !== "美妆全类") {
          manualEditedSlots.add(def.key);
        } else {
          manualEditedSlots.delete(def.key);
        }
        syncSlotFromForm(def.key, "user_override");
        renderSlotCards();
      });
    });

    // query_scope 与 selection_mode 联动（trend 自动回退 single_stage 避免 422）
    const scopeEl = $("query_scope");
    if (scopeEl) scopeEl.addEventListener("change", syncSelectionModeControl);
    const modeEl = $("selection_mode");
    if (modeEl) modeEl.addEventListener("change", syncSelectionModeControl);

    // 自然语言提取参数（每次提取新句子时先清空上一轮残留的筛选门槛，避免旧门槛如 45% 粘连到新句子）
    const parseBtn = $("parseBtn");
    async function extractChatParams({ quiet = false } = {}) {
      const chatEl = $("chatRequest");
      const parseNote = $("parseNote");
      const text = chatEl ? chatEl.value.trim() : "";
      if (text.length < 2) {
        if (!quiet && parseNote) parseNote.innerHTML = renderNoticeHtml("err", "请先输入一句话选品需求。");
        return false;
      }
      if (parseBtn) {
        parseBtn.disabled = true;
        parseBtn.textContent = "提取中…";
      }
      const resetParseBtn = () => {
        if (!parseBtn) return;
        parseBtn.disabled = false;
        parseBtn.innerHTML = `<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/></svg><span>提取参数</span>`;
      };
      try {
        const r = await api("/api/parse-request", { method: "POST", body: JSON.stringify({ text }) });
        const p = r.params || {};
        const fieldMap = {
          selection_criteria: "selection_criteria",
          reference_brand: "reference_brand",
          target_categories: "target_categories",
          filter_sales_period: "filter_sales_period",
          filter_price_range: "filter_price_range",
          filter_efficacy: "filter_efficacy",
          filter_min_commission: "filter_min_commission",
          filter_min_sales: "filter_min_sales",
          selection_scenario: "selection_scenario",
          benchmark_1: "benchmark_1",
          benchmark_2: "benchmark_2",
          benchmark_3: "benchmark_3",
          finished_video: "finished_video",
          product_rank: "product_rank",
          query_scope: "query_scope",
          audience_stage: "audience_stage",
          video_rank: "video_rank",
          rank_period: "rank_period",
        };
        const emptyFallbacks = {
          target_categories: "美妆护肤, 彩妆香氛",
          query_scope: "selection",
          audience_stage: "newbie",
        };
        let filled = 0;
        for (const [key, id] of Object.entries(fieldMap)) {
          const el = $(id);
          if (!el) continue;
          if (p[key] !== undefined && p[key] !== null && p[key] !== "") {
            el.value = p[key];
            filled++;
          } else {
            el.value = Object.prototype.hasOwnProperty.call(emptyFallbacks, key) ? emptyFallbacks[key] : "";
          }
        }

        // 类目三选一
        const explicit = p.category_explicit === "1";
        const catEl = $("category");
        if (catEl) {
          catEl.value = explicit
            ? (p.category === "彩妆香氛" ? "彩妆香氛" : "美妆护肤")
            : "美妆全类";
        }

        subCategory = p.sub_category || "";
        renderSubCategoryBadge();
        let priceDefaulted = false;
        const priceEl = $("filter_price_range");
        if (priceEl) {
          if (p.filter_price_range) {
            priceEl.value = p.filter_price_range;
            priceDefaulted = p.price_is_default === "1";
          } else {
            priceEl.value = "";
          }
        }
        priceIsDefault = priceDefaulted;

        // 更新 6 张槽位确认卡（不伪造来源：用户提及的为 user_override，价格默认档为 system_default，未提及保持 unspecified）
        slotState.price_range = p.filter_price_range
          ? { value: p.filter_price_range, source: priceDefaulted ? "system_default" : "user_override" }
          : { value: null, source: "unspecified" };
        slotState.category = explicit
          ? { value: catEl ? catEl.value : p.category, source: "user_override" }
          : { value: null, source: "unspecified" };
        slotState.efficacy = p.filter_efficacy
          ? { value: p.filter_efficacy, source: "user_override" }
          : { value: null, source: "unspecified" };
        slotState.min_commission = (p.filter_min_commission !== undefined && p.filter_min_commission !== null && p.filter_min_commission !== "")
          ? { value: p.filter_min_commission, source: "user_override" }
          : { value: null, source: "unspecified" };
        slotState.min_sales = (p.filter_min_sales !== undefined && p.filter_min_sales !== null && p.filter_min_sales !== "")
          ? { value: p.filter_min_sales, source: "user_override" }
          : { value: null, source: "unspecified" };
        slotState.scenario = p.selection_scenario
          ? { value: p.selection_scenario, source: "user_override" }
          : { value: null, source: "unspecified" };

        if (r.effective_conditions && typeof r.effective_conditions === "object") {
          applyEffectiveConditionsToSlots(r.effective_conditions);
        } else {
          renderSlotCards();
        }
        syncSelectionModeControl();
        lastParsedChatText = text;
        setStage1Split(true);
        saveDraft();

        const src = r.source === "llm" ? "模型提取" : "本地规则提取";
        const rankText = {
          product_rank: { sales: "抖音销量榜", hot: "抖音热推榜", potential: "潜力爆品榜", steady: "持续好货榜", live: "直播商品榜", video: "视频商品榜", card: "商品卡榜" },
          video_rank: { commerce: "带货视频榜", image: "图文带货榜", ai: "AI带货号", hot_video: "热门视频榜", golden: "黄金3秒台词榜", official_hot: "官方热点榜", topic: "热门话题榜" },
          rank_period: { day: "日榜", week: "周榜", month: "月榜" },
        };
        const locked = ["product_rank", "video_rank", "rank_period"]
          .filter((k) => p[k] && rankText[k][p[k]])
          .map((k) => rankText[k][p[k]]);

        const notes = [];
        notes.push(explicit
          ? `类目：${p.category === "彩妆香氛" ? "只查彩妆" : "只查护肤"}${subCategory ? `（细分：${subCategory}）` : ""}。`
          : "类目：未指定，护肤 + 彩妆合并检索。");
        if (priceDefaulted) {
          notes.push(`价格未提，已按系统默认档（${p.category === "彩妆香氛" ? "彩妆 39-199 元" : "护肤 59-299 元"}）填好，可随时覆盖。`);
        } else if (!p.filter_price_range) {
          notes.push("价格未指定，保持留空。");
        }
        if (!p.product_rank) notes.push("商品默认按短视频带货优先排序。");
        if (!p.filter_sales_period) notes.push("销量周期未提，跟随榜单周期。");
        if (!p.filter_efficacy) notes.push("功效人群未提，不做限制。");

        if (parseNote) {
          parseNote.innerHTML = renderNoticeHtml(
            "ok",
            `${esc(src)}：已填入 ${filled} 个字段。${esc(notes.join(""))}${locked.length ? `已锁定榜单：${esc(locked.join(" / "))}。` : ""}${esc(r.note || "")}<br>` +
            `您可以在下方「生成内容」表单中继续核对或补充细节条件，确认无误后再点击「生成内容」。`
          );
        }
        return true;
      } catch (e) {
        if (!quiet && parseNote) parseNote.innerHTML = renderNoticeHtml("err", esc(e.message));
        return false;
      } finally {
        resetParseBtn();
      }
    }

    if (parseBtn) {
      parseBtn.onclick = () => extractChatParams({ quiet: false });
    }

    // 提交生成内容（若用户改了上方一句话输入框但忘了先点「提取参数」，自动提取后再提交，避免沿用上一轮残留门槛）
    const runBtn = $("runBtn");
    if (runBtn) {
      runBtn.onclick = async () => {
        const chatEl = $("chatRequest");
        const text = chatEl ? chatEl.value.trim() : "";
        if (text.length >= 2 && text !== lastParsedChatText) {
          await extractChatParams({ quiet: true });
        }
        startRun(collectForm());
      };
    }
    const runBtnInner = $("runBtnInner");
    if (runBtnInner) {
      runBtnInner.onclick = () => startRun(collectForm());
    }

    // 单阶段失败重试（两阶段下已隐藏）
    const retryBtn = $("retryBtn");
    if (retryBtn) {
      retryBtn.onclick = async () => {
        if (!currentRunId) return;
        if (currentRun && currentRun.is_two_stage) return;
        const resumed = !!(currentRun && currentRun.can_resume);
        if (!resumed && !confirm("该轮没有已取数快照，重试会重新调用蝉妈妈、可能消耗积分。继续？")) return;
        retryBtn.style.display = "none";
        if (runBtn) {
          runBtn.disabled = true;
          runBtn.textContent = "重试中…";
        }
        try {
          const r = await api("/api/runs/" + currentRunId + "/retry", {
            method: "POST",
            body: JSON.stringify({}),
          });
          renderRun(normalizeRun({ id: r.run_id, status: "running", board_available: false }, r.run_id), { autoRoute: true });
          pollRun(r.run_id);
        } catch (e) {
          resetRunBtn();
          if (e.status === 409 && e.code !== "TWO_STAGE_RETRY_DISABLED" && confirm(e.message + "\n\n确定仍要继续实时取数吗？")) {
            try {
              const r2 = await api("/api/runs/" + currentRunId + "/retry", {
                method: "POST",
                body: JSON.stringify({ "allow_low_credit": "1" }),
              });
              renderRun(normalizeRun({ id: r2.run_id, status: "running", board_available: false }, r2.run_id), { autoRoute: true });
              pollRun(r2.run_id);
              return;
            } catch (e2) {
              const runIssues = $("runIssues");
              if (runIssues) runIssues.innerHTML = renderNoticeHtml("err", esc(e2.message));
              return;
            }
          }
          const runIssues = $("runIssues");
          if (runIssues) runIssues.innerHTML = renderNoticeHtml("err", esc(e.message));
        }
      };
    }

    // 管理员快照固化
    const snapshotBtn = $("snapshotBtn");
    if (snapshotBtn) {
      snapshotBtn.onclick = async () => {
        if (!currentRunId) return;
        if (!confirm("把本轮真实取到的商品/视频固化为本地样例快照？将覆盖 app/seeds 的样例文件（旧文件自动备份）。")) return;
        try {
          const r = await api("/api/runs/" + currentRunId + "/snapshot", {
            method: "POST",
            body: "{}",
          });
          alert(`已固化：${r.products} 个商品、${r.videos} 条视频。\n${r.note || ""}`);
          loadChanmamaNote();
        } catch (e) {
          alert("固化失败：" + e.message);
        }
      };
    }

    // 阶段 4 视图切换（看板 / 交付文案）
    const viewTabs = $("stage4ViewTabs");
    if (viewTabs) {
      viewTabs.querySelectorAll("button").forEach((b) => {
        b.onclick = () => setStage4SubView(b.dataset.view);
      });
    }

    // 全屏沉浸切换 + Esc 退出
    const fsBtn = $("toggleFullscreenBtn");
    if (fsBtn) {
      fsBtn.onclick = () => {
        if (isBoardFullscreen) exitBoardFullscreen();
        else enterBoardFullscreen();
      };
    }
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (isBoardFullscreen) exitBoardFullscreen();
        closeHistoryDrawer();
        closePoolDrawer();
      }
    });

    // 下载独立看板 .html
    const downloadBtn = $("downloadBoardBtn");
    if (downloadBtn) {
      downloadBtn.onclick = async () => {
        if (!currentRunId || !canOpenBoard(currentRun)) return;
        const res = await fetch("/api/runs/" + currentRunId + "/board", {
          headers: token ? { Authorization: "Bearer " + token } : {},
        });
        if (res.status === 401) {
          fallbackToAuth("expired", "会话已失效，请重新登录。");
          return;
        }
        if (!res.ok) {
          alert("下载失败：" + res.status);
          return;
        }
        let fname = "board-run-" + currentRunId + ".html";
        const cd = res.headers.get("Content-Disposition") || "";
        const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
        if (m) {
          try { fname = decodeURIComponent(m[1]); } catch (_e) { /* 保留回退名 */ }
        }
        const blob = await res.blob();
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = fname;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1500);
      };
    }

    // 四大闭环预留入口点击反馈
    const closedLoopBar = $("closedLoopBar");
    if (closedLoopBar) {
      closedLoopBar.querySelectorAll("[data-reserved]").forEach((btn) => {
        btn.onclick = () => handleReservedAction(btn.dataset.reserved);
      });
    }

    // 登录表单（支持回车提交）
    const loginForm = $("loginForm");
    if (loginForm) {
      loginForm.onsubmit = async (e) => {
        e.preventDefault();
        const loginErr = $("loginErr");
        const loginBtn = $("loginBtn");
        if (loginErr) loginErr.innerHTML = "";
        const username = $("username") ? $("username").value.trim() : "";
        const password = $("password") ? $("password").value : "";
        if (!username || !password) {
          if (loginErr) loginErr.innerHTML = renderNoticeHtml("err", "请输入账号和密码。");
          return;
        }
        if (loginBtn) loginBtn.disabled = true;
        try {
          const r = await api("/api/auth/login", {
            method: "POST",
            body: JSON.stringify({ username, password }),
            skipAuthFallback: true,
          });
          token = r.token || "";
          if (r.must_change_password) {
            const changeBox = $("changeBox");
            const oldPassRow = $("oldPassRow");
            if (changeBox) changeBox.style.display = "block";
            if (oldPassRow) oldPassRow.style.display = "none";
            if (loginErr) loginErr.innerHTML = renderNoticeHtml("warn", "首次登录或密码已重置，请先修改初始密码后再进入工作台。");
            const npEl = $("newPassword");
            if (npEl) npEl.focus();
            return;
          }
          localStorage.setItem(TOKEN_KEY, token);
          const me = await api("/api/auth/me");
          showWorkbench(me);
        } catch (err) {
          if (err.status === 403 && err.code === "MUST_CHANGE_PASSWORD") {
            const changeBox = $("changeBox");
            if (changeBox) changeBox.style.display = "block";
            if (loginErr) loginErr.innerHTML = renderNoticeHtml("warn", esc(err.message || "请先修改初始密码。"));
          } else {
            if (loginErr) loginErr.innerHTML = renderNoticeHtml("err", esc(err.message));
          }
        } finally {
          if (loginBtn) loginBtn.disabled = false;
        }
      };
    }

    // 修改初始密码
    const changeBtn = $("changeBtn");
    if (changeBtn) {
      changeBtn.onclick = async () => {
        const loginErr = $("loginErr");
        const np = $("newPassword") ? $("newPassword").value : "";
        const oldPass = ($("password") && $("password").value)
          || ($("oldPasswordInput") && $("oldPasswordInput").value)
          || "";
        if (np.length < 8) {
          if (loginErr) loginErr.innerHTML = renderNoticeHtml("err", "新密码至少 8 位。");
          return;
        }
        changeBtn.disabled = true;
        try {
          if (!token) {
            const username = $("username") ? $("username").value.trim() : "";
            if (!username || !oldPass) {
              if (loginErr) loginErr.innerHTML = renderNoticeHtml("err", "请先输入账号与当前密码。");
              return;
            }
            const lr = await api("/api/auth/login", {
              method: "POST",
              body: JSON.stringify({ username, password: oldPass }),
              skipAuthFallback: true,
            });
            token = lr.token || "";
          }
          await api("/api/auth/change-password", {
            method: "POST",
            body: JSON.stringify({ old_password: oldPass, new_password: np }),
            skipAuthFallback: true,
          });
          if (token) localStorage.setItem(TOKEN_KEY, token);
          const me = await api("/api/auth/me");
          showWorkbench(me);
        } catch (e) {
          if (loginErr) loginErr.innerHTML = renderNoticeHtml("err", esc(e.message));
        } finally {
          changeBtn.disabled = false;
        }
      };
    }

    // 退出登录
    const logoutBtn = $("logoutBtn");
    if (logoutBtn) {
      logoutBtn.onclick = () => {
        token = "";
        currentUser = null;
        isAdmin = false;
        currentRun = null;
        currentRunId = null;
        lastLoadedBoardRunId = null;
        localStorage.removeItem(TOKEN_KEY);
        showLogin();
      };
    }
  }

  // =========================================================================
  // 12. 双擎协同桥与启动入口
  // =========================================================================
  window.__WB_STUDIO_BRIDGE__ = {
    api,
    getToken: () => token,
    getCurrentUser: () => currentUser,
    getCurrentStage: () => currentStage,
    getCurrentRun: () => currentRun,
    switchStage,
    sendChatPrompt: (text) => {
      switchStage(1);
      sendChatMessage(text);
    },
    importFromRadar: (payload = {}) => {
      switchStage(1);
      setStage1Split(true);
      const inc = {};
      if (payload.category) inc.category = payload.category;
      if (payload.category_explicit) inc.category_explicit = "1";
      if (payload.sub_category) inc.sub_category = payload.sub_category;
      if (payload.price_range) inc.filter_price_range = payload.price_range;
      if (payload.min_commission) inc.filter_min_commission = String(payload.min_commission);
      if (payload.video_url) inc.benchmark_1 = payload.video_url;
      if (payload.brand) inc.reference_brand = payload.brand;
      if (payload.criteria) inc.selection_criteria = payload.criteria;
      applyIncrementalChatParams(inc, { respectManualLock: false });
      if (payload.chatNote) {
        chatHistory.push({
          role: "assistant",
          content: payload.chatNote,
          intent: "select",
          params: inc,
        });
        renderChatStream();
        saveDraft();
      }
    },
  };

  bindEvents();

  (async () => {
    if (!token) {
      showLogin();
      return;
    }
    try {
      const me = await api("/api/auth/me");
      showWorkbench(me);
    } catch (_e) {
      // api() 已统一处理 401 / 403 MUST_CHANGE_PASSWORD 回落；其它异常也安全回落登录页
      if ($("workbench") && $("workbench").style.display !== "block") {
        if ($("loginBox") && $("loginBox").style.display !== "block") {
          showLogin();
        }
      }
    }
  })();
})();
