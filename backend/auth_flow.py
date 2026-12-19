# -*- coding: utf-8 -*-
"""登录态全流程（赛狐 / 店小秘）

流程:
  1. open    在 9222 调试 Chrome 打开两个登录页（fresh=True 时先清旧 Cookie/站点数据）
  2. login   在页面内模拟填写账号/密码 + 图形验证码 OCR（ddddocr），提交并校验登录成功
  3. sync    复用现网「同步登录态」按钮同一套逻辑，把两站当前登录 Cookie 存下来
  4. collect 数据采集：调用「每日最新采集」+ browser_toolkit「每日自动同步」任务
  5. logout  用已保存的登录 Cookie 直接请求两站的退出接口，不走页面点击

用法:
  python3 -m backend.auth_flow open
  python3 -m backend.auth_flow login --sellfox-user 138... --sellfox-pass ... \
      --dxm-user account --dxm-pass ...
  python3 -m backend.auth_flow sync
  python3 -m backend.auth_flow collect
  python3 -m backend.auth_flow logout
  python3 -m backend.auth_flow run --sellfox-user ... --sellfox-pass ... \
      --dxm-user ... --dxm-pass ... [--collector pkg.mod:func]

账号密码也可用环境变量: SELLFOX_ACCOUNT / SELLFOX_PASSWORD / DXM_ACCOUNT / DXM_PASSWORD
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional

import config

SITE_LABELS = {"sellfox": "赛狐", "dianxiaomi": "店小秘"}
SITE_DOMAINS = {"sellfox": "sellfox.com", "dianxiaomi": "dianxiaomi.com"}
SITE_ORIGINS = {"sellfox": "https://www.sellfox.com",
                "dianxiaomi": "https://www.dianxiaomi.com"}
LOGIN_URLS = {
    "sellfox": "https://www.sellfox.com/amzup-web-main/login.html",
    "dianxiaomi": "https://www.dianxiaomi.com/index.htm?ts=1797556679",
}
# 退出接口（来自页面真实点击时的网络请求抓包）
LOGOUT_REQUESTS = {
    "sellfox": {
        "method": "POST",
        "url": "https://www.sellfox.com/api/logout.json",
        "referer": "https://www.sellfox.com/amzup-web-main/web/dashboard.html",
        "origin": "https://www.sellfox.com",
    },
    "dianxiaomi": {
        "method": "GET",
        "url": "https://www.dianxiaomi.com/user/loginOut.htm",
        "referer": "https://www.dianxiaomi.com/web/home",
        "origin": "",
    },
}
_ACCOUNT_PROBES = {
    "sellfox": ("https://www.sellfox.com/api/account/user.json",
                "https://www.sellfox.com/"),
    "dianxiaomi": ("https://www.dianxiaomi.com/api/userIn.json",
                   "https://www.dianxiaomi.com/web/home"),
}
_OCR = None


# ───────────────────────── CDP 基础 ─────────────────────────

def _base_url() -> str:
    return str(config.CDP_URL).rstrip("/")


def _http_json(path: str, method: str = "GET", timeout: float = 10) -> Any:
    req = urllib.request.Request(_base_url() + path, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _list_pages() -> List[Dict[str, Any]]:
    try:
        return [p for p in _http_json("/json/list") if p.get("type") == "page"]
    except Exception:
        return []


def _new_tab(url: str = "about:blank") -> Dict[str, Any]:
    safe = urllib.parse.quote(url, safe=":/?=&%#")
    return _http_json("/json/new?" + safe, method="PUT")


class _Page:
    """单个页面目标的同步 CDP 连接"""

    def __init__(self, ws_url: str):
        import websocket
        self.ws = websocket.create_connection(
            ws_url, max_size=32 * 1024 * 1024, timeout=20)
        self._id = 0

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:       # noqa: BLE001
            pass

    def __enter__(self) -> "_Page":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def send(self, method: str, params: Optional[Dict[str, Any]] = None,
             timeout: float = 30) -> Dict[str, Any]:
        self._id += 1
        msg_id = self._id
        self.ws.send(json.dumps({"id": msg_id, "method": method,
                                 "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.ws.settimeout(max(0.5, deadline - time.time()))
            try:
                msg = json.loads(self.ws.recv())
            except Exception:   # noqa: BLE001
                continue
            if msg.get("id") != msg_id:
                continue
            if msg.get("error"):
                raise RuntimeError(f"{method}: {msg['error']}")
            return msg.get("result") or {}
        raise TimeoutError(f"CDP {method} 超时")

    def eval(self, expression: str, await_promise: bool = True,
             timeout: float = 20) -> Any:
        res = self.send("Runtime.evaluate", {
            "expression": expression,
            "awaitPromise": await_promise,
            "returnByValue": True,
        }, timeout)
        if res.get("exceptionDetails"):
            detail = res["exceptionDetails"]
            raise RuntimeError(f"页面脚本异常: {json.dumps(detail)[:300]}")
        return (res.get("result") or {}).get("value")

    def goto(self, url: str) -> None:
        self.send("Page.enable")
        self.send("Page.navigate", {"url": url}, timeout=30)


def _find_tab(site: str) -> Optional[Dict[str, Any]]:
    domain = SITE_DOMAINS[site]
    pages = _list_pages()
    for p in pages:
        if domain in ((p.get("url") or "") + (p.get("title") or "")):
            return p
    # 标题可能尚未加载，再用绝对 URL 兜底
    for p in pages:
        if p.get("url", "").startswith("http") and domain in p.get("url", ""):
            return p
    return None


def _ensure_browser() -> bool:
    """确保 9222 可用；返回是否本次新拉起（不触发旧 Cookie 自动回填）"""
    from backend.amazon import cdp_alive, ensure_cdp, find_chrome
    if cdp_alive(config.CDP_URL):
        return False
    if not find_chrome():
        raise RuntimeError("未找到 Chrome，可在 config.CHROME_EXE_CANDIDATES 配置路径")
    if not ensure_cdp(config.CDP_URL, wait=20):
        raise RuntimeError("已尝试启动调试 Chrome，但 9222 未就绪")
    return True


def _close_tab(tab_id: str) -> bool:
    """关闭指定页面目标，丢弃页面内存态 / bfcache"""
    if not tab_id:
        return False
    try:
        urllib.request.urlopen(f"{_base_url()}/json/close/{tab_id}",
                               timeout=5).read()
        return True
    except Exception:           # noqa: BLE001
        return False


def _clear_site_data(page: _Page, sites: List[str]) -> int:
    """彻底清掉指定站点的缓存 / Cookie / 站点存储；返回删除的 Cookie 数

    - clearBrowserCache: 避免旧页面/跳转缓存
    - Storage.clearDataForOrigin(all): localStorage / IndexedDB / Service Worker /
      Cache Storage / WebSQL 等（主域与 www 域、http/https 都清）
    - Network.deleteCookies: 所有匹配域名的 Cookie（含 .sellfox.com 这类父域）
      多轮删除直到读不到；若仍有残留（极少数分区 Cookie）兜底 clearBrowserCookies
    """
    page.send("Network.enable")
    removed = 0
    try:
        page.send("Network.clearBrowserCache")
    except Exception:           # noqa: BLE001
        pass
    origins = set()
    for site in sites:
        domain = SITE_DOMAINS[site]
        origins.add(SITE_ORIGINS[site])
        for scheme in ("https", "http"):
            for host in ("www." + domain, domain):
                origins.add(f"{scheme}://{host}")
    for origin in sorted(origins):
        try:
            page.send("Storage.clearDataForOrigin",
                      {"origin": origin, "storageTypes": "all"})
        except Exception:       # noqa: BLE001
            pass
    for _ in range(3):
        try:
            cookies = page.send("Network.getAllCookies").get("cookies") or []
        except Exception:       # noqa: BLE001
            break
        matched = [ck for ck in cookies
                   if any(SITE_DOMAINS[s] in str(ck.get("domain") or "")
                          for s in sites)]
        if not matched:
            break
        deleted = 0
        for ck in matched:
            dom = str(ck.get("domain") or "")
            payload: Dict[str, Any] = {
                "name": ck.get("name"), "domain": dom,
                "path": ck.get("path") or "/",
            }
            if ck.get("partitionKey"):
                payload["partitionKey"] = ck["partitionKey"]
            try:
                page.send("Network.deleteCookies", payload)
                removed += 1
                deleted += 1
            except Exception:   # noqa: BLE001
                pass
        if not deleted:
            break
    try:
        left = [ck for ck in (page.send("Network.getAllCookies").get("cookies") or [])
                if any(SITE_DOMAINS[s] in str(ck.get("domain") or "")
                       for s in sites)]
        if left:
            # 最后兜底：仍有删不掉的旧会话 Cookie 时清空浏览器 Cookie
            page.send("Network.clearBrowserCookies")
            removed += len(left)
    except Exception:           # noqa: BLE001
        pass
    return removed


# ───────────────────────── 步骤 1: 打开登录页 ─────────────────────────

def open_login_pages(fresh: bool = True) -> Dict[str, Any]:
    """确保 9222 调试 Chrome 可用，打开两站登录页。

    fresh=True（强制全新登录，不使用之前的登录 Cookie）:
      清除缓存 + 两站域名 Cookie + 站点存储(含 Service Worker) →
      关闭两站所有旧标签页（丢弃 SPA 内存登录态 / bfcache）→
      新建空白标签页，绕过 Service Worker / 禁用缓存并带随机参数打开登录页。
    这样即使之前浏览器已登录过，也会稳定停在未登录的登录页，不会自动登录。
    """
    started = _ensure_browser()
    tabs: Dict[str, Dict[str, Any]] = {}
    removed = 0
    closed = 0
    if fresh:
        pages = _list_pages()
        scratch = pages[0] if pages else _new_tab("about:blank")
        with _Page(scratch["webSocketDebuggerUrl"]) as page:
            removed = _clear_site_data(page, list(SITE_LABELS))
        for p in _list_pages():
            text = f"{p.get('url') or ''} {p.get('title') or ''}"
            if any(SITE_DOMAINS[s] in text for s in SITE_LABELS):
                if _close_tab(p.get("id") or ""):
                    closed += 1
        if not pages:           # 刚才用于清数据的临时空白页也一并关掉
            if _close_tab(scratch.get("id") or ""):
                closed += 1
        time.sleep(0.35)
        for site in ("sellfox", "dianxiaomi"):
            tab = _new_tab("about:blank")
            tabs[site] = tab
            with _Page(tab["webSocketDebuggerUrl"]) as page:
                page.send("Network.enable")
                try:
                    page.send("Network.setBypassServiceWorker", {"bypass": True})
                except Exception:   # noqa: BLE001
                    pass
                try:
                    page.send("Network.setCacheDisabled", {"cacheDisabled": True})
                except Exception:   # noqa: BLE001
                    pass
                sep = "&" if "?" in LOGIN_URLS[site] else "?"
                url = f"{LOGIN_URLS[site]}{sep}_fresh={int(time.time() * 1000)}"
                page.goto(url)
    else:
        pages = _list_pages()
        used_ids = set()
        for site in ("sellfox", "dianxiaomi"):
            domain = SITE_DOMAINS[site]
            target = next((p for p in pages
                           if p.get("id") not in used_ids
                           and domain in (p.get("url") or "")), None)
            if target is None:
                target = _new_tab("about:blank")
            used_ids.add(target.get("id"))
            tabs[site] = target
        for site, tab in tabs.items():
            with _Page(tab["webSocketDebuggerUrl"]) as page:
                page.goto(LOGIN_URLS[site])

    result: Dict[str, Any] = {
        "ok": True, "browser_started": started, "fresh": fresh,
        "cookies_cleared": removed, "tabs_closed": closed, "sites": {},
    }
    for site in ("sellfox", "dianxiaomi"):
        ready = _wait_login_ready(site)
        result["sites"][site] = {
            "label": SITE_LABELS[site], "url": LOGIN_URLS[site],
            "login_form_ready": ready,
        }
    result["ok"] = all(v["login_form_ready"] for v in result["sites"].values())
    return result


def _login_ready_js(site: str) -> str:
    if site == "sellfox":
        return """(()=>{
          const u=document.getElementById('username');
          const p=document.getElementById('password');
          return !!(u && p && document.querySelector('.login_vcode img'));
        })()"""
    return """(()=>{
      return !!(document.querySelector('#exampleInputName')
        && document.querySelector('#exampleInputPassword')
        && document.querySelector('#verifyImgCode')
        && document.querySelector('#loginBtn'));
    })()"""


def _wait_login_ready(site: str, timeout: float = 25) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        tab = _find_tab(site)
        if tab:
            try:
                with _Page(tab["webSocketDebuggerUrl"]) as page:
                    if page.eval(_login_ready_js(site)):
                        if site == "sellfox":
                            # 默认可能停在扫码登录，切到密码登录页签
                            page.eval("""(()=>{
                              const t=[...document.querySelectorAll('.el-tabs__item')]
                                .find(e=>e.innerText.trim()==='密码登录');
                              if(t && !t.classList.contains('is-active')) t.click();
                              return true;
                            })()""")
                            time.sleep(0.2)
                        return True
            except Exception:       # noqa: BLE001
                pass
        time.sleep(0.5)
    return False


# ───────────────────────── 步骤 2: 模拟登录 ─────────────────────────

def _loaded_img_data(page: _Page, selector: str,
                     prev_src: Optional[str] = None,
                     timeout: float = 5) -> tuple:
    """取页面里验证码图片当前显示的 PNG dataURL（canvas 读取，避免再次请求换图）"""
    js = """(()=>{
      const img=document.querySelector(%s);
      if(!img) return JSON.stringify({src:'',ready:false,data:''});
      const src=img.src||'';
      const ready=!!(img.complete && img.naturalWidth>0);
      let data='';
      if(ready){
        try{
          const cv=document.createElement('canvas');
          cv.width=img.naturalWidth; cv.height=img.naturalHeight;
          cv.getContext('2d').drawImage(img,0,0);
          data=cv.toDataURL('image/png');
        }catch(e){ data=''; }
      }
      return JSON.stringify({src:src,ready:ready,data:data});
    })()""" % json.dumps(selector)
    deadline = time.time() + timeout
    last = {"src": "", "ready": False, "data": ""}
    while time.time() < deadline:
        try:
            last = json.loads(page.eval(js) or "{}")
        except Exception:       # noqa: BLE001
            last = {"src": "", "ready": False, "data": ""}
        src = last.get("src") or ""
        if (not prev_src or src != prev_src) and last.get("ready") and last.get("data"):
            return src, last["data"]
        time.sleep(0.25)
    if prev_src and last.get("src") == prev_src and last.get("data"):
        # 站点可能没换图，仍返回当前图让 OCR/登录继续尝试
        return last.get("src") or "", last["data"]
    return last.get("src") or "", last.get("data") or ""


def _ocr_captcha(data_url: str) -> str:
    global _OCR
    if not data_url:
        raise RuntimeError("未读取到验证码图片")
    raw = base64.b64decode(data_url.split(",", 1)[-1])
    try:
        import ddddocr
    except ImportError as exc:
        raise RuntimeError("缺少图形验证码 OCR 依赖 ddddocr，请先安装: pip install ddddocr") from exc
    if _OCR is None:
        _OCR = ddddocr.DdddOcr(show_ad=False)
    return str(_OCR.classification(raw) or "").strip()


def _fill_and_submit(site: str, page: _Page, account: str, password: str,
                     code: str) -> str:
    if site == "sellfox":
        js = """(()=>{
          const setVal=(el,val)=>{
            const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
            s.call(el,val);
            el.dispatchEvent(new Event('input',{bubbles:true}));
            el.dispatchEvent(new Event('change',{bubbles:true}));
          };
          const tab=[...document.querySelectorAll('.el-tabs__item')]
            .find(e=>e.innerText.trim()==='密码登录');
          if(tab && !tab.classList.contains('is-active')) tab.click();
          const u=document.getElementById('username');
          const p=document.getElementById('password');
          if(!u || !p) return 'missing-account-input';
          setVal(u,%s); setVal(p,%s);
          const v=[...document.querySelectorAll('input')]
            .find(i=>i.placeholder && i.placeholder.includes('图形验证码'));
          if(!v) return 'missing-captcha-input';
          setVal(v,%s);
          const ag=[...document.querySelectorAll('.el-checkbox')]
            .find(l=>/阅读并接受/.test(l.innerText||''));
          if(ag && !ag.querySelector('input').checked) ag.querySelector('input').click();
          const btns=[...document.querySelectorAll('button')]
            .filter(b=>b.innerText.trim()==='登录'
              && (b.offsetParent!==null || b.getClientRects().length>0));
          const btn=btns[0] || [...document.querySelectorAll('button')]
            .find(b=>b.innerText.trim()==='登录');
          if(!btn) return 'missing-login-button';
          btn.click();
          return 'ok';
        })()""" % (json.dumps(account), json.dumps(password), json.dumps(code))
    else:
        js = """(()=>{
          const setVal=(el,val)=>{
            const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
            s.call(el,val);
            el.dispatchEvent(new Event('input',{bubbles:true}));
            el.dispatchEvent(new Event('change',{bubbles:true}));
          };
          const u=document.querySelector('#exampleInputName');
          const p=document.querySelector('#exampleInputPassword');
          const v=document.querySelector('#verifyCode');
          if(!u || !p || !v) return 'missing-login-inputs';
          setVal(u,%s); setVal(p,%s); setVal(v,%s);
          const remember=document.querySelector('input[name="remeber"]');
          if(remember && !remember.checked) remember.click();
          const btn=document.querySelector('#loginBtn');
          if(!btn) return 'missing-login-button';
          btn.click();
          return 'ok';
        })()""" % (json.dumps(account), json.dumps(password), json.dumps(code))
    return str(page.eval(js) or "")


def _login_outcome(site: str, page: _Page, timeout: float = 8) -> Dict[str, Any]:
    deadline = time.time() + timeout
    url = ""
    err = ""
    while time.time() < deadline:
        time.sleep(0.35)
        try:
            info = json.loads(page.eval("""(()=>{
              const errs=[...document.querySelectorAll(
                '.el-message, .el-message__content, .el-form-item__error, .error-tip, '
                +'.layui-layer-content, .login-error, .tx-error')]
                .filter(e=>e.getClientRects().length>0)
                .map(e=>(e.innerText||'').trim()).filter(Boolean);
              return JSON.stringify({url:location.href, errs:errs.join(' | ')});
            })()""") or "{}")
        except Exception:       # noqa: BLE001
            continue
        url = str(info.get("url") or "")
        err = str(info.get("errs") or "")
        if site == "sellfox":
            if "login.html" not in url and "sellfox.com" in url:
                return {"ok": True, "url": url, "error": ""}
        else:
            if "/web/" in url:
                return {"ok": True, "url": url, "error": ""}
        if err and any(k in err for k in ("错误", "失败", "不正确", "无效", "密码")):
            return {"ok": False, "url": url, "error": err}
    return {"ok": False, "url": url, "error": err or "登录未跳转"}


def _already_logged_in(site: str, page: _Page) -> bool:
    try:
        url = str(page.eval("location.href") or "")
    except Exception:       # noqa: BLE001
        return False
    if site == "sellfox":
        return "sellfox.com" in url and "login.html" not in url \
            and "/web/" in url
    return "dianxiaomi.com" in url and "/web/" in url


def login_site(site: str, account: str, password: str,
               max_attempts: int = 8, timeout: float = 8,
               progress: Optional[Callable[[str], Any]] = None) -> Dict[str, Any]:
    """在 9222 页面里模拟登录单个站点；图形验证码走 OCR 自动识别并重试"""
    def _emit(msg: str) -> None:
        if progress:
            try:
                progress(msg)
            except Exception:       # noqa: BLE001
                pass

    if not account or not password:
        raise ValueError(f"{SITE_LABELS[site]} 缺少账号或密码")
    if not _wait_login_ready(site, timeout=20):
        raise RuntimeError(f"{SITE_LABELS[site]} 登录页未就绪，请先执行 open")
    tab = _find_tab(site)
    if not tab:
        raise RuntimeError(f"{SITE_LABELS[site]} 未找到对应标签页")
    captcha_selector = ".login_vcode img" if site == "sellfox" else "#verifyImgCode"
    last_err = ""
    with _Page(tab["webSocketDebuggerUrl"]) as page:
        if _already_logged_in(site, page):
            _emit("页面已是登录态，跳过登录")
            return {"ok": True, "already": True, "url": str(page.eval("location.href")),
                    "attempts": 0}
        prev_src = ""
        for attempt in range(1, max_attempts + 1):
            _emit(f"第 {attempt}/{max_attempts} 次：读取验证码图片…")
            src, data_url = _loaded_img_data(page, captcha_selector,
                                             prev_src=prev_src, timeout=5)
            prev_src = src
            code = _ocr_captcha(data_url)
            if not code:
                last_err = "验证码 OCR 结果为空"
                _emit(f"第 {attempt}/{max_attempts} 次：验证码识别为空，换图重试")
                time.sleep(0.6)
                continue
            _emit(f"第 {attempt}/{max_attempts} 次：验证码识别成功，填写表单并提交…")
            filled = _fill_and_submit(site, page, account, password, code)
            if filled != "ok":
                raise RuntimeError(f"{SITE_LABELS[site]} 填写登录表单失败: {filled}")
            _emit(f"第 {attempt}/{max_attempts} 次：等待登录结果跳转…")
            outcome = _login_outcome(site, page, timeout=timeout)
            if outcome.get("ok"):
                _emit(f"第 {attempt} 次登录成功")
                return {"ok": True, "already": False, "url": outcome.get("url"),
                        "attempts": attempt}
            last_err = str(outcome.get("error") or "登录未跳转")
            _emit(f"第 {attempt}/{max_attempts} 次登录未通过：{last_err[:120]}")
            # 登录失败后站点会刷新验证码（src 变化），下一轮等待新图加载
            time.sleep(0.8)
    raise RuntimeError(f"{SITE_LABELS[site]} 登录失败（已重试 {max_attempts} 次）: {last_err}")


# ───────────────────────── 步骤 3: 同步登录态 ─────────────────────────

def sync_login_states(label: str = "") -> Dict[str, Any]:
    """与页面右上角「同步登录态」按钮完全一致: 落盘两站当前登录 Cookie"""
    from backend.api import sync_cookies
    return sync_cookies({"label": label} if label else None)


# ───────────────────────── 步骤 4: 采集（预留） ─────────────────────────

def get_login_context() -> Dict[str, Any]:
    """读取步骤 3 保存的默认账号登录态，供后续采集调用后台接口使用"""
    from backend.cookies import cookie_header, get_default_account
    ctx: Dict[str, Any] = {}
    for site in SITE_LABELS:
        acc = get_default_account(site) or {}
        cookies = acc.get("cookies") or {}
        ctx[site] = {
            "site": site,
            "label": SITE_LABELS[site],
            "account_label": acc.get("label") or "",
            "key": acc.get("key") or "",
            "cookies": cookies,
            "cookie_header": cookie_header(cookies),
            "ua": acc.get("ua") or config.USER_AGENT,
        }
    return ctx


def collect_data(collector: Optional[Callable[[Dict[str, Any]], Any]] = None,
                 progress: Optional[Callable[[str], Any]] = None) -> Dict[str, Any]:
    """步骤 4: 数据采集入口

    默认（collector=None）执行 backend.collect_tasks.run_collect_tasks：
      1) 每日最新采集（顶栏「采集最新」按钮同款功能）
      2) browser_toolkit 每日自动同步定时任务（OrderDailySyncService）
    collector 也可传入自定义回调 collector(ctx)，ctx 来自 get_login_context()：
      ctx["sellfox"]["cookies"] / ["cookie_header"] / ["ua"]
      ctx["dianxiaomi"]["cookies"] / ["cookie_header"] / ["ua"]
    回调返回 dict 且带 ok=False 时认作采集失败；返回值原样放进 result 字段。
    """
    ctx = get_login_context()
    summary = {
        site: {"label": ctx[site]["label"],
               "account_label": ctx[site]["account_label"],
               "cookie_count": len(ctx[site]["cookies"])}
        for site in SITE_LABELS
    }
    if collector is None:
        from backend.collect_tasks import run_collect_tasks
        result = run_collect_tasks(ctx, progress=progress)
    else:
        result = collector(ctx)
    ok = True
    detail = "采集完成"
    if isinstance(result, dict):
        if "ok" in result:
            ok = bool(result.get("ok"))
        detail = str(result.get("detail") or result.get("summary") or detail)
    return {"status": "done" if ok else "failed",
            "detail": detail[:800], "result": result, "context": summary}


# ───────────────────────── 步骤 5: 接口直接退出 ─────────────────────────

def _probe_account_label(site: str, cookies: Dict[str, str], ua: str) -> str:
    """用当前 Cookie 调账号信息接口，返回账号名；空串=会话已失效"""
    if not cookies:
        return ""
    import requests
    url, referer = _ACCOUNT_PROBES[site]
    try:
        resp = requests.get(url, headers={
            "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
            "User-Agent": ua or config.USER_AGENT,
            "Referer": referer,
            "Accept": "application/json, text/plain, */*",
        }, timeout=10, proxies=config.proxy_map())
        body = resp.json()
    except Exception:       # noqa: BLE001
        return ""
    if str(body.get("code")) not in ("0", "200"):
        return ""
    data = body.get("data") or {}
    if site == "sellfox":
        user = data.get("user") or {}
        return str(user.get("mobile") or user.get("accountName")
                   or user.get("nickname") or user.get("id") or "").strip()
    return str(data.get("account") or data.get("id") or "").strip()


def _clear_browser_site(site: str) -> None:
    """接口退出后清掉浏览器里该站点的 Cookie，并把标签页切回登录页"""
    tab = _find_tab(site)
    pages = _list_pages()
    if not pages and not tab:
        return
    target = tab or pages[0]
    try:
        with _Page(target["webSocketDebuggerUrl"]) as page:
            page.send("Network.enable")
            cookies = page.send("Network.getAllCookies").get("cookies") or []
            for ck in cookies:
                dom = str(ck.get("domain") or "")
                if SITE_DOMAINS[site] in dom:
                    try:
                        page.send("Network.deleteCookies", {
                            "name": ck.get("name"), "domain": dom,
                            "path": ck.get("path") or "/",
                        })
                    except Exception:       # noqa: BLE001
                        pass
            if tab:
                page.goto(LOGIN_URLS[site])
    except Exception:       # noqa: BLE001
        pass


def logout_site(site: str, clear_browser: bool = True,
                key: Optional[str] = None, forget: bool = True) -> Dict[str, Any]:
    """直接用步骤 3 保存的 Cookie 调站点退出接口（不走页面点击）

    - 赛狐 /api/logout.json: 服务端会话即时失效
    - 店小秘 /user/loginOut.htm: 服务端返回 302 + Set-Cookie 清除 dxm_* 登录 Cookie
      （该站退出是下发清 Cookie，需按响应清理本地保存的登录态才算真正退出）
    forget=True: 退出后删除本地保存的该账号 Cookie，避免残留可用登录态
    """
    import requests
    from backend.cookies import (delete_account, get_account,
                                get_default_account)
    acc = (get_account(site, key) if key else get_default_account(site)) or {}
    cookies = acc.get("cookies") or {}
    acc_key = acc.get("key") or key or ""
    if not cookies:
        raise RuntimeError(f"{SITE_LABELS[site]} 没有已保存的登录态，无法调用退出接口")
    ua = acc.get("ua") or config.USER_AGENT
    spec = LOGOUT_REQUESTS[site]
    headers = {
        "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
        "User-Agent": ua,
        "Referer": spec["referer"],
        "Accept": "application/json, text/plain, */*",
    }
    if spec.get("origin"):
        headers["Origin"] = spec["origin"]
    params: Dict[str, Any] = {"headers": headers, "timeout": 20,
                              "proxies": config.proxy_map()}
    if spec["method"] == "POST":
        headers["Content-Type"] = "application/json"
        resp = requests.post(spec["url"], data="{}", **params)
    else:
        headers["Accept"] = "text/html,application/xhtml+xml,application/json,*/*"
        resp = requests.get(spec["url"], allow_redirects=False, **params)
    status = int(resp.status_code)
    ok = status < 400
    set_cookie_raw = resp.raw.headers.getlist("Set-Cookie") \
        if hasattr(resp.raw, "headers") and hasattr(resp.raw.headers, "getlist") \
        else [resp.headers.get("Set-Cookie") or ""]
    set_cookie_text = " ; ".join(set_cookie_raw).lower()
    cleared_by_response = any(f"{k}=;" in set_cookie_text
                              for k in ("dxm_i", "dxm_t"))
    alive_label = _probe_account_label(site, cookies, ua) if ok else ""
    server_invalidated = bool(ok and not alive_label)
    if site == "sellfox":
        verified = server_invalidated
    else:
        verified = bool(ok and cleared_by_response)
    if clear_browser:
        _clear_browser_site(site)
    forgotten = False
    if forget and acc_key:
        try:
            delete_account(site, acc_key)
            forgotten = True
        except Exception:       # noqa: BLE001
            forgotten = False
    if verified:
        message = ("已调用退出接口：服务端会话已失效，并已清理本地保存的登录态"
                   if site == "sellfox" else
                   "已调用退出接口：服务端下发清除登录 Cookie，并已清理本地保存的登录态")
    else:
        message = (f"退出结果异常（HTTP {status}，探测账号: {alive_label or '空'}，"
                   f"清Cookie响应头: {'有' if cleared_by_response else '无'}）")
    return {
        "ok": bool(verified),
        "site": site,
        "label": SITE_LABELS[site],
        "account_key": acc_key,
        "logout_api": f"{spec['method']} {spec['url']}",
        "status": status,
        "verified_logged_out": bool(verified),
        "server_session_invalidated": server_invalidated,
        "cookies_cleared_by_response": cleared_by_response,
        "saved_state_removed": forgotten,
        "message": message,
    }


# ───────────────────────── CLI / 全流程 ─────────────────────────

def _load_collector(spec: str) -> Callable[[Dict[str, Any]], Any]:
    mod_name, _, attr = (spec or "").partition(":")
    if not mod_name or not attr:
        raise ValueError("collector 格式应为 pkg.module:func")
    import importlib
    mod = importlib.import_module(mod_name)
    fn = getattr(mod, attr)
    if not callable(fn):
        raise ValueError(f"{spec} 不是可调用对象")
    return fn


def run_flow(sellfox_user: str, sellfox_pass: str,
             dxm_user: str, dxm_pass: str,
             collector: Optional[Callable[[Dict[str, Any]], Any]] = None,
             label: str = "",
             progress: Optional[Callable[[str], Any]] = None) -> Dict[str, Any]:
    """按 1→5 顺序执行完整流程；collector 为步骤 4 预留的采集回调

    progress: 可选进度回调 progress(msg)，用于输出每一步/每次验证码尝试的实时日志。
    """
    def emit(msg: str) -> None:
        if progress:
            try:
                progress(msg)
            except Exception:       # noqa: BLE001
                pass

    result: Dict[str, Any] = {"ok": False, "steps": {}}
    emit("① 打开 9222 登录页（清理旧 Cookie / 缓存 / 站点存储）…")
    result["steps"]["open"] = open_login_pages(fresh=True)
    open_res = result["steps"]["open"] or {}
    if open_res.get("ok"):
        emit(f"① 登录页已就绪（清旧 Cookie {int(open_res.get('cookies_cleared') or 0)} 项"
             f" / 关闭旧标签 {int(open_res.get('tabs_closed') or 0)} 个）")
    else:
        emit("① 登录页打开后未完全就绪，继续尝试登录…")

    creds = {
        "sellfox": (sellfox_user, sellfox_pass),
        "dianxiaomi": (dxm_user, dxm_pass),
    }
    logged_sites: List[str] = []
    synced_keys: Dict[str, str] = {}
    login_res: Dict[str, Any] = {}
    try:
        for site, (account, password) in creds.items():
            site_label = SITE_LABELS.get(site, site)
            emit(f"② 登录{site_label}（账号：{account or '-'}）…")
            try:
                login_res[site] = login_site(
                    site, account, password,
                    progress=lambda m, _l=site_label: emit(f"   {_l}：{m}"))
                if login_res[site].get("ok"):
                    logged_sites.append(site)
                    emit(f"② {site_label} 登录成功")
                else:
                    emit(f"② {site_label} 登录未成功")
            except Exception as exc:        # noqa: BLE001
                login_res[site] = {"ok": False, "error": str(exc)}
                emit(f"② {site_label} 登录失败：{str(exc)[:200]}")
        result["steps"]["login"] = login_res

        if logged_sites:
            emit("③ 同步登录态（保存两站登录 Cookie 并设为默认账号）…")
            sync_res = sync_login_states(label)
            result["steps"]["sync"] = sync_res
            # 本次登录成功的站点设为默认账号，确保步骤 4 采集拿到的就是本次登录态
            from backend.cookies import set_default_account
            for item in sync_res.get("sites") or []:
                site = str(item.get("key") or "")
                site_label = SITE_LABELS.get(site, site)
                acc_key = str((item.get("account") or {}).get("key") or "")
                if item.get("saved") and site in logged_sites and acc_key:
                    synced_keys[site] = acc_key
                    try:
                        set_default_account(site, acc_key)
                    except Exception:       # noqa: BLE001
                        pass
                if item.get("saved"):
                    acc = item.get("account") or {}
                    emit(f"③ {site_label} 登录态已保存（{acc.get('label') or '-'}，"
                         f"{int(item.get('count') or 0)} 项）")
                else:
                    emit(f"③ {site_label} 登录态未保存：{item.get('error') or '未登录'}")
        else:
            result["steps"]["sync"] = {"saved": False, "sites": [],
                                       "error": "两站均未登录成功"}
            emit("③ 两站均未登录成功，跳过同步登录态")

        if logged_sites:
            emit("④ 开始数据采集（每日最新采集 + ERP 每日自动同步）…")
            collect_result = collect_data(collector, progress=emit)
            result["steps"]["collect"] = collect_result
            emit(f"④ 数据采集结束：{str(collect_result.get('detail') or collect_result.get('status') or '')[:400]}")
        else:
            result["steps"]["collect"] = {"status": "skipped",
                                          "detail": "登录未成功，跳过采集"}
            emit("④ 登录未成功，跳过数据采集")
    finally:
        logout_res: Dict[str, Any] = {}
        for site in logged_sites:
            site_label = SITE_LABELS.get(site, site)
            emit(f"⑤ 退出登录{site_label}（调用退出接口 + 清理登录态）…")
            try:
                logout_res[site] = logout_site(
                    site, clear_browser=True, key=synced_keys.get(site),
                    forget=True)
                if (logout_res[site] or {}).get("ok"):
                    emit(f"⑤ {site_label} 已退出并清理本地登录态")
                else:
                    emit(f"⑤ {site_label} 退出结果异常：{str((logout_res[site] or {}).get('message') or '')[:160]}")
            except Exception as exc:        # noqa: BLE001
                # 同步失败没有保存态时，至少把浏览器侧登录清理掉
                try:
                    _clear_browser_site(site)
                except Exception:   # noqa: BLE001
                    pass
                logout_res[site] = {"ok": False, "site": site,
                                    "label": SITE_LABELS[site], "error": str(exc)}
                emit(f"⑤ {site_label} 退出失败：{str(exc)[:200]}")
        if not logged_sites:
            logout_res["detail"] = "没有本次新登录的站点需要退出"
            emit("⑤ 没有本次新登录的站点需要退出")
        result["steps"]["logout"] = logout_res

    login_ok = all((result["steps"]["login"].get(s) or {}).get("ok")
                   for s in SITE_LABELS)
    sync_ok = bool((result["steps"].get("sync") or {}).get("saved"))
    logout_ok = all(v.get("ok") for k, v in (result["steps"].get("logout") or {}).items()
                    if k in logged_sites)
    result["ok"] = bool(login_ok and sync_ok and logout_ok)
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="赛狐/店小秘 登录态全流程")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_cred_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--sellfox-user", default=os_env("SELLFOX_ACCOUNT"))
        p.add_argument("--sellfox-pass", default=os_env("SELLFOX_PASSWORD"))
        p.add_argument("--dxm-user", default=os_env("DXM_ACCOUNT"))
        p.add_argument("--dxm-pass", default=os_env("DXM_PASSWORD"))

    p_open = sub.add_parser("open", help="打开 9222 并进入两站登录页（清旧 cookie）")
    p_open.add_argument("--keep-cookie", action="store_true", help="不清旧 cookie")
    p_login = sub.add_parser("login", help="在两站登录页模拟登录（验证码 OCR）")
    add_cred_args(p_login)
    p_sync = sub.add_parser("sync", help="同步并保存两站当前登录态")
    p_sync.add_argument("--label", default="")
    p_collect = sub.add_parser("collect", help="步骤 4 预留采集入口")
    p_collect.add_argument("--collector", default="", help="采集回调 pkg.module:func")
    p_logout = sub.add_parser("logout", help="直接调用接口退出两站")
    p_logout.add_argument("--keep-browser-cookie", action="store_true",
                          help="不改浏览器 cookie（仅调接口）")
    p_run = sub.add_parser("run", help="完整执行 1→5 流程")
    add_cred_args(p_run)
    p_run.add_argument("--label", default="")
    p_run.add_argument("--collector", default="", help="采集回调 pkg.module:func")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "open":
            out = open_login_pages(fresh=not args.keep_cookie)
        elif args.cmd == "login":
            out = {}
            for site, acc, pwd in (
                    ("sellfox", args.sellfox_user, args.sellfox_pass),
                    ("dianxiaomi", args.dxm_user, args.dxm_pass)):
                try:
                    out[site] = login_site(site, acc or "", pwd or "")
                except Exception as exc:        # noqa: BLE001
                    out[site] = {"ok": False, "error": str(exc)}
        elif args.cmd == "sync":
            out = sync_login_states(args.label)
        elif args.cmd == "collect":
            collector = _load_collector(args.collector) if args.collector else None
            out = collect_data(collector)
        elif args.cmd == "logout":
            out = {}
            for site in SITE_LABELS:
                try:
                    out[site] = logout_site(
                        site, clear_browser=not args.keep_browser_cookie)
                except Exception as exc:        # noqa: BLE001
                    out[site] = {"ok": False, "site": site,
                                 "label": SITE_LABELS[site], "error": str(exc)}
        else:
            collector = _load_collector(args.collector) if args.collector else None
            out = run_flow(args.sellfox_user or "", args.sellfox_pass or "",
                           args.dxm_user or "", args.dxm_pass or "",
                           collector=collector, label=args.label)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        if isinstance(out, dict) and out.get("ok") is False:
            return 1
        if args.cmd in ("login", "logout"):
            return 0 if all(v.get("ok") for v in out.values()) else 1
        return 0
    except Exception as exc:        # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)},
                         ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


def os_env(name: str, default: str = "") -> str:
    import os
    return os.environ.get(name) or default


if __name__ == "__main__":
    raise SystemExit(main())
