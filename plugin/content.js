/* Amazon 商品详情页 ASIN 解析
 * 主面板：当前页变体的 ASIN / 尺寸 / 价格，价格从低到高
 * 目标面板：输入目标商品详情链接，抓取它的变体与价格，展示在主面板左侧
 */
(function () {
  "use strict";
  if (window.top !== window.self) return;

  var ASIN_RE = /^[A-Z0-9]{10}$/;
  var PRICE_TTL = 60 * 60 * 1000;

  var prices = {};       // 当前商品价格
  var pending = {};
  var attempted = {};
  var autoRunning = false;

  var htmlCache = {};    // asin -> html（内存，单次页面生命周期）

  var target = { asin: "", title: "", category: "", list: [], prices: {}, loading: false,
                 error: "", host: null, shadow: null };

  /* ---------------- 基础 ---------------- */
  function isProductPage() {
    return /\/(dp|gp\/product)\/[A-Z0-9]{10}/.test(location.pathname);
  }

  function pageAsin() {
    var m = location.pathname.match(/\/(?:dp|gp\/product)\/([A-Z0-9]{10})/);
    if (m) return m[1];
    var el = document.querySelector("#ASIN, input#ASIN");
    return el && el.value ? String(el.value).trim().toUpperCase() : "";
  }

  function extractAsin(text) {
    var t = String(text || "").trim();
    var m = t.match(/\/(?:dp|gp\/product)\/([A-Z0-9]{10})/i);
    if (m) return m[1].toUpperCase();
    if (ASIN_RE.test(t.toUpperCase())) return t.toUpperCase();
    return "";
  }

  function add(map, asin, dims) {
    asin = String(asin || "").trim().toUpperCase();
    if (!ASIN_RE.test(asin)) return;
    if (!map.has(asin)) map.set(asin, dims || []);
    else if (!map.get(asin).length && dims && dims.length) map.set(asin, dims);
  }

  function dimsText(arr) {
    if (!arr || !arr.length) return "";
    return arr.map(function (x) { return String(x).trim(); })
      .filter(Boolean).filter(function (x) { return x !== "-"; }).join(" / ");
  }

  function mergeJson(map, obj) {
    if (!obj || typeof obj !== "object") return;
    Object.keys(obj).forEach(function (k) {
      if (!ASIN_RE.test(k)) return;
      var v = obj[k];
      add(map, k, Array.isArray(v) ? v : []);
    });
  }

  function cleanCat(arr) {
    var out = [];
    arr.forEach(function (x) {
      var t = String(x || "").replace(/\s+/g, " ").trim();
      if (!t || t === "›" || t === ">") return;
      if (out[out.length - 1] !== t) out.push(t);   // 去掉相邻重复（a 与 span 同名）
    });
    return out.join(" › ");
  }

  function categoryFromDom() {
    var box = document.querySelector("#wayfinding-breadcrumbs_feature_div");
    if (!box) return "";
    var links = box.querySelectorAll("ul li a");
    if (!links.length) links = box.querySelectorAll("ul li span.a-list-item");
    var parts = [];
    for (var i = 0; i < links.length; i++) parts.push(links[i].textContent || "");
    var text = cleanCat(parts);
    if (text) return text;
    var raw = (box.innerText || "").replace(/\s+/g, " ").trim();
    return raw.replace(/\s*[›>]\s*/g, " › ").replace(/^›\s*|\s*›$/g, "");
  }

  function categoryFromHtml(html) {
    var m = html.match(/id="wayfinding-breadcrumbs_feature_div"[\s\S]{0,4000}?<\/div>/);
    if (!m) return "";
    var seg = m[0];
    var parts = [];
    var re = /<a[^>]*>([\s\S]*?)<\/a>/g, mm;
    while ((mm = re.exec(seg))) parts.push(mm[1]);
    var text = cleanCat(parts.map(function (x) { return x.replace(/<[^>]+>/g, ""); }));
    if (text) return text;
    return cleanCat([seg.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ")]);
  }

  function variantsFromHtml(html) {
    var map = new Map();
    var re = /"dimensionValues(?:Display)?Data"\s*:\s*(\{[^{}]*\})/g;
    var m;
    while ((m = re.exec(html))) {
      try { mergeJson(map, JSON.parse(m[1])); } catch (e) { /* ignore */ }
    }
    return map;
  }

  function fromInlineScripts(map) {
    var scripts = document.querySelectorAll("script:not([src])");
    var re = /"dimensionValues(?:Display)?Data"\s*:\s*(\{[^{}]*\})/;
    for (var i = 0; i < scripts.length; i++) {
      var text = scripts[i].textContent || "";
      if (text.indexOf("dimensionValues") === -1) continue;
      var m = text.match(re);
      if (!m) continue;
      try { mergeJson(map, JSON.parse(m[1])); } catch (e) { /* ignore */ }
    }
  }

  function fromTwisterDom(map) {
    var nodes = document.querySelectorAll(
      "#twister li[data-asin], #twister li[data-defaultasin], " +
      "#twister [data-asin][data-defaultasin], #twister option[value]"
    );
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      var asin = el.getAttribute("data-asin") || el.getAttribute("data-defaultasin") ||
        (el.tagName === "OPTION" ? el.value : "");
      var label = dimsText([
        el.getAttribute("title") || "",
        (el.textContent || "").trim().slice(0, 40)
      ]);
      add(map, asin, label ? [label] : []);
    }
  }

  function fromStateJson(map) {
    var nodes = document.querySelectorAll("[data-a-state]");
    for (var i = 0; i < nodes.length; i++) {
      try {
        var st = JSON.parse(nodes[i].getAttribute("data-a-state"));
        if (st && (st.key === "twister" || st.dimensionValuesDisplayData)) {
          if (st.dimensionValuesDisplayData) mergeJson(map, st.dimensionValuesDisplayData);
          if (st.dimensionValuesData) mergeJson(map, st.dimensionValuesData);
        }
      } catch (e) { /* ignore */ }
    }
  }

  function parse() {
    var map = new Map();
    fromInlineScripts(map);
    fromTwisterDom(map);
    fromStateJson(map);
    var cur = pageAsin();
    add(map, cur, []);
    var list = [];
    map.forEach(function (dims, asin) { list.push({ asin: asin, dims: dimsText(dims) }); });
    return { current: cur, count: list.length, list: list, category: categoryFromDom() };
  }

  /* ---------------- 价格 ---------------- */
  function fmtPrice(v) {
    var n = Number(v);
    if (!isFinite(n) || n <= 0) return "";
    return "¥" + n.toLocaleString("ja-JP", { maximumFractionDigits: 0 });
  }

  function priceFromHtml(html) {
    var m = html.match(/id="corePrice_feature_div"[\s\S]{0,800}?class="a-offscreen">([^<]+)</);
    if (m && /[¥￥]/.test(m[1])) return m[1].trim();
    m = html.match(/"priceAmount":([0-9]+(?:\.[0-9]+)?)/);
    if (m) return fmtPrice(m[1]);
    m = html.match(/id="priceblock_ourprice"[^>]*>([^<]+)</);
    if (m && /[¥￥]/.test(m[1])) return m[1].trim();
    return "";
  }

  function priceFromDom() {
    var sels = ["#corePrice_feature_div .a-offscreen",
                "#corePriceDisplay_desktop_feature_div .a-offscreen",
                "#price_inside_buybox", "#priceblock_ourprice",
                "#tp_price_block_total_price_ww .a-offscreen"];
    for (var i = 0; i < sels.length; i++) {
      var el = document.querySelector(sels[i]);
      if (el && /[¥￥]/.test(el.textContent || "")) return el.textContent.trim();
    }
    return "";
  }

  function cacheGet(asin) {
    try {
      var raw = sessionStorage.getItem("amzPrice:" + asin);
      if (!raw) return null;
      var d = JSON.parse(raw);
      if (Date.now() - d.ts > PRICE_TTL) return null;
      return d;
    } catch (e) { return null; }
  }

  function cacheSet(asin, data) {
    try {
      sessionStorage.setItem("amzPrice:" + asin, JSON.stringify({
        ts: Date.now(), price: data.price, title: data.title || "",
      }));
    } catch (e) { /* ignore */ }
  }

  function fetchHtml(asin) {
    if (htmlCache[asin]) return Promise.resolve(htmlCache[asin]);
    var ctrl = new AbortController();
    var timer = setTimeout(function () { ctrl.abort(); }, 15000);
    return fetch("/dp/" + asin + "?th=1&psc=1", {
      credentials: "include", signal: ctrl.signal,
    }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.text();
    }).then(function (html) {
      if (html.length < 20000 && html.indexOf("api-services-support@amazon.com") !== -1) {
        throw new Error("被亚马逊拦截");
      }
      htmlCache[asin] = html;
      return html;
    }).finally(function () { clearTimeout(timer); });
  }

  function fetchAsin(asin) {
    var hit = cacheGet(asin);
    if (hit) return Promise.resolve(hit);
    return fetchHtml(asin).then(function (html) {
      var t = html.match(/<span id="productTitle"[^>]*>([\s\S]*?)<\/span>/);
      var data = {
        price: priceFromHtml(html),
        title: t ? t[1].replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim().slice(0, 80) : "",
      };
      cacheSet(asin, data);
      return data;
    });
  }

  /* ---------------- 主面板 ---------------- */
  var host = null;
  var shadow = null;
  var collapsed = false;
  var lastSig = "";
  var sortDir = 1;

  function priceValue(text) {
    var m = String(text || "").replace(/[^0-9.]/g, "");
    if (!m) return -1;
    var n = parseFloat(m);
    return isFinite(n) ? n : -1;
  }

  function setPrice(asin, text) {
    prices[asin] = text;
    if (!shadow) return;
    var node = shadow.querySelector('[data-price="' + asin + '"]');
    if (node) node.textContent = text || "—";
  }

  function ensurePrice(asin, force) {
    if (prices[asin] && !force) return Promise.resolve(prices[asin]);
    if (pending[asin]) return Promise.resolve("");
    pending[asin] = true;
    setPrice(asin, "…");
    return fetchAsin(asin).then(function (d) {
      setPrice(asin, d.price || "无价格");
      return d.price || "";
    }).catch(function () {
      setPrice(asin, "取价失败");
      return "";
    }).finally(function () { pending[asin] = false; });
  }

  function autoFetchPrices(data) {
    if (autoRunning) return;
    var queue = data.list.map(function (x) { return x.asin; })
      .filter(function (a) { return a !== data.current && !prices[a] && !attempted[a]; });
    if (!queue.length) return;
    autoRunning = true;
    var i = 0;
    function next() {
      if (i >= queue.length) { autoRunning = false; render(parse(), true); return; }
      var batch = queue.slice(i, i + 2);
      i += 2;
      batch.forEach(function (a) { attempted[a] = true; });
      Promise.all(batch.map(function (a) { return ensurePrice(a); }))
        .then(function () { setTimeout(next, 350); });
    }
    next();
  }

  function refreshAllPrices(btn) {
    var data = parse();
    var queue = data.list.map(function (x) { return x.asin; })
      .filter(function (a) { return a !== data.current; });
    queue.forEach(function (a) { attempted[a] = true; prices[a] = ""; });
    var i = 0, done = 0;
    if (btn) { btn.disabled = true; btn.textContent = "刷新中 0/" + queue.length; }
    function next() {
      if (i >= queue.length) {
        if (btn) { btn.disabled = false; btn.textContent = "刷新价格"; }
        render(parse(), true);
        if (target.asin) loadTarget(target.asin);
        return;
      }
      var batch = queue.slice(i, i + 2);
      i += 2;
      Promise.all(batch.map(function (a) { return ensurePrice(a, true); })).then(function () {
        done += batch.length;
        if (btn) btn.textContent = "刷新中 " + Math.min(done, queue.length) + "/" + queue.length;
        setTimeout(next, 400);
      });
    }
    next();
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function clampHost() {
    if (!host) return;
    var r = host.getBoundingClientRect();
    if (!r.width) return;
    var left = r.left, top = r.top;
    if (r.right > window.innerWidth - 8) left = Math.max(4, window.innerWidth - r.width - 8);
    if (r.bottom > window.innerHeight - 8) top = Math.max(4, window.innerHeight - r.height - 8);
    if (left !== r.left || top !== r.top) {
      host.style.left = Math.max(4, left) + "px";
      host.style.top = Math.max(4, top) + "px";
      host.style.right = "auto";
      host.style.bottom = "auto";
      try {
        localStorage.setItem("amzAsinPanelPos2", JSON.stringify({
          left: parseInt(host.style.left, 10), top: parseInt(host.style.top, 10),
        }));
      } catch (e) { /* ignore */ }
    }
  }

  function build() {
    host = document.createElement("div");
    host.id = "amz-asin-parser-root";
    host.style.cssText = "position:fixed;right:16px;top:16px;z-index:2147483647;";
    try {
      var saved = JSON.parse(localStorage.getItem("amzAsinPanelPos2") || "null");
      if (saved && isFinite(saved.left) && isFinite(saved.top)) {
        // 钳制到当前视口内，避免换了窗口尺寸后面板留在屏幕外
        var maxLeft = Math.max(4, window.innerWidth - 372);
        var maxTop = Math.max(4, window.innerHeight - 120);
        var left = Math.min(Math.max(4, saved.left), maxLeft);
        var top = Math.min(Math.max(4, saved.top), maxTop);
        host.style.left = left + "px";
        host.style.top = top + "px";
        host.style.right = "auto";
        host.style.bottom = "auto";
      }
    } catch (e) { /* ignore */ }
    shadow = host.attachShadow({ mode: "open" });
    shadow.innerHTML = [
      "<style>",
      ":host{all:initial}",
      ".card{width:352px;background:#fff;border:1px solid #d5dbe3;border-radius:8px;",
      "box-shadow:0 8px 24px rgba(15,23,42,.18);font:12px/1.5 -apple-system,'Segoe UI',sans-serif;",
      "color:#1c2430;overflow:hidden}",
      ".hd{display:flex;align-items:center;gap:8px;padding:8px 10px;background:#f7f9fc;",
      "border-bottom:1px solid #e6ebf2;cursor:move;user-select:none}",
      ".hd b{font-size:12.5px}",
      ".cnt{margin-left:auto;background:#e8f1ff;color:#1d4ed8;border-radius:10px;",
      "padding:1px 8px;font-weight:600}",
      ".ico{width:18px;height:18px;border-radius:4px;background:linear-gradient(135deg,#2F6BFF,#7A3CFF);",
      "color:#fff;display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:700}",
      ".x,.mini{border:0;background:none;color:#667085;cursor:pointer;font-size:12px;padding:2px 4px}",
      ".bd{padding:8px 10px;max-height:320px;overflow:auto}",
      ".a{font-family:ui-monospace,Menlo,Consolas,monospace;color:#146eb4;text-decoration:none;white-space:nowrap}",
      ".a:hover{text-decoration:underline}",
      ".p{margin-left:auto;font-weight:600;color:#b12704;white-space:nowrap}",
      ".row{display:flex;gap:8px;padding:4px 2px;border-bottom:1px dashed #eef1f5;align-items:center}",
      ".row:last-child{border-bottom:0}",
      ".row.me{background:#e8f0ff;border-radius:4px}",
      ".d{color:#667085;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
      ".cat{color:#475467;font-size:11.5px;margin:0 0 6px;display:flex;align-items:center;gap:6px}",
      ".cat .tx{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
      ".cp{border:1px solid #cfd6df;background:#fff;color:#146eb4;border-radius:3px;font-size:11px;height:20px;padding:0 6px;cursor:pointer;flex:0 0 auto}",
      ".cat b{color:#667085;font-weight:600;margin-right:4px}",
      ".bench{display:flex;margin:0 0 8px;align-items:center;gap:6px}",
      ".bench input{flex:1;height:28px;border:1px solid #cfd6df;border-radius:4px;padding:0 8px;font-size:12px}",
      ".msg{color:#b42318;font-size:11.5px;margin:-4px 0 6px;display:none}",
      ".ft{display:flex;gap:6px;padding:8px 10px;border-top:1px solid #e6ebf2;background:#fbfcfe}",
      ".btn{border:1px solid #146eb4;background:#146eb4;color:#fff;border-radius:4px;",
      "height:26px;padding:0 8px;font-size:12px;cursor:pointer;white-space:nowrap}",
      ".btn.ghost{background:#fff;color:#146eb4}",
      ".btn:disabled{opacity:.6;cursor:default}",
      ".empty{color:#667085;padding:4px 2px}",
      "</style>",
      '<div class="card">',
      '  <div class="hd"><span class="ico">A</span><b>ASIN 解析</b>',
      '    <span class="cnt" id="cnt">0</span>',
      '    <button class="mini" id="sort" title="按价格排序">价格↑</button>',
      '    <button class="mini" id="fold">收起</button>',
      '    <button class="x" id="close">×</button>',
      "  </div>",
      '  <div class="bd" id="bd">',
      '    <div class="bench">',
      '      <input id="bench" placeholder="粘贴目标商品详情页链接，回车">',
      "    </div>",
      '    <div class="msg" id="msg"></div>',
      "  </div>",
      '  <div class="ft" id="ft">',
      '    <button class="btn" id="prices">刷新价格</button>',
      '    <button class="btn ghost" id="copy">复制全部</button>',
      '    <button class="btn ghost" id="rescan">重新解析</button>',
      "  </div>",
      "</div>",
    ].join("");
    document.documentElement.appendChild(host);
    clampHost();
    setTimeout(clampHost, 60);

    var hd = shadow.querySelector(".hd");
    var dragging = null;
    hd.addEventListener("pointerdown", function (e) {
      if (e.target.tagName === "BUTTON") return;
      var r = host.getBoundingClientRect();
      dragging = { dx: e.clientX - r.left, dy: e.clientY - r.top };
      try { hd.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    });
    hd.addEventListener("pointermove", function (e) {
      if (!dragging) return;
      var left = Math.max(4, Math.min(window.innerWidth - 80, e.clientX - dragging.dx));
      var top = Math.max(4, Math.min(window.innerHeight - 40, e.clientY - dragging.dy));
      host.style.left = left + "px";
      host.style.top = top + "px";
      host.style.right = "auto";
      host.style.bottom = "auto";
      placeTarget();
    });
    hd.addEventListener("pointerup", function () {
      if (!dragging) return;
      dragging = null;
      try {
        localStorage.setItem("amzAsinPanelPos2", JSON.stringify({
          left: parseInt(host.style.left, 10), top: parseInt(host.style.top, 10),
        }));
      } catch (err) { /* ignore */ }
    });

    shadow.getElementById("close").addEventListener("click", function () {
      closeTarget();
      host.remove(); host = null;
    });
    shadow.getElementById("fold").addEventListener("click", function () {
      collapsed = !collapsed;
      shadow.getElementById("bd").style.display = collapsed ? "none" : "";
      shadow.getElementById("ft").style.display = collapsed ? "none" : "";
      this.textContent = collapsed ? "展开" : "收起";
      if (collapsed) closeTarget();
    });
    shadow.getElementById("rescan").addEventListener("click", function () { render(parse(), true); });
    shadow.getElementById("sort").addEventListener("click", function () {
      sortDir = -sortDir;
      this.textContent = sortDir === -1 ? "价格↓" : "价格↑";
      render(parse(), true);
      renderTarget();
    });
    shadow.getElementById("prices").addEventListener("click", function () { refreshAllPrices(this); });
    shadow.getElementById("copy").addEventListener("click", function () {
      var data = parse();
      var text = data.list.map(function (x) { return x.asin; }).join("\n");
      var b = shadow.getElementById("copy");
      var old = b.textContent;
      var done = function () { b.textContent = "已复制 " + data.count + " 个"; setTimeout(function () { b.textContent = old; }, 1200); };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, done);
      } else {
        var ta = document.createElement("textarea");
        ta.value = text; document.body.appendChild(ta); ta.select();
        try { document.execCommand("copy"); } catch (e) { /* ignore */ }
        ta.remove(); done();
      }
    });

    var benchInput = shadow.getElementById("bench");
    try { benchInput.value = localStorage.getItem("amzBenchInput") || ""; } catch (e) { /* ignore */ }
    benchInput.addEventListener("input", function () {
      try { localStorage.setItem("amzBenchInput", benchInput.value); } catch (e) { /* ignore */ }
      showMsg("");
    });
    benchInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter") submitBench();
    });
    benchInput.addEventListener("change", function () {
      if (extractAsin(benchInput.value)) submitBench();
    });
    if (extractAsin(benchInput.value)) setTimeout(submitBench, 300);
  }

  function showMsg(text) {
    if (!shadow) return;
    var m = shadow.getElementById("msg");
    m.textContent = text || "";
    m.style.display = text ? "block" : "none";
  }

  function submitBench() {
    var raw = (shadow.getElementById("bench").value || "").trim();
    var asin = extractAsin(raw);
    if (!asin) { showMsg("请粘贴含 /dp/ASIN 的商品链接"); return; }
    showMsg("");
    loadTarget(asin);
  }

  function render(data, force) {
    if (!host) build();
    var sig = data.current + "|" + data.count + "|" + data.list.map(function (x) { return x.asin; }).join(",");
    if (!force && sig === lastSig) return;
    lastSig = sig;
    shadow.getElementById("cnt").textContent = data.count;
    var bd = shadow.getElementById("bd");
    var benchRow = bd.querySelector(".bench");
    var msgBox = bd.querySelector("#msg");
    bd.textContent = "";
    bd.appendChild(benchRow);
    bd.appendChild(msgBox);
    if (data.category) {
      var cat = el("div", "cat", "");
      var cb = el("b", "", "分类");
      var tx = el("span", "tx", data.category);
      tx.title = data.category;
      var cp = el("button", "cp", "复制");
      cp.title = "复制分类";
      cp.addEventListener("click", function () {
        var text = data.category || "";
        var old = cp.textContent;
        var done = function () { cp.textContent = "已复制"; setTimeout(function () { cp.textContent = old; }, 1200); };
        var fallback = function () {
          var ta = document.createElement("textarea");
          ta.value = text; document.body.appendChild(ta); ta.select();
          try { document.execCommand("copy"); } catch (e) { /* ignore */ }
          ta.remove();
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(done, function () { fallback(); done(); });
        } else {
          fallback(); done();
        }
      });
      cat.appendChild(cb);
      cat.appendChild(tx);
      cat.appendChild(cp);
      bd.appendChild(cat);
    }

    if (!prices[data.current]) prices[data.current] = priceFromDom();
    data.list.forEach(function (item) {
      if (prices[item.asin]) return;
      var cached = cacheGet(item.asin);
      if (cached && cached.price) prices[item.asin] = cached.price;
    });
    if (!data.list.length) {
      bd.appendChild(el("div", "empty", "未解析到 ASIN"));
      return;
    }
    var all = data.list.slice();
    all.sort(function (a, b) {
      var pa = priceValue(prices[a.asin]);
      var pb = priceValue(prices[b.asin]);
      if (pa < 0 && pb < 0) return a.asin.localeCompare(b.asin);
      if (pa < 0) return 1;
      if (pb < 0) return -1;
      return sortDir === 1 ? pa - pb : pb - pa;
    });
    all.forEach(function (item) {
      var isMe = item.asin === data.current;
      var row = el("div", "row" + (isMe ? " me" : ""));
      row.setAttribute("data-row", item.asin);
      var a = el("a", "a", item.asin);
      a.href = location.origin + "/dp/" + item.asin;
      a.target = "_blank";
      a.rel = "noreferrer";
      row.appendChild(a);
      row.appendChild(el("span", "d", item.dims || ""));
      var p = el("span", "p", prices[item.asin] || "—");
      p.setAttribute("data-price", item.asin);
      row.appendChild(p);
      bd.appendChild(row);
    });
    autoFetchPrices(data);
  }

  /* ---------------- 目标商品面板 ---------------- */
  function closeTarget() {
    if (target.host) target.host.remove();
    target.host = null;
    target.shadow = null;
  }

  function targetBuild() {
    if (target.host) { target.host.style.display = ""; return; }
    var h = document.createElement("div");
    h.id = "amz-asin-target-root";
    h.style.cssText = "position:fixed;z-index:2147483646;";
    var sh = h.attachShadow({ mode: "open" });
    sh.innerHTML = [
      "<style>",
      ":host{all:initial}",
      ".card{width:340px;background:#fff;border:1px solid #d5dbe3;border-radius:8px;",
      "box-shadow:0 8px 24px rgba(15,23,42,.18);font:12px/1.5 -apple-system,'Segoe UI',sans-serif;",
      "color:#1c2430;overflow:hidden}",
      ".hd{display:flex;align-items:center;gap:8px;padding:8px 10px;background:#f3f7ff;",
      "border-bottom:1px solid #dbe6fb}",
      ".hd b{font-size:12.5px;color:#1d4ed8}",
      ".cnt{margin-left:auto;background:#e8f1ff;color:#1d4ed8;border-radius:10px;",
      "padding:1px 8px;font-weight:600}",
      ".x{border:0;background:none;color:#667085;cursor:pointer;font-size:13px;padding:2px 4px}",
      ".ttl{padding:6px 10px 0;color:#667085;font-size:11.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
      ".bd{padding:6px 10px 8px;max-height:320px;overflow:auto}",
      ".a{font-family:ui-monospace,Menlo,Consolas,monospace;color:#146eb4;text-decoration:none;white-space:nowrap}",
      ".a:hover{text-decoration:underline}",
      ".p{margin-left:auto;font-weight:600;color:#b12704;white-space:nowrap}",
      ".row{display:flex;gap:8px;padding:4px 2px;border-bottom:1px dashed #eef1f5;align-items:center}",
      ".row:last-child{border-bottom:0}",
      ".row.me{background:#e8f0ff;border-radius:4px}",
      ".d{color:#667085;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
      ".empty{color:#667085;padding:6px 2px}",
      "</style>",
      '<div class="card">',
      '  <div class="hd"><b>目标商品</b><span class="cnt" id="tcnt">0</span>',
      '    <button class="x" id="tfold" title="收起">收起</button>',
      '    <button class="x" id="tclose" title="关闭">×</button></div>',
      '  <div class="ttl" id="tttl"></div>',
      '  <div class="ttl" id="tcat"></div>',
      '  <div class="bd" id="tbd"></div>',
      "</div>",
    ].join("");
    sh.getElementById("tfold").addEventListener("click", function () {
      if (target.host) target.host.style.display = "none";
    });
    sh.getElementById("tclose").addEventListener("click", closeTarget);
    document.documentElement.appendChild(h);
    target.host = h;
    target.shadow = sh;
  }

  function targetRow(item, isMe) {
    var row = el("div", "row" + (isMe ? " me" : ""));
    var a = el("a", "a", item.asin);
    a.href = location.origin + "/dp/" + item.asin;
    a.target = "_blank";
    a.rel = "noreferrer";
    row.appendChild(a);
    row.appendChild(el("span", "d", item.dims || ""));
    var p = el("span", "p", target.prices[item.asin] || "—");
    p.setAttribute("data-tprice", item.asin);
    row.appendChild(p);
    return row;
  }

  function renderTarget() {
    if (!target.asin) return;
    targetBuild();
    if (target.host) target.host.style.display = "";
    var sh = target.shadow;
    sh.getElementById("tcnt").textContent = target.list.length || (target.loading ? "…" : 0);
    sh.getElementById("tttl").textContent = target.title || (target.loading ? "读取中…" : "");
    var tc = sh.getElementById("tcat");
    if (tc) { tc.textContent = target.category || ""; tc.title = target.category || ""; }
    var bd = sh.getElementById("tbd");
    bd.textContent = "";
    if (target.error) { bd.appendChild(el("div", "empty", target.error)); placeTarget(); return; }
    if (target.loading) { bd.appendChild(el("div", "empty", "正在读取目标商品…")); placeTarget(); return; }
    var list = target.list.slice();
    list.sort(function (a, b) {
      var pa = priceValue(target.prices[a.asin]);
      var pb = priceValue(target.prices[b.asin]);
      if (pa < 0 && pb < 0) return a.asin.localeCompare(b.asin);
      if (pa < 0) return 1;
      if (pb < 0) return -1;
      return sortDir === 1 ? pa - pb : pb - pa;
    });
    list.forEach(function (item) {
      bd.appendChild(targetRow(item, item.asin === target.asin));
    });
    placeTarget();
  }

  function placeTarget() {
    if (!target.host || !host) return;
    var r = host.getBoundingClientRect();
    var w = target.host.getBoundingClientRect().width || 340;
    var left = r.left - w - 12;
    if (left < 8) left = Math.min(window.innerWidth - w - 8, r.right + 12);
    target.host.style.left = Math.max(8, left) + "px";
    target.host.style.top = Math.max(8, r.top) + "px";
  }

  function loadTarget(asin) {
    target.asin = asin;
    target.title = "";
    target.category = "";
    target.list = [];
    target.prices = {};
    target.error = "";
    target.loading = true;
    renderTarget();
    fetchHtml(asin).then(function (html) {
      var t = html.match(/<span id="productTitle"[^>]*>([\s\S]*?)<\/span>/);
      target.title = t ? t[1].replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim().slice(0, 80) : "";
      target.category = categoryFromHtml(html);
      var map = variantsFromHtml(html);
      add(map, asin, []);
      var list = [];
      map.forEach(function (dims, a) { list.push({ asin: a, dims: dimsText(dims) }); });
      target.list = list;
      var p = priceFromHtml(html);
      if (p) target.prices[asin] = p;
      target.loading = false;
      renderTarget();
      targetFetchPrices();
    }).catch(function () {
      target.loading = false;
      target.error = "目标商品读取失败（链接无效或被拦截）";
      renderTarget();
    });
  }

  var targetRunning = false;
  var targetAttempted = {};

  function targetFetchPrices() {
    if (targetRunning) return;
    var queue = target.list.map(function (x) { return x.asin; })
      .filter(function (a) { return !target.prices[a] && !targetAttempted[a]; });
    if (!queue.length) return;
    targetRunning = true;
    var i = 0;
    function next() {
      if (i >= queue.length) {
        targetRunning = false;
        renderTarget();
        return;
      }
      var batch = queue.slice(i, i + 2);
      i += 2;
      batch.forEach(function (a) { targetAttempted[a] = true; });
      Promise.all(batch.map(function (a) {
        return fetchAsin(a).then(function (d) { return { a: a, price: d.price }; })
          .catch(function () { return { a: a, price: "" }; });
      })).then(function (rows) {
        rows.forEach(function (r) {
          target.prices[r.a] = r.price || "无价格";
          if (target.shadow) {
            var node = target.shadow.querySelector('[data-tprice="' + r.a + '"]');
            if (node) node.textContent = target.prices[r.a];
          }
        });
        setTimeout(next, 300);
      });
    }
    next();
  }

  /* ---------------- 启动 ---------------- */
  function refresh() {
    if (!isProductPage()) return;
    render(parse());
  }

  var timer = null;
  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(refresh, 600);
  }

  function boot() {
    refresh();
    var root = document.querySelector("#dp") || document.querySelector("#twister_feature_div") || document.body;
    new MutationObserver(schedule).observe(root, { childList: true, subtree: true });
    window.addEventListener("resize", function () {
      clampHost();
      placeTarget();
    });
    window.__asinParser = parse;
  }

  try {
    chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
      if (!msg || msg.type !== "asin:summary") return;
      var d = parse();
      sendResponse({
        ok: true, count: d.count, current: d.current,
        price: prices[d.current] || priceFromDom(),
        category: d.category || "",
        asins: d.list.map(function (x) { return x.asin; }),
      });
    });
  } catch (e) { /* 非扩展环境忽略 */ }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
