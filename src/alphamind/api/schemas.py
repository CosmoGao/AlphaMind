from typing import Annotated

from fastapi import Depends
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from alphamind.db.session import database
from alphamind.domain.synthetic import Market
from alphamind.llm.contracts import Request, Simulation

Database = Annotated[Session, Depends(database, scope="function")]


class FreezeRequest(Request):
    market: Market
    cutoff: AwareDatetime


class InvokeRequest(Simulation):
    snapshot_id: int | None = None
