/* 全站统一顶部菜单
 *
 * 所有页面只维护这一份菜单定义。
 * 通过 URL 跳转，避免各页面自己写一套 onclick 后出现“点完一个，其它菜单消失”。
 */
(function () {
  const MENU = [
    { key: "table", label: "广告活动", href: "/adsauto/" },
    { key: "product", label: "产品视角", href: "/adsauto/?view=product" },
    { key: "online", label: "在线产品", href: "/adsauto/?view=online" },
    { key: "daily", label: "广告数据", href: "/static/daily-probe.html" },
    { key: "analysis", label: "活动分析", href: "/campaign-analysis" },
    { key: "rank", label: "搜索词排名", href: "/rank-monitor" },
    { key: "asinscan", label: "ASIN 扫描", href: "/asin-scan" },
    { key: "agent", label: "智能体", href: "/agent" },
    { key: "system", label: "系统管理", action: "system" },
  ];

  function activeKey() {
    // 同端口合并后广告首页在 /adsauto/, 归一化成 "/" 再匹配下方逻辑
    let path = location.pathname.replace(/\/+$/, "") || "/";
    if (path === "/adsauto" || path === "/adsauto/index.html") path = "/";
    // 从系统管理打开配置时，保持一级菜单为「系统管理」。
    if (new URLSearchParams(location.search).get("openConfig") === "1") return "system";
    if (path === "/agent") return "agent";
    if (path === "/search-ops") return "daily";
    if (path === "/campaign-analysis") return "analysis";
    if (path === "/rank-monitor") return "rank";
    if (path === "/asin-scan") return "asinscan";
    if (path === "/static/api-docs.html") return "api";

    if (path === "/static/daily-probe.html") return "daily";
    if (path === "/static/campaign-probe.html") return "table";
    if (path === "/" || path === "/index.html") {
      const view = new URLSearchParams(location.search).get("view") || "table";
      return ["table", "product", "online"].includes(view) ? view : "table";
    }
    return "";
  }

  function bindLogo() {
    document.querySelectorAll(".logo").forEach((el) => {
      if (el.dataset.fulfillmentBound) return;
      el.dataset.fulfillmentBound = "1";
      el.style.cursor = "pointer";
      el.title = "打开履约中心";
      el.addEventListener("click", () => {
        window.open("/fulfillment", "_blank", "noopener");
      });
    });
  }

  function render() {
    bindLogo();
    const bar = document.querySelector(".seg-top");
    if (!bar) return;
    const active = activeKey();
    bar.id = "viewSwitch";
    // 按内容宽度显示，不能拉满整行；否则菜单右侧会出现空的蓝色边框。
    bar.style.flex = "0 0 auto";
    bar.style.width = "auto";
    bar.style.maxWidth = "calc(100vw - 400px)";
    bar.style.minWidth = "0";
    bar.style.overflowX = "auto";
    bar.style.flexWrap = "nowrap";
    const viewKeys = new Set(["table", "product", "online"]);
    bar.innerHTML = MENU.map((item) =>
      `<button type="button" class="seg-btn ${item.key === active ? "active" : ""}" ` +
      `data-nav="${item.key}" data-href="${item.href || ""}" data-action="${item.action || ""}"` +
      (viewKeys.has(item.key) ? ` data-view="${item.key}"` : "") +
      `>${item.label}</button>`
    ).join("");
    bar.querySelectorAll("[data-nav]").forEach((btn) => {
      btn.style.flex = "0 0 auto";
      btn.style.whiteSpace = "nowrap";
      btn.addEventListener("click", () => {
        if (btn.dataset.action === "system") { openSystemMenu(); return; }
        const href = btn.dataset.href || "/adsauto/";
        if (href === location.pathname + location.search) return;
        location.href = href;
      });
    });
    // 窄屏下菜单可横向滚动：把当前页签滚到可视区，避免"当前页"被挤出屏幕。
    const activeBtn = bar.querySelector(".seg-btn.active");
    if (activeBtn && typeof activeBtn.scrollIntoView === "function") {
      activeBtn.scrollIntoView({ block: "nearest", inline: "nearest" });
    }

    let right = document.querySelector(".topbar-right");
    if (!right) {
      const topbar = document.querySelector(".topbar");
      if (topbar) {
        right = document.createElement("div");
        right.className = "topbar-right";
        topbar.appendChild(right);
      }
    }

    ensureTopActions(active);
  }

  function ensureTopActions(active) {
    const right = document.querySelector(".topbar-right");
    if (!right) return;
    // 右上角只保留「打开9222」按钮（已去掉 同步登录态 / 采集最新 按钮）
    // 移除先前可能创建的旧按钮节点
    ["navBtnSync", "navBtnLatest"].forEach((id) => {
      const old = document.getElementById(id);
      if (old) old.remove();
    });
    let btn = document.getElementById("navBtnOpenChrome");
    if (!btn) {
      btn = document.createElement("button");
      btn.id = "navBtnOpenChrome";
      btn.className = "btn btn-ghost";
      btn.onclick = () => { openQuickLoginChooser(btn); };
      right.appendChild(btn);
    }
    btn.textContent = "打开9222";
    btn.title = "选择登陆账号组合，在 9222 调试 Chrome 自动登录赛狐/店小秘并同步登录态";
    btn.classList.remove("btn-primary");
    btn.classList.add("btn-ghost");

    // 隐藏页面自带的状态文字、链接和旧按钮，保留原 DOM 供页面脚本使用。
    const keep = new Set(["navBtnOpenChrome"]);
    Array.from(right.children).forEach((el) => {
      if (keep.has(el.id)) {
        el.style.display = "";
      } else {
        el.style.display = "none";
      }
    });
  }

  let navLatestTimer = null;
  function navToast(message, isError = false) {
    let el = document.getElementById("navToast");
    if (!el) {
      el = document.createElement("div");
      el.id = "navToast";
      el.className = "nav-toast";
      document.body.appendChild(el);
    }
    el.textContent = message;
    el.classList.toggle("err", !!isError);
    el.classList.add("on");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.remove("on"), 3200);
  }

  /* ============ 打开9222 → 选择登陆账号组合 → 自动登录并同步登录态 ============ */
  const qlState = { accounts: [], running: false, status: null, timer: null, btn: null };

  function qlEsc(s) { return escapeHtml(s); }
  function qlModalEl() { return document.getElementById("navQuickLoginModal"); }

  function qlBtnBusy(busy) {
    const b = qlState.btn || document.getElementById("navBtnOpenChrome");
    if (!b) return;
    b.disabled = !!busy;
    b.textContent = busy ? "自动登录中…" : "打开9222";
  }

  function qlRender() {
    const modal = qlModalEl();
    if (!modal) return;
    const body = modal.querySelector("[data-ql-body]");
    if (!body) return;
    const st = qlState.status || {};
    const running = !!(qlState.running || st.running);
    const accounts = qlState.accounts || [];
    const currentId = Number(st.account_id || 0);
    const rows = accounts.map((it) => {
      const thisRunning = running && currentId === Number(it.id);
      return `<button type="button" class="la-btn ${thisRunning ? "la-btn-pri" : ""}" data-ql-id="${Number(it.id)}"
        ${running ? "disabled" : ""} style="display:block;width:100%;height:auto;padding:9px 12px;text-align:left;margin-bottom:8px;line-height:1.5;">
        <b>${qlEsc(it.name || ("账号套" + it.id))}</b>
        <span class="la-sub"> · #${Number(it.id)} · ${it.enabled ? "启用中" : "已停用"}</span><br>
        <span class="la-sub">赛狐：${qlEsc(it.sellfox_user || "-")} ｜ 店小秘：${qlEsc(it.dxm_user || "-")}</span>
      </button>`;
    }).join("");
    const showStatus = running || !!(st.message || st.finished_at);
    const statusHtml = showStatus
      ? `<div class="la-panel" style="padding:10px 12px;border:1px solid #e4e7ec;border-radius:6px;margin-bottom:10px;">
           <div style="font-weight:700;font-size:12px;color:#344054;margin-bottom:4px;">${
             running ? "⏳ 正在自动登录并同步登录态…" :
             (st.ok ? "✅ 登录并同步登录态成功" : "❌ 登录/同步未完成")}</div>
           <div class="la-hint">${qlEsc(st.message || "")}</div>
         </div>` : "";
    body.innerHTML = `
      <div class="la-hint" style="margin-bottom:10px;">
        选择一套登陆账号组合：9222 未打开会先启动调试 Chrome，已打开则跳过启动；随后清理两站旧登录态 → 自动登录赛狐/店小秘 → 同步登录态并设为默认账号；登录后保持在线，不自动退出。
      </div>
      ${statusHtml}
      <div>${rows || `<div class="nav-history-empty" style="padding:14px;">还没有配置登陆账号组合</div>`}</div>
      ${accounts.length ? "" : `<button type="button" class="la-btn la-btn-pri" data-ql-goto>去添加登陆账号配置</button>`}
    `;
    body.querySelectorAll("[data-ql-id]").forEach((b) => {
      b.onclick = () => qlStart(Number(b.dataset.qlId));
    });
    const goto = body.querySelector("[data-ql-goto]");
    if (goto) goto.onclick = () => {
      const m = qlModalEl(); if (m) m.classList.remove("on");
      openLoginAccountsView();
    };
  }

  async function qlLoad() {
    const modal = qlModalEl();
    if (!modal) return;
    try {
      const [r1, r2] = await Promise.all([
        fetch("/api/login-accounts/list"),
        fetch("/api/login-accounts/quick-login/status"),
      ]);
      const d1 = await r1.json();
      if (!r1.ok) throw new Error(d1.detail || `HTTP ${r1.status}`);
      const st = r2.ok ? await r2.json() : {};
      qlState.accounts = d1.items || [];
      qlState.status = st || {};
      qlState.running = !!st.running;
    } catch (e) {
      const body = modal.querySelector("[data-ql-body]");
      if (body) body.innerHTML = `<div class="nav-history-empty">读取失败：${qlEsc(e.message || e)}</div>`;
      return;
    }
    qlRender();
    if (qlState.running) { qlBtnBusy(true); qlPoll(); }
    else qlBtnBusy(false);
  }

  function qlPoll() {
    if (qlState.timer) { clearInterval(qlState.timer); qlState.timer = null; }
    const tick = async () => {
      let s;
      try {
        const r = await fetch("/api/login-accounts/quick-login/status");
        s = await r.json();
      } catch (e) { return; }
      qlState.status = s;
      qlState.running = !!s.running;
      if (s.running) { qlBtnBusy(true); qlRender(); return; }
      if (qlState.timer) { clearInterval(qlState.timer); qlState.timer = null; }
      qlBtnBusy(false);
      qlRender();
      const msg = s.message || (s.ok ? "自动登录并同步登录态成功" : "自动登录失败");
      navToast(msg, !s.ok);
      if (s.ok) setTimeout(() => { const m = qlModalEl(); if (m) m.classList.remove("on"); }, 1200);
    };
    qlState.timer = setInterval(tick, 1000);
    tick();
  }

  async function qlStart(id) {
    if (qlState.running) return;
    try {
      const r = await fetch("/api/login-accounts/quick-login", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || d.msg || "启动失败");
      qlState.running = true;
      qlState.status = { running: true, account_id: id, message: "正在启动…" };
      qlBtnBusy(true);
      qlRender();
      qlPoll();
    } catch (e) {
      navToast("自动登录启动失败：" + (e.message || e), true);
    }
  }

  async function openQuickLoginChooser(btn) {
    qlState.btn = btn;
    let modal = qlModalEl();
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "navQuickLoginModal";
      modal.className = "nav-history-modal";
      modal.innerHTML = `<div class="nav-history-card" style="width:min(560px,94vw);">
        <div class="nav-history-head"><b>9222 自动登录</b>
          <span class="muted">选择登陆账号组合 → 自动登录并同步登录态</span>
          <span class="sp"></span>
          <button type="button" class="nav-history-close" data-close>关闭</button>
        </div>
        <div class="nav-history-body" data-ql-body><div class="nav-history-empty">加载中…</div></div>
      </div>`;
      document.body.appendChild(modal);
      modal.querySelector("[data-close]").onclick = () => modal.classList.remove("on");
      modal.onclick = (e) => { if (e.target === modal) modal.classList.remove("on"); };
    }
    modal.classList.add("on");
    await qlLoad();
  }
  function navLatestPanel() {
    let el = document.getElementById("navLatestPanel");
    if (!el) {
      el = document.createElement("div");
      el.id = "navLatestPanel";
      el.className = "nav-latest-panel";
      document.body.appendChild(el);
    }
    return el;
  }
  async function checkLatestRunning(btn) {
    try {
      const r = await fetch("/api/daily/latest/status");
      const s = await r.json();
      if (s.running) navPollLatest(btn);
    } catch (e) { /* ignore */ }
  }
  async function navStartLatest(btn) {
    if (!btn || btn.disabled) return;
    const d = new Date(); d.setDate(d.getDate() - 1);
    const day = d.toISOString().slice(0, 10);
    if (!confirm(`将执行采集最新：\n\n1. 在线产品全量\n2. ${day} 全量广告数据 + ${day} 在投活动精简采集（已有则跳过）\n\n开始?`)) return;
    btn.disabled = true; btn.textContent = "采集中…";
    try {
      const r = await fetch("/api/daily/latest/start", { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "启动失败");
      navPollLatest(btn);
    } catch (e) {
      navToast("采集最新启动失败：" + (e.message || e), true);
      btn.disabled = false; btn.textContent = "采集最新";
    }
  }
  function navPollLatest(btn) {
    if (navLatestTimer) clearInterval(navLatestTimer);
    const panel = navLatestPanel();
    navLatestTimer = setInterval(async () => {
      let s;
      try {
        const r = await fetch("/api/daily/latest/status");
        s = await r.json();
      } catch (e) { return; }
      const lines = (s.progress || []).slice(-5).map(x =>
        `[${x.time || ""}] ${x.message || ""}${x.detail ? " · " + x.detail : ""}`);
      panel.innerHTML = `<b>采集最新 · ${s.day || ""}</b><pre>${escapeHtml(lines.join("\n") || "等待中...")}</pre>`;
      panel.classList.add("on");
      if (btn) btn.textContent = s.running
        ? `采集中…${s.stage === "online" ? "产品同步" : s.stage === "ad_data" ? "广告数据" : s.stage === "search" ? ` ${s.done || 0}/${s.total || 0}` : ""}`
        : "采集最新";
      if (!s.running) {
        clearInterval(navLatestTimer); navLatestTimer = null;
        if (btn) btn.disabled = false;
        setTimeout(() => panel.classList.remove("on"), 2500);
        navToast(s.error ? "采集最新完成，但有错误" : "采集最新完成", !!s.error);
      }
    }, 2000);
  }
  function escapeHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"]/g, c =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  async function openSystemMenu() {
    let modal = document.getElementById("navSystemModal");
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "navSystemModal";
      modal.className = "nav-history-modal";
      modal.innerHTML = `<div class="nav-history-card" style="width:min(720px,94vw);">
        <div class="nav-history-head"><b>系统管理</b>
          <span class="muted">配置、账号、记录与接口</span>
          <span class="sp"></span>
          <button type="button" class="nav-history-close" data-close>关闭</button>
        </div>
        <div class="nav-history-body">
          <div class="sys-grid">
            <button type="button" class="sys-card" data-sys="config">
              <b>配置</b><span>模型、翻译与品名解析设置</span>
            </button>
            <button type="button" class="sys-card" data-sys="accounts">
              <b>登录态账号</b><span>赛狐 / 店小秘 Cookie 与默认账号</span>
            </button>
            <button type="button" class="sys-card" data-sys="loginaccounts">
              <b>登陆账号配置</b><span>多套赛狐 / 店小秘账号密码组合，供自动登录与数据采集使用</span>
            </button>
            <button type="button" class="sys-card" data-sys="datacollect">
              <b>数据采集</b><span>自动采集状态、立即采集与采集记录</span>
            </button>
            <button type="button" class="sys-card" data-sys="api">
              <b>接口查询</b><span>打开接口文档与调试页面</span>
            </button>
          </div>
          <div class="sys-note">
            账号独立页：
            <a href="/static/accounts-sellfox.html" target="_blank" rel="noopener">赛狐账号</a>
            ·
            <a href="/static/accounts-dianxiaomi.html" target="_blank" rel="noopener">店小秘账号</a>
          </div>
        </div>
      </div>`;
      document.body.appendChild(modal);
      modal.querySelector("[data-close]").onclick = () => modal.classList.remove("on");
      modal.onclick = (e) => { if (e.target === modal) modal.classList.remove("on"); };
      modal.querySelectorAll("[data-sys]").forEach((btn) => {
        btn.onclick = () => {
          const act = btn.dataset.sys;
          if (act === "config") {
            // 首页已有配置弹窗：原地打开，不再跳转导致一级菜单回到第一个。
            const cfg = document.getElementById("btnAiConfig");
            if (cfg) { modal.classList.remove("on"); cfg.click(); }
            else location.href = "/adsauto/?view=table&openConfig=1";
            return;
          }
          if (act === "api") { window.open("/static/api-docs.html", "_blank", "noopener"); return; }
          modal.classList.remove("on");
          if (act === "accounts") openCookieView();
          if (act === "loginaccounts") openLoginAccountsView();
          if (act === "datacollect") openDataCollectView();
        };
      });
    }
    modal.classList.add("on");
  }

  const HISTORY_STATUS = { running: "采集中", done: "完成", partial: "部分完成", failed: "失败" };
  const AD_STATUS = { success: "完成", skipped: "已存在跳过", failed: "失败" };
  async function openLatestHistory() {
    let modal = document.getElementById("navHistoryModal");
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "navHistoryModal";
      modal.className = "nav-history-modal";
      modal.innerHTML = `<div class="nav-history-card">
        <div class="nav-history-head"><b>采集记录</b>
          <span class="muted">每次点击「采集最新」的记录</span>
          <span class="sp"></span>
          <button type="button" class="nav-history-close">关闭</button>
        </div>
        <div class="nav-history-body"><div class="nav-history-empty">加载中…</div></div>
      </div>`;
      document.body.appendChild(modal);
      modal.querySelector(".nav-history-close").onclick = () => modal.classList.remove("on");
      modal.onclick = (e) => { if (e.target === modal) modal.classList.remove("on"); };
    }
    modal.classList.add("on");
    const body = modal.querySelector(".nav-history-body");
    body.innerHTML = `<div class="nav-history-empty">加载中…</div>`;
    try {
      const r = await fetch("/api/daily/latest/history?limit=50");
      const d = await r.json();
      let rows = [];
      if (r.status === 404) {
        // 旧进程尚未加载历史接口：至少展示当前正在跑的任务。
        const sr = await fetch("/api/daily/latest/status");
        const s = await sr.json();
        if (s.running || s.startedAt) {
          rows = [{
            started_at: s.startedAt || "-",
            finished_at: s.finishedAt || "-",
            day: s.day || "-",
            status: s.running ? "running" : "done",
            online_count: 0,
            ad_data_status: "",
            active_total: s.total || 0,
            search_done: s.done || 0,
            search_skipped: 0,
            errors_json: s.error || "当前任务尚未写入历史库，重启服务后历史接口生效",
          }];
        } else {
          body.innerHTML = `<div class="nav-history-empty">采集记录接口尚未加载，请重启服务后查看</div>`;
          return;
        }
      } else {
        if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
        rows = d.items || [];
      }
      if (!rows.length) {
        body.innerHTML = `<div class="nav-history-empty">还没有采集记录</div>`;
        return;
      }
      body.innerHTML = `<table class="nav-history-table">
        <thead><tr><th>开始时间</th><th>完成时间</th><th>日期</th><th>状态</th>
          <th>在线产品</th><th>广告数据</th><th>精简完成</th><th>跳过</th>
          <th>错误</th></tr></thead>
        <tbody>${rows.map(x => `<tr>
          <td>${escapeHtml(x.started_at || "-")}</td>
          <td>${escapeHtml(x.finished_at || "-")}</td>
          <td>${escapeHtml(x.day || "-")}</td>
          <td><span class="nav-history-status ${escapeHtml(x.status || "")}">${escapeHtml(HISTORY_STATUS[x.status] || x.status || "-")}</span></td>
          <td>${Number(x.online_count || 0)}</td>
          <td>${escapeHtml(AD_STATUS[x.ad_data_status] || x.ad_data_status || "-")}</td>
          <td>${Number(x.search_done || 0)}</td>
          <td>${Number(x.search_skipped || 0)}</td>
          <td class="nav-history-err">${escapeHtml(x.errors_json && x.errors_json !== "[]" ? x.errors_json : "-")}</td>
        </tr>`).join("")}</tbody></table>`;
    } catch (e) {
      body.innerHTML = `<div class="nav-history-empty">读取失败：${escapeHtml(e.message || e)}</div>`;
    }
  }

  /* 查看登录态：账号管理 (赛狐 / 店小秘) + 明细 (默认明文) + 设默认/重命名/识别/删除 */
  const ckState = { sites: [], details: {}, active: {}, debug: {} };

  async function openCookieView() {
    let modal = document.getElementById("navCookieModal");
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "navCookieModal";
      modal.className = "nav-history-modal";
      modal.innerHTML = `<div class="nav-history-card" style="width:min(1040px,96vw);">
        <div class="nav-history-head"><b>登录态账号</b>
          <span class="muted" data-meta></span>
          <span class="sp"></span>
          <label style="font-size:12px;color:#667085;cursor:pointer;user-select:none;">
            <input type="checkbox" data-reveal checked style="vertical-align:-2px;"> 显示明文
          </label>
          <button type="button" class="nav-history-close" data-refresh>刷新</button>
          <button type="button" class="nav-history-close" data-close>关闭</button>
        </div>
        <div class="nav-history-body" data-body><div class="nav-history-empty">加载中…</div></div>
      </div>`;
      document.body.appendChild(modal);
      modal.querySelector("[data-close]").onclick = () => modal.classList.remove("on");
      modal.onclick = (e) => { if (e.target === modal) modal.classList.remove("on"); };
      modal.querySelector("[data-reveal]").onchange = () => renderCookieAccounts();
      modal.querySelector("[data-refresh]").onclick = () => loadCookieAccounts();
    }
    modal.classList.add("on");
    await loadCookieAccounts();
  }

  async function loadCookieAccounts() {
    const modal = document.getElementById("navCookieModal");
    if (!modal) return;
    const body = modal.querySelector("[data-body]");
    const meta = modal.querySelector("[data-meta]");
    body.innerHTML = `<div class="nav-history-empty">加载中…</div>`;
    try {
      const r = await fetch("/api/cookies/accounts");
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
      ckState.sites = d.sites || [];
      ckState.debug = d.debug_chrome || {};
      ckState.details = {};
      meta.textContent = `${ckState.sites.reduce((n, s) => n + (s.accounts || []).length, 0)} 个账号`;
      renderCookieAccounts();
    } catch (e) {
      body.innerHTML = `<div class="nav-history-empty">读取失败：${escapeHtml(e.message || e)}</div>`;
    }
  }

  async function toggleCookieDetail(site, key) {
    if (ckState.active[site] === key) {
      ckState.active[site] = "";
      renderCookieAccounts();
      return;
    }
    const cacheKey = `${site}:${key}`;
    if (!ckState.details[cacheKey]) {
      try {
        const r = await fetch(`/api/cookies/detail?site=${encodeURIComponent(site)}`
          + `&account=${encodeURIComponent(key)}&reveal=true`);
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
        ckState.details[cacheKey] = d;
      } catch (e) {
        navToast("读取明细失败：" + (e.message || e), true);
        return;
      }
    }
    ckState.active[site] = key;
    renderCookieAccounts();
  }

  async function cookieAccountAction(site, key, action) {
    let label = "";
    if (action === "rename") {
      label = prompt("账号备注：") || "";
      if (!label) return;
    }
    try {
      const r = await fetch("/api/cookies/account", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ site, key, action, label }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
      if (action === "default") navToast("已设为默认账号");
      else if (action === "delete") navToast("已删除");
      else if (action === "detect") navToast(`已识别为「${d.label || ""}」`);
      else navToast("备注已更新");
      await loadCookieAccounts();
    } catch (e) {
      navToast("操作失败：" + (e.message || e), true);
    }
  }

  /* 有效期单元: 空=会话型(关闭浏览器失效); 已过期标红; 3 天内标橙 */
  function expiryCell(v) {
    const s = String(v || "").trim();
    if (!s) return '<span style="color:#94a3b8;">会话型</span>';
    const t = new Date(s.replace(/-/g, "/")).getTime();
    if (!t) return escapeHtml(s);
    const left = t - Date.now();
    if (left <= 0) {
      return `<span class="nav-history-status failed">${escapeHtml(s)}（已过期）</span>`;
    }
    if (left < 3 * 864e5) {
      return `<span style="color:#b54708;">${escapeHtml(s)}</span>`;
    }
    return escapeHtml(s);
  }

  function maskCookieValue(v) {
    const s = String(v || "");
    if (s.length <= 8) return "*".repeat(s.length);
    return s.slice(0, 4) + "*".repeat(Math.min(24, s.length - 6)) + s.slice(-2);
  }

  function bindCopyDebug(body) {
    const btn = body.querySelector("[data-copy-debug]");
    if (!btn) return;
    btn.onclick = () => {
      const path = (ckState.debug || {}).user_data_dir || "";
      if (!path) return;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(path)
          .then(() => navToast("调试 Chrome 配置路径已复制"))
          .catch(() => navToast("复制失败，请手动选择", true));
      } else {
        navToast("当前浏览器不支持自动复制", true);
      }
    };
  }

  function renderCookieAccounts() {
    const modal = document.getElementById("navCookieModal");
    if (!modal) return;
    const body = modal.querySelector("[data-body]");
    const reveal = modal.querySelector("[data-reveal]").checked;
    const debug = ckState.debug || {};
    const debugHtml = debug.user_data_dir ? `<div class="sys-note" style="padding:10px 2px 4px;">
        9222 调试 Chrome 配置：
        <code style="word-break:break-all;color:#1f2937;">${escapeHtml(debug.user_data_dir)}</code>
        <button type="button" class="nav-history-close" data-copy-debug>复制路径</button>
        <br>Profile：<b>${escapeHtml(debug.profile_name || debug.profile_dir || "Default")}</b>
        · CDP：<code>${escapeHtml(debug.cdp_url || "")}</code>
        ${debug.exists ? "" : ' · <span class="nav-history-status failed">目录不存在</span>'}
      </div>` : "";
    if (!ckState.sites.length) {
      body.innerHTML = debugHtml + `<div class="nav-history-empty">暂无账号，请点右上角「打开9222」选择登陆账号，自动登录并同步登录态</div>`;
      bindCopyDebug(body);
      return;
    }
    body.innerHTML = debugHtml + ckState.sites.map((s) => {
      const accounts = s.accounts || [];
      const rows = accounts.map((a) => `<tr>
        <td><b>${escapeHtml(a.label)}</b>${a.is_default
          ? ' <span class="nav-history-status running">默认</span>' : ""}</td>
        <td>${escapeHtml(a.updated_at || "—")}</td>
        <td>${expiryCell(a.expires_at)}</td>
        <td>${Number(a.count || 0)}</td>
        <td>${a.has_key
          ? '<span class="nav-history-status done">已登录</span>'
          : `<span class="nav-history-status failed">缺少 ${escapeHtml(s.key_name || "")}</span>`}</td>
        <td style="white-space:nowrap;">
          <button type="button" class="nav-history-close" data-ck="detail"
            data-site="${s.key}" data-key="${a.key}">${
            ckState.active[s.key] === a.key ? "收起" : "查看"}</button>
          ${a.is_default ? "" : `<button type="button" class="nav-history-close" data-ck="default"
            data-site="${s.key}" data-key="${a.key}">设为默认</button>`}
          <button type="button" class="nav-history-close" data-ck="rename"
            data-site="${s.key}" data-key="${a.key}">重命名</button>
          <button type="button" class="nav-history-close" data-ck="detect"
            data-site="${s.key}" data-key="${a.key}">识别账号</button>
          <button type="button" class="nav-history-close" data-ck="delete"
            data-site="${s.key}" data-key="${a.key}" style="color:#c53030;">删除</button>
        </td>
      </tr>`).join("");

      const activeKey = ckState.active[s.key];
      const detail = activeKey ? ckState.details[`${s.key}:${activeKey}`] : null;
      const detailHtml = detail ? `<div style="padding:4px 2px 10px;">
        <table class="nav-history-table">
          <thead><tr><th style="width:120px;">账号</th><th style="width:170px;">名称</th>
            <th>值</th><th style="width:60px;">长度</th></tr></thead>
          <tbody>${(detail.items || []).map((x) => `<tr>
            <td><span class="nav-history-status running">${
              escapeHtml(detail.account_label || activeKey)}</span></td>
            <td><b>${escapeHtml(x.name)}</b>${String(x.name) === String(detail.key_name || "")
              ? ' <span class="nav-history-status done">关键</span>' : ""}</td>
            <td style="white-space:normal;word-break:break-all;
              font-family:ui-monospace,Menlo,monospace;">${
              escapeHtml(reveal ? x.value : maskCookieValue(x.value))}</td>
            <td>${Number(x.length || 0)}</td>
          </tr>`).join("")}</tbody>
        </table>
        <div style="display:flex;align-items:center;gap:10px;padding:6px 2px 0;">
          <button type="button" class="nav-history-close" data-ck="copy"
            data-site="${s.key}" data-key="${activeKey}">复制整串</button>
          <span style="font-size:11px;color:#94a3b8;">来源：${escapeHtml(detail.source || "-")}</span>
        </div>
      </div>` : "";

      return `<div style="padding-top:10px;">
        <div style="display:flex;align-items:center;gap:8px;padding:8px 2px;">
          <b style="font-size:13px;">${escapeHtml(s.label)}</b>
          <span style="font-size:11.5px;color:#667085;">${accounts.length} 个账号</span>
          ${s.error ? `<span class="nav-history-status failed">${escapeHtml(s.error)}</span>` : ""}
        </div>
        ${accounts.length
          ? `<table class="nav-history-table">
               <thead><tr><th>账号</th><th style="width:140px;">同步时间</th>
                 <th style="width:140px;">有效期至</th>
                 <th style="width:76px;">Cookie 数</th><th style="width:90px;">登录态</th>
                 <th style="width:320px;">操作</th></tr></thead>
               <tbody>${rows}</tbody></table>`
          : `<div class="nav-history-empty" style="padding:16px;">
               还没有保存账号：请点右上角「打开9222」选择登陆账号，
               自动登录并同步登录态</div>`}
        ${detailHtml}
      </div>`;
    }).join("") + `<div style="padding:10px 2px 4px;color:#667085;font-size:11.5px;">
        Cookie 等同登录凭证，请勿外发。不填备注同步时会自动识别登录账号名；
        识别不到可点「识别账号」或手动重命名。</div>`;

    body.querySelectorAll("[data-ck]").forEach((btn) => {
      const site = btn.dataset.site;
      const key = btn.dataset.key;
      const act = btn.dataset.ck;
      btn.onclick = () => {
        if (act === "detail") { toggleCookieDetail(site, key); return; }

        if (act === "copy") {
          const d = ckState.details[`${site}:${key}`] || {};
          const raw = (d.items || []).map((x) => `${x.name}=${x.value}`).join("; ");
          if (!raw) { navToast("没有可复制的 Cookie", true); return; }
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(raw)
              .then(() => navToast("Cookie 整串已复制"))
              .catch(() => navToast("复制失败，请手动选择复制", true));
          } else {
            navToast("当前浏览器不支持自动复制，请手动选择复制", true);
          }
          return;
        }
        if (act === "delete" && !confirm("确定删除该账号的 cookie？删除后需重新登录同步。")) return;
        cookieAccountAction(site, key, act);
      };
    });
    bindCopyDebug(body);
  }

  /* ================= 系统管理 → 登陆账号配置（账号组合配置） ================= */
  const LA_COLLECT_LABEL = {
    success: ["采集成功", "done"],
    reserved: ["已预留(待定)", "partial"],
    skipped: ["跳过", "partial"],
    failed: ["采集失败", "failed"],
  };
  const LA_RUN_STATUS = {
    running: ["执行中", "running"],
    success: ["成功", "done"],
    partial: ["部分成功", "partial"],
    failed: ["失败", "failed"],
  };
  const LA_TRIGGER = { schedule: "定时自动", manual: "手动触发", cli: "命令行" };
  const laState = { items: [], editing: null };

  function laBadge(text, cls) {
    return `<span class="nav-history-status ${cls || ""}">${escapeHtml(text)}</span>`;
  }
  function laMsg(text) {
    const s = String(text == null ? "" : text);
    if (!s) return "";
    return `<div class="la-msg" title="${escapeHtml(s)}">${escapeHtml(s)}</div>`;
  }
  function laFlagCell(ok, msg, okText, failText) {
    return `<div>${laBadge(ok ? (okText || "成功") : (failText || "失败"), ok ? "done" : "failed")}</div>${laMsg(msg)}`;
  }
  function laCollectCell(status, msg) {
    const pair = LA_COLLECT_LABEL[status] || [status || "未执行", ""];
    return `<div>${laBadge(pair[0], pair[1])}</div>${laMsg(msg)}`;
  }

  function laFormHtml(ed) {
    const isNew = !ed.id;
    const checked = ed.enabled === false ? "" : "checked";
    return `<div class="la-form" data-la-form>
      <div class="la-field"><label>备注名称</label><input type="text" data-la-f="name" maxlength="60" placeholder="例如：店铺A（可选）" value="${escapeHtml(ed.name || "")}"></div>
      <div class="la-field"><label>状态</label><label class="la-chk"><input type="checkbox" data-la-f="enabled" ${checked}> 启用（参与自动采集）</label></div>
      <div class="la-field"><label>赛狐账号</label><input type="text" data-la-f="sellfox_user" autocomplete="off" placeholder="手机号 / 用户名" value="${escapeHtml(ed.sellfox_user || "")}"></div>
      <div class="la-field"><label>赛狐密码</label><input type="password" data-la-f="sellfox_pass" autocomplete="new-password" placeholder="请输入密码" value="${escapeHtml(ed.sellfox_pass || "")}"></div>
      <div class="la-field"><label>店小秘账号</label><input type="text" data-la-f="dxm_user" autocomplete="off" placeholder="请输入用户名" value="${escapeHtml(ed.dxm_user || "")}"></div>
      <div class="la-field"><label>店小秘密码</label><input type="password" data-la-f="dxm_pass" autocomplete="new-password" placeholder="请输入密码" value="${escapeHtml(ed.dxm_pass || "")}"></div>
      <div class="la-form-foot">
        <button type="button" class="la-btn la-btn-pri" data-la-save>${isNew ? "新增保存" : "保存修改"}</button>
        <button type="button" class="la-btn" data-la-cancel>取消</button>
        <span class="la-hint">每套需同时填写赛狐和店小秘账号密码；不同套可使用相同账号。</span>
      </div>
    </div>`;
  }

  function laRender() {
    const modal = document.getElementById("navLoginAccountModal");
    if (!modal) return;
    const body = modal.querySelector("[data-body]");
    const items = laState.items || [];
    const enabledCount = items.filter(x => x.enabled).length;
    const formHtml = laState.editing ? laFormHtml(laState.editing) : "";
    const rows = items.map((it) => `<tr>
      <td>${laBadge(it.enabled ? "启用中" : "已停用", it.enabled ? "done" : "")}</td>
      <td><b>${escapeHtml(it.name || "")}</b><div class="la-sub">#${it.id} · 更新 ${escapeHtml(it.updated_at || "-")}</div></td>
      <td>${escapeHtml(it.sellfox_user || "")}<div class="la-sub">密码已配置</div></td>
      <td>${escapeHtml(it.dxm_user || "")}<div class="la-sub">密码已配置</div></td>
      <td class="la-ops">
        <button type="button" class="la-btn" data-la-edit="${it.id}">编辑</button>
        <button type="button" class="la-btn" data-la-toggle="${it.id}">${it.enabled ? "停用" : "启用"}</button>
        <button type="button" class="la-btn la-btn-danger" data-la-delete="${it.id}">删除</button>
      </td>
    </tr>`).join("");
    const cfgTable = items.length
      ? `<table class="nav-history-table la-table">
          <thead><tr><th style="width:78px;">状态</th><th>备注 / 更新时间</th><th>赛狐账号</th><th>店小秘账号</th><th style="width:190px;">操作</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>`
      : `<div class="nav-history-empty" style="padding:16px;">还没有配置账号组合，点击右上角「+」添加。</div>`;
    body.innerHTML = `
      <div class="la-toolbar">
        <b>账号组合配置</b><span class="la-sub">共 ${items.length} 套，启用 ${enabledCount} 套 · 每套包含赛狐 / 店小秘账号密码</span>
        <span class="sp"></span>
        <button type="button" class="la-btn la-btn-pri" data-la-new title="新增账号套" aria-label="新增账号套">+</button>
      </div>
      ${formHtml}
      ${cfgTable}`;
    bindLoginAccountEvents();
  }

  function bindLoginAccountEvents() {
    const modal = document.getElementById("navLoginAccountModal");
    if (!modal) return;
    const body = modal.querySelector("[data-body]");
    const newBtn = body.querySelector("[data-la-new]");
    if (newBtn) newBtn.onclick = () => { laState.editing = { enabled: true }; laRender(); };
    body.querySelectorAll("[data-la-edit]").forEach((btn) => {
      btn.onclick = () => {
        const id = Number(btn.dataset.laEdit);
        const it = (laState.items || []).find(x => x.id === id);
        if (!it) return;
        laState.editing = Object.assign({}, it);
        laRender();
        const form = modal.querySelector("[data-la-form]");
        if (form) form.scrollIntoView({ block: "nearest" });
      };
    });
    body.querySelectorAll("[data-la-toggle]").forEach((btn) => {
      btn.onclick = async () => {
        const id = Number(btn.dataset.laToggle);
        const it = (laState.items || []).find(x => x.id === id);
        if (!it) return;
        btn.disabled = true;
        try {
          const r = await fetch("/api/login-accounts/toggle", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id, enabled: !it.enabled }),
          });
          const d = await r.json();
          if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
          navToast(!it.enabled ? "已启用该账号套" : "已停用该账号套");
          await loadLoginAccounts();
        } catch (e) {
          btn.disabled = false;
          navToast("操作失败：" + (e.message || e), true);
        }
      };
    });
    body.querySelectorAll("[data-la-delete]").forEach((btn) => {
      btn.onclick = async () => {
        const id = Number(btn.dataset.laDelete);
        const it = (laState.items || []).find(x => x.id === id);
        if (!confirm(`确定删除账号套「${it ? it.name : id}」？`)) return;
        try {
          const r = await fetch("/api/login-accounts/delete", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id }),
          });
          const d = await r.json();
          if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
          navToast("已删除");
          if (laState.editing && Number(laState.editing.id) === id) laState.editing = null;
          await loadLoginAccounts();
        } catch (e) {
          navToast("删除失败：" + (e.message || e), true);
        }
      };
    });
    const saveBtn = body.querySelector("[data-la-save]");
    if (saveBtn) saveBtn.onclick = async () => {
      const form = body.querySelector("[data-la-form]");
      const getv = (k) => {
        const el = form.querySelector(`[data-la-f="${k}"]`);
        if (!el) return "";
        return el.type === "checkbox" ? el.checked : el.value;
      };
      const payload = {
        id: laState.editing && laState.editing.id ? laState.editing.id : undefined,
        name: String(getv("name") || "").trim(),
        sellfox_user: String(getv("sellfox_user") || "").trim(),
        sellfox_pass: getv("sellfox_pass"),
        dxm_user: String(getv("dxm_user") || "").trim(),
        dxm_pass: getv("dxm_pass"),
        enabled: !!getv("enabled"),
      };
      if (!payload.sellfox_user || !payload.sellfox_pass
          || !payload.dxm_user || !payload.dxm_pass) {
        navToast("请完整填写赛狐/店小秘的账号和密码", true);
        return;
      }
      saveBtn.disabled = true;
      try {
        const r = await fetch("/api/login-accounts/save", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
        navToast(payload.id ? "账号组合配置已更新" : "账号组合配置已新增");
        laState.editing = null;
        await loadLoginAccounts();
      } catch (e) {
        saveBtn.disabled = false;
        navToast("保存失败：" + (e.message || e), true);
      }
    };
    const cancelBtn = body.querySelector("[data-la-cancel]");
    if (cancelBtn) cancelBtn.onclick = () => { laState.editing = null; laRender(); };
  }

  async function loadLoginAccounts() {
    const modal = document.getElementById("navLoginAccountModal");
    if (!modal) return;
    try {
      const r1 = await fetch("/api/login-accounts/list");
      const d1 = await r1.json();
      if (!r1.ok) throw new Error(d1.detail || `HTTP ${r1.status}`);
      laState.items = d1.items || [];
      laRender();
    } catch (e) {
      const body = modal.querySelector("[data-body]");
      if (body) body.innerHTML = `<div class="nav-history-empty">读取失败：${escapeHtml(e.message || e)}</div>`;
    }
  }

  async function openLoginAccountsView() {
    let modal = document.getElementById("navLoginAccountModal");
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "navLoginAccountModal";
      modal.className = "nav-history-modal";
      modal.innerHTML = `<div class="nav-history-card" style="width:min(1180px,96vw);">
        <div class="nav-history-head"><b>登陆账号配置</b>
          <span class="muted">配置多套赛狐 / 店小秘账号密码组合；供自动登录与数据采集使用</span>
          <span class="sp"></span>
          <button type="button" class="nav-history-close" data-close>关闭</button>
        </div>
        <div class="nav-history-body" data-body><div class="nav-history-empty">加载中…</div></div>
      </div>`;
      document.body.appendChild(modal);
      modal.querySelector("[data-close]").onclick = () => modal.classList.remove("on");
      modal.onclick = (e) => { if (e.target === modal) modal.classList.remove("on"); };
    }
    modal.classList.add("on");
    await loadLoginAccounts();
  }

  /* ================= 系统管理 → 数据采集（自动采集状态/立即采集/记录） ================= */
  const dcState = {
    status: null, records: [], expandedRun: null, pollTimer: null,
    tab: "auto", latestRows: [], latestLoaded: false, latestLoading: false,
    latestError: "",
  };

  function dcModal() { return document.getElementById("navDataCollectModal"); }

  function dcStateStatus(s) {
    if (!s || !s.run_id) return ["未执行", ""];
    if (s.running) return ["执行中", "running"];
    if (!s.total) return ["失败", "failed"];
    if (s.success_sets === s.total) return ["成功", "done"];
    if (s.success_sets > 0) return ["部分成功", "partial"];
    return ["失败", "failed"];
  }

  function dcStatusInner() {
    const s = dcState.status || {};
    const pair = dcStateStatus(s);
    const brief = s.run_id
      ? `批次 #${s.run_id} · ${LA_TRIGGER[s.trigger_source] || s.trigger_source || ""} · `
        + `${escapeHtml(s.started_at || "-")} ~ ${escapeHtml(s.finished_at || "进行中")}`
        + ` · 进度 ${Number(s.done || 0)}/${Number(s.total || 0)}`
        + ` · 成功 ${Number(s.success_sets || 0)} / 失败 ${Number(s.failed_sets || 0)}`
      : "尚未执行过自动采集";
    const extra = [];
    if (s.current) extra.push(`当前：${escapeHtml(s.current)}`);
    if (s.message) extra.push(escapeHtml(s.message));
    return `<div class="la-panel-head"><b>自动采集状态</b>${laBadge(pair[0], pair[1])}</div>`
      + `<div class="la-hint">${brief}</div>`
      + (extra.length ? `<div class="la-hint">${extra.join(" · ")}</div>` : "");
  }

  function dcUpdateRunBtn() {
    const modal = dcModal();
    if (!modal) return;
    const runBtn = modal.querySelector("[data-dc-run]");
    if (!runBtn) return;
    const running = !!(dcState.status && dcState.status.running);
    runBtn.disabled = running;
    runBtn.textContent = running ? "自动采集中…" : "立即自动采集";
  }

  function dcLatestHtml() {
    if (dcState.latestLoading) return `<div class="nav-history-empty">加载中…</div>`;
    if (dcState.latestError && !(dcState.latestRows || []).length) {
      return `<div class="nav-history-empty">读取失败：${escapeHtml(dcState.latestError)}</div>`;
    }
    const rows = dcState.latestRows || [];
    if (!rows.length) return `<div class="nav-history-empty">还没有采集记录</div>`;
    return `<table class="nav-history-table">
      <thead><tr><th>开始时间</th><th>完成时间</th><th>日期</th><th>状态</th>
        <th>在线产品</th><th>广告数据</th><th>精简完成</th><th>跳过</th>
        <th>错误</th></tr></thead>
      <tbody>${rows.map(x => `<tr>
        <td>${escapeHtml(x.started_at || "-")}</td>
        <td>${escapeHtml(x.finished_at || "-")}</td>
        <td>${escapeHtml(x.day || "-")}</td>
        <td><span class="nav-history-status ${escapeHtml(x.status || "")}">${escapeHtml(HISTORY_STATUS[x.status] || x.status || "-")}</span></td>
        <td>${Number(x.online_count || 0)}</td>
        <td>${escapeHtml(AD_STATUS[x.ad_data_status] || x.ad_data_status || "-")}</td>
        <td>${Number(x.search_done || 0)}</td>
        <td>${Number(x.search_skipped || 0)}</td>
        <td class="nav-history-err">${escapeHtml(x.errors_json && x.errors_json !== "[]" ? x.errors_json : "-")}</td>
      </tr>`).join("")}</tbody></table>`;
  }

  async function dcLoadLatest() {
    dcState.latestLoading = true;
    dcState.latestLoaded = false;
    dcState.latestError = "";
    dcRender();
    try {
      const r = await fetch("/api/daily/latest/history?limit=50");
      const d = await r.json();
      let rows = [];
      if (r.status === 404) {
        const sr = await fetch("/api/daily/latest/status");
        const s = await sr.json();
        if (s.running || s.startedAt) {
          rows = [{
            started_at: s.startedAt || "-",
            finished_at: s.finishedAt || "-",
            day: s.day || "-",
            status: s.running ? "running" : "done",
            online_count: 0,
            ad_data_status: "",
            active_total: s.total || 0,
            search_done: s.done || 0,
            search_skipped: 0,
            errors_json: s.error || "当前任务尚未写入历史库，重启服务后历史接口生效",
          }];
        }
      } else {
        if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
        rows = d.items || [];
      }
      dcState.latestRows = rows;
    } catch (e) {
      dcState.latestRows = [];
      dcState.latestError = e.message || String(e);
    } finally {
      dcState.latestLoading = false;
      dcState.latestLoaded = true;
    }
    if (dcModal()) dcRender();
  }

  function dcRender() {
    const modal = dcModal();
    if (!modal) return;
    const body = modal.querySelector("[data-dc-body]");
    if (!body) return;
    const tabs = `<div style="display:flex;gap:8px;margin-bottom:10px;">
      <button type="button" class="la-btn ${dcState.tab === "auto" ? "la-btn-pri" : ""}" data-dc-tab="auto">自动采集</button>
      <button type="button" class="la-btn ${dcState.tab === "latest" ? "la-btn-pri" : ""}" data-dc-tab="latest">采集记录</button>
    </div>`;
    let inner = "";
    if (dcState.tab === "latest") {
      inner = `<div class="la-toolbar"><b>采集记录</b><span class="la-sub">每次采集的时间与结果</span></div>
        ${dcLatestHtml()}`;
    } else {
      const runs = dcState.records || [];
      const recHtml = runs.length ? runs.map((run) => {
        const rp = LA_RUN_STATUS[run.status] || [run.status || "-", ""];
        const isRunning = run.status === "running";
        return `<div class="la-run ${isRunning ? "open" : "collapsed"}">
          <div class="la-run-head" style="cursor:default;display:flex;align-items:center;gap:8px;">
            <b>批次 #${run.id}</b>${laBadge(rp[0], isRunning ? "running" : rp[1])}
            <span class="la-sub" style="flex:1;min-width:0;">${LA_TRIGGER[run.trigger_source] || run.trigger_source || ""} · ${escapeHtml(run.started_at || "-")} ~ ${escapeHtml(run.finished_at || "进行中")} · 成功 ${Number(run.success_sets || 0)} / 失败 ${Number(run.failed_sets || 0)} / 共 ${Number(run.total_sets || 0)} 套${run.message ? " · " + escapeHtml(run.message) : ""}</span>
            <button type="button" class="la-btn" data-dc-detail="${run.id}">详情</button>
          </div>
        </div>`;
      }).join("") : `<div class="nav-history-empty" style="padding:16px;">还没有自动采集记录。</div>`;
      inner = `<div class="la-panel" data-dc-status>${dcStatusInner()}</div>
        <div class="la-toolbar" style="margin-top:8px;"><b>最近自动采集记录</b><span class="la-sub">点击每条记录「详情」查看实时进展与每套账号的登陆、采集、退出明细</span></div>
        ${recHtml}`;
    }
    body.innerHTML = tabs + inner;
    body.querySelectorAll("[data-dc-tab]").forEach((b) => {
      b.onclick = () => {
        const tab = b.dataset.dcTab;
        if (dcState.tab === tab) return;
        dcState.tab = tab;
        dcRender();
        if (tab === "latest" && !dcState.latestLoaded && !dcState.latestLoading) dcLoadLatest();
      };
    });
    if (dcState.tab === "auto") {
      body.querySelectorAll("[data-dc-detail]").forEach((btn) => {
        btn.onclick = (ev) => {
          ev.stopPropagation();
          dcOpenDetail(Number(btn.dataset.dcDetail));
        };
      });
    }
    dcUpdateRunBtn();
  }

  async function dcLoadSchedule() {
    const modal = dcModal();
    if (!modal) return;
    const el = modal.querySelector("[data-dc-schedule]");
    if (!el) return;
    try {
      const r = await fetch("/api/daily/latest/schedule");
      const d = await r.json();
      const jobs = d.jobs || [];
      if (!d.enabled) {
        el.textContent = "定时任务：未启用";
      } else if (jobs.length) {
        const plan = jobs.map(j => `${j.time} ${j.label}`).join(" · ");
        const next = jobs.map(j => j.next_run).filter(Boolean).sort()[0] || d.next_run;
        el.innerHTML = `定时任务：${escapeHtml(plan)}<br>`
          + `<span class="muted">下一次 ${escapeHtml(next || "-")}（失败不补偿）</span>`;
      } else {
        el.textContent = d.next_run
          ? `定时任务：每天 02:00 · 下一次 ${d.next_run}（失败不补偿）`
          : "定时任务：未启用";
      }
    } catch (e) {
      el.textContent = "定时任务：状态读取失败";
    }
  }

  async function dcLoadAuto() {
    const modal = dcModal();
    if (!modal) return;
    try {
      const [r1, r2] = await Promise.all([
        fetch("/api/auto-collect/status"),
        fetch("/api/auto-collect/records?limit=20"),
      ]);
      const st = r1.ok ? await r1.json() : {};
      const rec = r2.ok ? await r2.json() : { runs: [] };
      dcState.status = st || {};
      dcState.records = rec.runs || [];
      if (!dcState.expandedRun && dcState.records.length) {
        dcState.expandedRun = dcState.records[0].id;
      }
    } catch (e) {
      dcState.status = dcState.status || {};
    }
    dcRender();
    if (dcState.status && dcState.status.running) dcStartPoll();
  }

  async function dcReload() {
    await dcLoadSchedule();
    if (dcState.tab === "latest") {
      dcState.latestLoaded = false;
      await dcLoadLatest();
    }
    await dcLoadAuto();
  }

  function dcStopPoll() {
    if (dcState.pollTimer) {
      clearInterval(dcState.pollTimer);
      dcState.pollTimer = null;
    }
  }

  function dcStartPoll() {
    if (dcState.pollTimer) return;
    dcState.pollTimer = setInterval(async () => {
      const modal = dcModal();
      if (!modal || !modal.classList.contains("on")) { dcStopPoll(); return; }
      try {
        const r = await fetch("/api/auto-collect/status");
        const s = await r.json();
        dcState.status = s;
        const box = modal.querySelector("[data-dc-status]");
        if (box) box.innerHTML = dcStatusInner();
        dcUpdateRunBtn();
        if (!s.running) {
          dcStopPoll();
          const ok = s.total > 0 && s.success_sets === s.total;
          navToast(s.total === 0 ? (s.message || "自动采集失败")
            : (ok ? "自动采集完成" : "自动采集完成，部分失败"), !ok);
          await dcLoadAuto();
        }
      } catch (e) { /* ignore */ }
    }, 1500);
  }

  /* ---------- 自动采集执行记录详情弹窗（实时进展） ---------- */
  const dcDetailState = { runId: 0, timer: null, data: null, status: null, logs: [], lastLogId: 0, wasRunning: false };

  function dcDetailModal() { return document.getElementById("navAutoCollectDetailModal"); }
  function dcDetailStop() {
    if (dcDetailState.timer) {
      clearTimeout(dcDetailState.timer);
      dcDetailState.timer = null;
    }
  }

  function dcSetRowHtml(s) {
    const sfLogout = s.login_sellfox_ok
      ? laFlagCell(!!s.logout_sellfox_ok, s.logout_sellfox_msg)
      : `<div>${laBadge("未执行", "")}</div>`;
    const dxmLogout = s.login_dxm_ok
      ? laFlagCell(!!s.logout_dxm_ok, s.logout_dxm_msg)
      : `<div>${laBadge("未执行", "")}</div>`;
    const sp = LA_RUN_STATUS[s.status] || [s.status || "-", ""];
    return `<tr>
      <td><b>${escapeHtml(s.set_name || "-")}</b><div class="la-sub">赛狐：${escapeHtml(s.sellfox_user || "-")}<br>店小秘：${escapeHtml(s.dxm_user || "-")}</div></td>
      <td>${laFlagCell(!!s.login_sellfox_ok, s.login_sellfox_msg)}</td>
      <td>${laFlagCell(!!s.login_dxm_ok, s.login_dxm_msg)}</td>
      <td>${laFlagCell(!!s.sync_ok, s.sync_msg)}</td>
      <td>${laCollectCell(s.collect_status, s.collect_msg)}</td>
      <td>${sfLogout}${dxmLogout}</td>
      <td>${laBadge(sp[0], sp[1])}<div class="la-sub">${escapeHtml(s.started_at || "")}<br>${escapeHtml(s.finished_at || "")}</div></td>
    </tr>`;
  }

  function dcDetailRender() {
    const modal = dcDetailModal();
    if (!modal) return;
    const runId = dcDetailState.runId;
    const rec = dcDetailState.data || {};
    const st = dcDetailState.status || {};
    const stRunning = !!(st.running && Number(st.run_id) === runId);
    const running = stRunning || rec.status === "running";
    const curStatus = rec.status || (running ? "running" : "");
    const rp = LA_RUN_STATUS[curStatus] || [curStatus || "-", running ? "running" : ""];
    const title = modal.querySelector("[data-dc-detail-title]");
    if (title) {
      title.innerHTML = `自动采集详情 · 批次 #${runId} ${laBadge(rp[0], running ? "running" : rp[1])}`;
    }
    const body = modal.querySelector("[data-dc-detail-body]");
    if (!body) return;
    const prevLog = body.querySelector("[data-dc-log]");
    const prevScrollTop = prevLog ? prevLog.scrollTop : 0;
    const stickLog = !prevLog
      || (prevLog.scrollHeight - prevLog.scrollTop - prevLog.clientHeight) <= 48;
    const sets = rec.sets || [];
    const done = Number(st.done || 0);
    const total = Number(st.total || rec.total_sets || 0);
    const pct = total ? Math.min(100, Math.max(0, Math.round(done * 100 / total))) : 0;
    const summary = `<div class="la-panel" style="margin-bottom:10px;">
      <div class="la-panel-head"><b>批次 #${runId}</b>${laBadge(rp[0], running ? "running" : rp[1])}</div>
      <div class="la-hint">触发方式：${LA_TRIGGER[rec.trigger_source] || rec.trigger_source || "-"} · 开始 ${escapeHtml(rec.started_at || "-")} ~ 结束 ${escapeHtml(rec.finished_at || (running ? "进行中" : "-"))}</div>
      <div class="la-hint">共 ${Number(rec.total_sets || total || 0)} 套 · 成功 ${Number(rec.success_sets || 0)} / 失败 ${Number(rec.failed_sets || 0)}${rec.message ? " · " + escapeHtml(rec.message) : ""}</div>
    </div>`;
    const live = running ? `<div class="la-panel" style="margin-bottom:10px;">
      <div class="la-panel-head"><b>实时进展</b>${laBadge(rp[0], "running")}</div>
      <div class="la-hint">进度 ${done}/${total} · 成功 ${Number(st.success_sets || 0)} / 失败 ${Number(st.failed_sets || 0)}${st.current ? " · 当前：" + escapeHtml(st.current) : ""}</div>
      <div style="height:8px;background:#e4e7ec;border-radius:4px;overflow:hidden;margin-top:6px;">
        <div style="height:100%;width:${pct}%;background:#2563eb;transition:width .3s;"></div>
      </div>
      ${st.message ? `<div class="la-hint" style="margin-top:4px;">${escapeHtml(st.message)}</div>` : ""}
    </div>` : "";
    const setTable = sets.length ? `<div class="la-table-wrap"><table class="nav-history-table la-table">
      <thead><tr><th style="width:150px;">账号套</th><th>赛狐登录</th><th>店小秘登录</th><th>同步登录态</th><th>采集</th><th>退出</th><th style="width:120px;">结果 / 时间</th></tr></thead>
      <tbody>${sets.map(dcSetRowHtml).join("")}</tbody></table></div>` : "";
    const currentRow = stRunning && st.current
      ? `<div class="la-hint" style="margin:8px 0;">${laBadge("进行中", "running")} 正在执行：${escapeHtml(st.current)}</div>`
      : "";
    const logs = dcDetailState.logs || [];
    const logLines = logs.length
      ? logs.map((x) => `<div><span style="color:#94a3b8;">[${escapeHtml(String(x.created_at || "").slice(11, 19))}]</span> ${escapeHtml(x.message || "")}</div>`).join("")
      : `<div style="color:#94a3b8;">暂无详细日志</div>`;
    const logHtml = `<div class="la-toolbar" style="margin-top:8px;">
        <b>实时日志</b><span class="la-sub">${running ? "执行中，自动滚动更新" : "执行过程详细日志"} · 共 ${logs.length} 行${running ? " · 滚动到底部跟随" : ""}</span>
      </div>
      <div data-dc-log style="max-height:240px;overflow-y:auto;background:#0f172a;color:#d1fae5;border-radius:6px;padding:8px 10px;font:12px/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre-wrap;word-break:break-word;margin-bottom:10px;">${logLines}</div>`;
    body.innerHTML = summary + live + currentRow + logHtml
      + `<div class="la-toolbar"><b>执行明细</b><span class="la-sub">每套账号的登陆、同步登录态、采集、退出情况</span></div>`
      + (setTable || `<div class="nav-history-empty" style="padding:14px;">${running ? "正在执行，当前账号完成后面板会自动刷新…" : "本批次没有执行账号。"}</div>`);
    const logEl = body.querySelector("[data-dc-log]");
    if (logEl) logEl.scrollTop = stickLog ? logEl.scrollHeight : prevScrollTop;
  }

  async function dcDetailLoad() {
    dcDetailStop();
    const runId = dcDetailState.runId;
    const modal = dcDetailModal();
    if (!modal || !modal.classList.contains("on")) return;
    let logItems = [];
    try {
      const [rs, rr, rl] = await Promise.all([
        fetch("/api/auto-collect/status"),
        fetch("/api/auto-collect/records?limit=50"),
        fetch(`/api/auto-collect/logs?run_id=${runId}&after_id=${Number(dcDetailState.lastLogId || 0)}&limit=1000`),
      ]);
      const st = rs.ok ? await rs.json() : {};
      const rd = rr.ok ? await rr.json() : { runs: [] };
      const ld = rl.ok ? await rl.json() : {};
      if (dcDetailState.runId !== runId) return;
      dcDetailState.status = st || {};
      dcDetailState.data = (rd.runs || []).find(x => Number(x.id) === runId) || null;
      logItems = (ld.items || []).filter((it) => Number(it.id) > Number(dcDetailState.lastLogId || 0));
      const lastId = Math.max(Number(dcDetailState.lastLogId || 0), Number(ld.last_id || 0),
                              ...logItems.map((it) => Number(it.id) || 0));
      for (const it of logItems) dcDetailState.logs.push(it);
      if (dcDetailState.logs.length > 3000) {
        dcDetailState.logs = dcDetailState.logs.slice(-2000);
      }
      dcDetailState.lastLogId = lastId;
    } catch (e) { /* 保留上次数据继续重试 */ }
    if (dcDetailState.runId !== runId) return;
    const st = dcDetailState.status || {};
    const rec = dcDetailState.data || {};
    const running = (st.running && Number(st.run_id) === runId) || rec.status === "running";
    dcDetailRender();
    if (running) {
      dcDetailState.wasRunning = true;
      dcDetailState.timer = setTimeout(() => dcDetailLoad(), 1500);
    } else if (dcDetailState.wasRunning) {
      // 执行刚结束: 稍后再拉一次日志, 确保收尾日志行不遗漏
      dcDetailState.wasRunning = false;
      dcDetailState.timer = setTimeout(() => dcDetailLoad(), 600);
    } else if (dcModal() && dcModal().classList.contains("on")) {
      dcLoadAuto();
    }
  }

  async function dcOpenDetail(runId) {
    let modal = dcDetailModal();
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "navAutoCollectDetailModal";
      modal.className = "nav-history-modal";
      modal.style.zIndex = "10008";
      modal.innerHTML = `<div class="nav-history-card" style="width:min(1180px,96vw);">
        <div class="nav-history-head">
          <span data-dc-detail-title><b>自动采集详情</b></span>
          <span class="muted">实时进展 · 每套账号执行明细</span>
          <span class="sp"></span>
          <button type="button" class="nav-history-close" data-close>关闭</button>
        </div>
        <div class="nav-history-body" data-dc-detail-body><div class="nav-history-empty">加载中…</div></div>
      </div>`;
      document.body.appendChild(modal);
      modal.querySelector("[data-close]").onclick = () => {
        modal.classList.remove("on");
        dcDetailStop();
      };
      modal.onclick = (e) => {
        if (e.target === modal) { modal.classList.remove("on"); dcDetailStop(); }
      };
    }
    dcDetailStop();
    dcDetailState.runId = Number(runId);
    dcDetailState.data = null;
    dcDetailState.status = null;
    dcDetailState.logs = [];
    dcDetailState.lastLogId = 0;
    dcDetailState.wasRunning = false;
    modal.classList.add("on");
    const body = modal.querySelector("[data-dc-detail-body]");
    if (body) body.innerHTML = `<div class="nav-history-empty">加载中…</div>`;
    await dcDetailLoad();
  }

  async function dcRunNow() {
    if (!confirm("将按所有已启用的登陆账号配置，逐套执行 1-5 步：\n打开登录页 → 模拟登录 → 同步登录态 → 采集 → 接口退出。\n\n继续？")) return;
    const modal = dcModal();
    const btn = modal && modal.querySelector("[data-dc-run]");
    if (btn) { btn.disabled = true; btn.textContent = "启动中…"; }
    try {
      const r = await fetch("/api/auto-collect/run", { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
      navToast(`自动采集已启动：批次 #${d.run_id}，共 ${d.total_sets} 套`);
      await dcLoadAuto();
      dcStartPoll();
      if (d.run_id) await dcOpenDetail(Number(d.run_id));
    } catch (e) {
      dcUpdateRunBtn();
      navToast("自动采集启动失败：" + (e.message || e), true);
    }
  }

  async function openDataCollectView() {
    let modal = dcModal();
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "navDataCollectModal";
      modal.className = "nav-history-modal";
      modal.innerHTML = `<div class="nav-history-card" style="width:min(1180px,96vw);">
        <div class="nav-history-head"><b>数据采集</b>
          <span class="muted">按启用账号组合逐套自动采集；查看自动采集状态与采集记录</span>
          <span class="sp"></span>
          <button type="button" class="la-btn la-btn-pri" data-dc-run>立即自动采集</button>
          <button type="button" class="la-btn" data-dc-refresh>刷新</button>
          <button type="button" class="nav-history-close" data-close>关闭</button>
        </div>
        <div class="nav-history-body">
          <div class="sys-note" data-dc-schedule style="margin:0 0 8px;">定时任务：读取中…</div>
          <div data-dc-body><div class="nav-history-empty">加载中…</div></div>
        </div>
      </div>`;
      document.body.appendChild(modal);
      modal.querySelector("[data-close]").onclick = () => { modal.classList.remove("on"); dcStopPoll(); };
      modal.onclick = (e) => { if (e.target === modal) { modal.classList.remove("on"); dcStopPoll(); } };
      modal.querySelector("[data-dc-refresh]").onclick = () => dcReload();
      modal.querySelector("[data-dc-run]").onclick = () => dcRunNow();
    }
    modal.classList.add("on");
    await dcLoadSchedule();
    await dcLoadAuto();
    if (dcState.tab === "latest" && !dcState.latestLoaded) await dcLoadLatest();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", render);
  } else {
    render();
  }
})();
