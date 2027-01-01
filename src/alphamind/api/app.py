import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from alphamind import __version__
from alphamind.api.routes import backtest, health, history, models, research, snapshots
from alphamind.config import SecretRedactor
from alphamind.domain.backtest.store import NotFound
from alphamind.domain.pit import SnapshotConflict
from alphamind.sources.common import SourceError

for name in ("uvicorn.error", "uvicorn.access", "alphamind"):
    logging.getLogger(name).addFilter(SecretRedactor())

app = FastAPI(title="AlphaMind · 智策", version=__version__)
for router in (
    health.router,
    snapshots.router,
    models.router,
    history.router,
    research.router,
    backtest.router,
):
    app.include_router(router)


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": "请求字段无效，请核对接口文档"}, status_code=422)


@app.exception_handler(SnapshotConflict)
async def snapshot_conflict(request: Request, exc: SnapshotConflict) -> JSONResponse:
    return JSONResponse({"code": exc.code, "detail": str(exc)}, status_code=409)


@app.exception_handler(SourceError)
async def invalid_history(request: Request, exc: SourceError) -> JSONResponse:
    return JSONResponse(
        {"code": str(exc), "detail": "历史批次冲突，请核对来源与版本。"}, status_code=409
    )


@app.exception_handler(NotFound)
async def missing_backtest(request: Request, exc: NotFound) -> JSONResponse:
    return JSONResponse({"detail": "未找到回测实验或指定日期。"}, status_code=404)


@app.exception_handler(ValueError)
async def invalid_state(request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse({"detail": "无法执行，请检查合成数据、运行时或任务状态"}, status_code=409)


@app.middleware("http")
async def privacy(request: Request, call_next: RequestResponseEndpoint) -> Response:
    response = await call_next(request)
    if request.url.path.startswith(
        ("/admin", "/api/v1/models", "/api/v1/history", "/api/v1/backtest")
    ):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
            "object-src 'none'; form-action 'none'"
        )
    return response


app.mount(
    "/admin", StaticFiles(directory=Path(__file__).with_name("static"), html=True), name="admin"
)
