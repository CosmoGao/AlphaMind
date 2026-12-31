import os
import secrets
import subprocess
import time
from contextlib import contextmanager

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from alembic import command
from alphamind.api.app import app
from alphamind.api.routes import health
from alphamind.config import Settings
from alphamind.db.session import database


def docker(*args, env=None):
    return subprocess.check_output(["docker", *args], env=env, text=True).strip()


@contextmanager
def postgres():
    if port := os.environ.get("ALPHAMIND_TEST_PORT"):
        yield port, os.environ["ALPHAMIND_TEST_PASSWORD"]
        return
    password = secrets.token_hex(24)
    container = docker(
        "run",
        "--rm",
        "-d",
        "-p",
        "127.0.0.1::5432",
        "-e",
        "POSTGRES_USER=alphamind",
        "-e",
        "POSTGRES_PASSWORD",
        "postgres:16-alpine",
        env={**os.environ, "POSTGRES_PASSWORD": password},
    )
    try:
        for _ in range(100):
            if (
                subprocess.run(
                    [
                        "docker",
                        "exec",
                        container,
                        "pg_isready",
                        "-h",
                        "127.0.0.1",
                        "-U",
                        "alphamind",
                    ],
                    stdout=subprocess.DEVNULL,
                    check=False,
                ).returncode
                == 0
            ):
                break
            time.sleep(0.2)
        yield docker("port", container, "5432/tcp").split(":")[-1], password
    finally:
        docker("stop", "-t", "3", container)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("HTTP_TARGETS", "RUNNER_TOKEN", "MODEL_KEY", "CLI_ENGINE", "ADMIN_TOKEN"):
        monkeypatch.delenv("ALPHAMIND_" + name, raising=False)


@pytest.fixture(scope="session")
def pg():
    with postgres() as (port, password):
        settings = Settings(
            _env_file=None, db_host="127.0.0.1", db_port=int(port), db_password=password
        )
        schema = "test_" + secrets.token_hex(10)
        engine = create_engine(
            settings.url(), connect_args={"options": f"-c search_path={schema} -c timezone=UTC"}
        )
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
                cfg = Config("alembic.ini")
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
                command.check(cfg)
            yield engine
        finally:
            with engine.begin() as conn:
                conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
            engine.dispose()


@pytest.fixture
def db(pg):
    with pg.connect() as conn:
        tx = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as session:
            yield session
        tx.rollback()


@pytest.fixture
def client(pg, db, monkeypatch):
    token = secrets.token_hex(32)
    monkeypatch.setenv("ALPHAMIND_ADMIN_TOKEN", token)
    monkeypatch.setattr(health, "engine", lambda: pg)

    def isolated():
        with (
            Session(bind=db.bind, join_transaction_mode="create_savepoint") as session,
            session.begin(),
        ):
            yield session

    app.dependency_overrides[database] = isolated
    try:
        with TestClient(app) as test:
            test.headers["Authorization"] = "Bearer " + token
            yield test
    finally:
        app.dependency_overrides.clear()
