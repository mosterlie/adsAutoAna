# -*- coding: utf-8 -*-
"""服务入口: 提供 API + 静态前端

启动:
    python -m uvicorn backend.main:app --host 127.0.0.1 --port 8320
或:
    python run.py
"""
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI                       # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles      # noqa: E402

import config                                     # noqa: E402
from backend import amazon_store                  # noqa: E402
from backend import database as db                # noqa: E402
from backend.ad_creator_api import router as ad_creator_router  # noqa: E402
from backend.ads_fact_api import router as ads_fact_router  # noqa: E402
from backend.ads_ops.api import router as ads_actions_router  # noqa: E402
from backend.ads_ops.query_api import router as ads_query_router  # noqa: E402
from backend.agent.api import router as agent_router  # noqa: E402
from backend.api import router                    # noqa: E402
from backend.auto_collect import router as auto_collect_router  # noqa: E402
from backend.campaign_probe_api import router as probe_router  # noqa: E402
from backend.daily_probe_api import router as daily_router  # noqa: E402
from backend.login_accounts import router as login_accounts_router  # noqa: E402
from backend.quick_login import router as quick_login_router      # noqa: E402

FRONTEND_DIR = os.path.join(config.BASE_DIR, "frontend")

app = FastAPI(title="赛狐广告数据平台", version="1.0")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

db.init_db()


@app.on_event("startup")
def _start_daily_scheduler() -> None:
    """每天 02:00 自动采集：按启用的登陆账号配置逐套完成 1-5 步；失败不补偿。"""
    from backend.scheduler import start_scheduler
    start_scheduler()


app.include_router(router)
app.include_router(login_accounts_router)  # 登陆账号配置（多套/启停）
app.include_router(quick_login_router)     # 9222 选账号自动登录并同步登录态
app.include_router(auto_collect_router)    # 自动采集执行与记录
app.include_router(ad_creator_router)      # 广告创建(自 autoAds 平移)
app.include_router(ads_fact_router)        # 广告产品级分时查询
app.include_router(probe_router)           # 活动全量取数（各层级）
app.include_router(daily_router)           # 按天全量取数（三体系+分时+搜索词）
app.include_router(ads_actions_router)     # 广告写动作（预览/确认/执行/审计）
app.include_router(ads_query_router)       # 统一只读查询 + 工具清单
app.include_router(agent_router)           # Agent 分析/策略编排

if os.path.isdir(FRONTEND_DIR):
    class NoCacheStatic(StaticFiles):
        """前端资源每次都回源校验

        StaticFiles 默认不发 Cache-Control, 浏览器会按启发式缓存 app.js,
        改完前端刷新看不到新代码(这在本地工具里很容易踩)。这里强制 no-cache:
        仍带 ETag/Last-Modified, 未变时 304, 开销可忽略。
        """

        async def get_response(self, path, scope):
            resp = await super().get_response(path, scope)
            resp.headers["Cache-Control"] = "no-cache"
            return resp

    app.mount("/static", NoCacheStatic(directory=FRONTEND_DIR), name="static")


def _asset_version() -> str:
    """静态资源指纹（文件名 + mtime + 大小）。

    index.html 里的 css/js 引用会带上 ?v=指纹：文件一改指纹就变，
    浏览器不会再拿旧缓存渲染（此前出现过「代码已更新、页面还是老布局」）。
    """
    h = hashlib.md5()
    for name in ("style.css", "app.js"):
        try:
            st = os.stat(os.path.join(FRONTEND_DIR, name))
            h.update(f"{name}:{st.st_mtime_ns}:{st.st_size}".encode())
        except OSError:
            continue
    return h.hexdigest()[:10]


@app.get("/agent")
def agent_page():
    """广告智能体统一工作台。"""
    return FileResponse(os.path.join(FRONTEND_DIR, "agent.html"))


@app.get("/campaign-analysis")
def campaign_analysis_page():
    """活动级多维分析与策略。"""
    return FileResponse(os.path.join(FRONTEND_DIR, "campaign-analysis.html"))


@app.get("/rank-monitor")
def rank_monitor_page():
    """搜索词排名快照（我方产品在第几页/第几位）。"""
    return FileResponse(os.path.join(FRONTEND_DIR, "rank-monitor.html"))


@app.get("/asin-scan")
def asin_scan_page():
    """搜索结果 ASIN 扫描结果展示。"""
    return FileResponse(os.path.join(FRONTEND_DIR, "asin-scan.html"))


@app.get("/campaign-groups")
def campaign_groups_page():
    """赛狐实时活动与广告组总览。"""
    return FileResponse(os.path.join(FRONTEND_DIR, "campaign-groups.html"))


@app.get("/search-ops")
def search_ops_page():
    """搜索词/ASIN 指令任务。"""
    return FileResponse(os.path.join(FRONTEND_DIR, "search-ops.html"))


@app.get("/")
def index():
    path = os.path.join(FRONTEND_DIR, "index.html")
    try:
        with open(path, encoding="utf-8") as fh:
            html = fh.read()
    except OSError:
        return FileResponse(path)
    v = _asset_version()
    html = html.replace("/static/style.css", f"/static/style.css?v={v}")
    html = html.replace("/static/app.js", f"/static/app.js?v={v}")
    return Response(html, media_type="text/html",
                    headers={"Cache-Control": "no-cache, must-revalidate"})


@app.get("/favicon.ico")
def favicon():
    from fastapi import Response
    return Response(status_code=204)


@app.get("/amz-media/{parent}/{term}/{stem}")
def amz_media(parent: str, term: str, stem: str):
    """本地主图: <父ASIN>/主图/<搜索词>/<顺位>_<ASIN>.<ext>

    页面看竞品图时走这里(读本地文件), 不再去亚马逊的图片 CDN 取,
    扩展名不固定, 由 backend.amazon_store.resolve_image 逐个试(并做目录穿越校验)。
    """
    from fastapi import Response
    path = amazon_store.resolve_image(parent, term, stem)
    if not path:
        return Response(status_code=404)
    return FileResponse(
        path, headers={"Cache-Control": "public, max-age=604800"})
