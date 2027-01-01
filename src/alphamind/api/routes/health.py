from typing import Any

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from fastapi import APIRouter, Response
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from alphamind import __version__
from alphamind.config import engine

router = APIRouter()


@router.get("/healthz")
def health() -> dict[str, bool]:
    return {"alive": True}


def readiness() -> dict[str, Any]:
    try:
        db = engine()
        expected = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
        with db.connect() as conn:
            revisions = MigrationContext.configure(conn).get_current_heads()
    except ValidationError:
        return {"ready": False, "reason": "invalid_config"}
    except SQLAlchemyError:
        return {"ready": False, "reason": "database_unavailable"}
    except (CommandError, OSError, RuntimeError):
        return {"ready": False, "reason": "migration_config"}
    ready = bool(expected and revisions == (expected,))
    return {
        "ready": ready,
        "reason": "ok" if ready else "schema_mismatch",
        "expected": expected,
        "actual": revisions,
    }


@router.get("/readyz")
def ready(response: Response) -> dict[str, Any]:
    result = readiness()
    if not result["ready"]:
        response.status_code = 503
    return result


@router.get("/")
def overview() -> dict[str, Any]:
    return {
        "name": "AlphaMind",
        "version": __version__,
        "readiness": readiness(),
        "synthetic_only": True,
        "docs": "/docs",
        "admin": "/admin/",
        "history": "/admin/history.html",
        "backtest": "/admin/backtest.html",
        "post": ["/api/v1/snapshots/seed", "/api/v1/snapshots/verify", "/api/v1/models/verify"],
    }
