from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import tasks, users
from app.core.errors import AppError
from app.core.middleware import request_log


app = FastAPI(title='rickyyys-fba · 任务管理后端', version='1.0.0')
app.middleware('http')(request_log)
app.include_router(users.router, prefix='/api/v1')
app.include_router(tasks.router, prefix='/api/v1')


@app.exception_handler(AppError)
async def handle_app_error(request: Request, exc: AppError):
    headers = {'WWW-Authenticate': 'Bearer'} if exc.status_code == 401 else None
    return JSONResponse(status_code=exc.status_code, content={'detail': exc.detail}, headers=headers)


@app.get('/health', tags=['健康检查'])
def health():
    # 仅表示 HTTP 进程存活，不代表数据库和 Broker 健康。
    return {'status': 'ok'}


# 原生 HTML/CSS/JS 演示页面，与 API 同源，不需要额外前端服务器。
app.mount('/', StaticFiles(directory=Path(__file__).parent / 'static', html=True), name='demo')
