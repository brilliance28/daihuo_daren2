# -*- coding: utf-8 -*-
"""美妆带货智能体工作台 — FastAPI 入口。

步骤 ① 后端骨架 + 步骤 ② 工作流链路 + 步骤 ③ 蝉妈妈双模式 +
步骤 ④ 看板渲染 + 前端工作台（左表单右看板）+ 后台管理页。
"""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import deps
from app.admin.router import auth_router, router as admin_router
from app.chanmama.router import router as chanmama_router
from app.chanxuan.router import public_router as chanxuan_public_router, router as chanxuan_router
from app.feedback.router import router as feedback_router
from app.history.router import router as history_router
from app.toolbox.router import router as toolbox_router
from app.workflow.router import router as workflow_router

from app.config import ROOT
from app.db.init_db import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="美妆带货智能体工作台", version="0.1.0", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Pydantic errors may include rejected passwords or API keys as input.
    errors = [{k: e[k] for k in ("loc", "msg", "type")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})

app.include_router(auth_router, prefix="/api")
app.include_router(admin_router, prefix="/api", dependencies=[Depends(deps.require_admin)])
app.include_router(history_router, prefix="/api", dependencies=[Depends(deps.require_password_changed)])
app.include_router(workflow_router, prefix="/api", dependencies=[Depends(deps.require_password_changed)])
app.include_router(chanmama_router, prefix="/api", dependencies=[Depends(deps.require_password_changed)])
app.include_router(chanxuan_public_router, prefix="/api")
app.include_router(chanxuan_router, prefix="/api", dependencies=[Depends(deps.require_admin)])
app.include_router(toolbox_router, prefix="/api", dependencies=[Depends(deps.require_password_changed)])
app.include_router(feedback_router, prefix="/api")

app.mount("/static", StaticFiles(directory=ROOT / "app" / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "app" / "templates")


@app.get("/health")
def health():
    return {"ok": True, "service": "beauty-workbench", "version": "0.1.0"}


@app.get("/", response_class=HTMLResponse)
@app.get("/hub", response_class=HTMLResponse)
@app.get("/toolbox", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    return templates.TemplateResponse(request, "admin.html")
