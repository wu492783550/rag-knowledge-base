from alembic import context

from rag_api.db import get_engine
from rag_api.models import Base


def run():
    with get_engine().connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata,
                          compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


run()
