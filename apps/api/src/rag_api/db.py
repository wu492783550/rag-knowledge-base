"""Explicit, bounded MySQL unit of work; never performs startup DDL."""
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import URL, create_engine, event
from sqlalchemy.orm import Session

from rag_api.settings import get_settings


@lru_cache
def get_engine():
    config = get_settings().mysql
    engine = create_engine(
        URL.create('mysql+pymysql', username=config.user,
                   password=config.password.get_secret_value(), host=config.host,
                   port=config.port, database=config.database, query={'charset': 'utf8mb4'}),
        isolation_level='READ COMMITTED', pool_pre_ping=True, pool_timeout=10,
        connect_args={'connect_timeout': 5, 'read_timeout': 30, 'write_timeout': 30},
    )

    @event.listens_for(engine, 'connect')
    def set_utc(connection, record):
        with connection.cursor() as cursor:
            cursor.execute("SET time_zone = '+00:00'")

    return engine


@contextmanager
def session_scope():
    with Session(get_engine(), expire_on_commit=False) as session, session.begin():
        yield session
