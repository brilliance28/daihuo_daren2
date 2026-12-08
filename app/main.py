# -*- coding: utf-8 -*-
"""美妆带货智能体工作台 — FastAPI 入口。

步骤 ① 后端骨架 + 步骤 ② 工作流链路 + 步骤 ③ 蝉妈妈双模式 +
步骤 ④ 看板渲染 + 前端工作台（左表单右看板）+ 后台管理页。
"""
from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import deps
from app.admin.router import auth_router, router as admin_router
from app.chanmama.router import router as chanmama_router
from app.history.router import router as history_router
from app.workflow.router import router as workflow_router

app = FastAPI(title="美妆带货智能体工作台", version="0.1.0")

app.include_router(auth_router, prefix="/api")
app.include_router(admin_router, prefix="/api", dependencies=[Depends(deps.require_password_changed)])
app.include_router(history_router, prefix="/api", dependencies=[Depends(deps.require_password_changed)])
app.include_router(workflow_router, prefix="/api", dependencies=[Depends(deps.require_password_changed)])
app.include_router(chanmama_router, prefix="/api", dependencies=[Depends(deps.require_password_changed)])

app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")


@app.get("/health")
def health():
    return {"ok": True, "service": "beauty-workbench", "version": "0.1.0"}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    return templates.TemplateResponse(request, "admin.html")
