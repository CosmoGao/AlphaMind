from alembic import context
from alphamind.config import engine
from alphamind.db.models import Base


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


if context.config.attributes.get("connection") is not None:
    migrate(context.config.attributes["connection"])
else:
    with engine().connect() as conn:
        migrate(conn)
