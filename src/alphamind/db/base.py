from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, ClassVar

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Created = Annotated[datetime, mapped_column(server_default=sa.func.now())]
Updated = Annotated[datetime, mapped_column(server_default=sa.func.now(), onupdate=sa.func.now())]
Digest = Annotated[str, mapped_column(sa.String(64))]


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[type, Any]] = {
        datetime: sa.DateTime(timezone=True),
        Decimal: sa.Numeric(28, 8),
    }
    id: Mapped[int] = mapped_column(primary_key=True)
