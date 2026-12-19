from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


# Keepalive args only for Postgres; SQLite does not support them.
KEEPALIVE_CONNECT_ARGS = {}
if get_settings().database_url.startswith("postgresql"):
    KEEPALIVE_CONNECT_ARGS = {
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
        "connect_timeout": 10,
    }

engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,
    pool_recycle=240,
    connect_args=KEEPALIVE_CONNECT_ARGS,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def new_session():
    """Open a session. The one place a session is created.

    Request handlers receive one through ``get_db``, which FastAPI lets a
    deployment substitute; the test suite does exactly that. Work that runs
    outside a request has no dependency to receive, so it calls this instead of
    reaching for ``SessionLocal`` directly.

    Both paths going through here is the point: a substituted session reaches
    every query, not only the routed ones. Calling ``SessionLocal()`` from
    elsewhere silently opts that code out, and the resulting failure surfaces
    inside whatever background task made the call rather than in a response.
    """
    return SessionLocal()


def get_db():
    db = new_session()
    try:
        yield db
    finally:
        db.close()
