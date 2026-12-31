from collections.abc import Iterator

from sqlalchemy.orm import Session

from alphamind.config import engine


def database() -> Iterator[Session]:
    with Session(engine()) as session, session.begin():
        yield session
