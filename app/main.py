from pathlib import Path
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from app.api import tasks, users, oj
from app.core.errors import AppError
from app.core.middleware import request_log


def create_app(*, legacy=False):
    """Legacy API is available only to regression tests; do not mix with OJ database."""
    app = FastAPI(title='FBA Online Judge · 在线编程评测平台', version='2.0.0')
    app.middleware('http')(request_log)
    app.include_router(users.router, prefix='/api/v1')
    app.include_router(tasks.router if legacy else oj.router, prefix='/api/v1')

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError):
        headers = {'WWW-Authenticate': 'Bearer'} if exc.status_code == 401 else None
        return JSONResponse(status_code=exc.status_code, content={'detail': exc.detail}, headers=headers)

    @app.get('/health', tags=['健康检查'])
    def health():
        return {'status': 'ok'}

    @app.get('/favicon.ico', include_in_schema=False)
    def favicon():
        # Browsers request this automatically; avoid a noisy 404 in real UI audits.
        return Response(status_code=204)

    app.mount('/', StaticFiles(directory=Path(__file__).parent / 'static', html=True), name='oj')
    return app


app = create_app()
