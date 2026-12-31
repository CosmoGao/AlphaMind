import logging
import re
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, Engine, create_engine


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ALPHAMIND_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    db_host: str = Field(default="127.0.0.1", min_length=1)
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_password: SecretStr

    @field_validator("db_password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().strip()) < 16:
            raise ValueError("请设置独立随机数据库密码（至少 16 位）")
        return value

    def url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username="alphamind",
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database="alphamind",
        )


@lru_cache
def engine() -> Engine:
    return create_engine(
        Settings().url(),
        hide_parameters=True,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3, "options": "-c timezone=UTC"},
    )


class SecretRedactor(logging.Filter):
    pattern = re.compile(r"""(?ix)
        (?:bearer\s+|(?:api[_-]?key|authorization|password|secret|token)["']?\s*[:=]\s*["']?(?:bearer\s+)?)[^\s,;"']+
        |sk-[\w-]+|://[^/\s]+:[^/\s]+@
    """)

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.pattern.sub("[已隐藏]", record.getMessage())
        record.args = ()
        record.exc_info = None
        record.exc_text = None
        return True
