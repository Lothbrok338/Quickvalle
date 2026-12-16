from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings

_args = {}
if settings.database_url.startswith("sqlite"):
    _args = {"check_same_thread": False}
    import os
    os.makedirs("data", exist_ok=True)

engine = create_engine(settings.database_url, connect_args=_args, pool_pre_ping=True, future=True)

if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _fk(conn, _):  # pragma: no cover
        conn.execute("PRAGMA foreign_keys=ON")

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
