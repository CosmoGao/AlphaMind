import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from alphamind import __version__
from alphamind.api.routes import health, models, snapshots
from alphamind.config import SecretRedactor
from alphamind.domain.pit import SnapshotConflict

for name in ("uvicorn.error", "uvicorn.access", "alphamind"):
    logging.getLogger(name).addFilter(SecretRedactor())

app = FastAPI(title="AlphaMind · 合成验证", version=__version__)
for router in (health.router, snapshots.router, models.router):
    app.include_router(router)


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": "请求字段无效，请核对接口文档"}, status_code=422)


@app.exception_handler(SnapshotConflict)
async def snapshot_conflict(request: Request, exc: SnapshotConflict) -> JSONResponse:
    return JSONResponse({"code": exc.code, "detail": str(exc)}, status_code=409)


@app.exception_handler(ValueError)
async def invalid_state(request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse({"detail": "无法执行，请检查合成数据、运行时或任务状态"}, status_code=409)
