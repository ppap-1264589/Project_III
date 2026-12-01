import logging
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, sessionmaker

logger = logging.getLogger("uvicorn.error")


class Base(DeclarativeBase):
    pass


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_URL = f"sqlite:///{(DATA_DIR / 'timetable.db').as_posix()}"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _configure_sqlite(connection, _record):
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def checkpoint_database(target_engine=engine, mode: str = "TRUNCATE") -> None:
    """Gộp dữ liệu từ file WAL về file .db chính và thu gọn file -wal."""
    if target_engine is None or target_engine.url.database in (None, "", ":memory:"):
        return
    try:
        with target_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql(f"PRAGMA wal_checkpoint({mode})")
    except SQLAlchemyError:
        logger.warning("Không thể checkpoint WAL vào cơ sở dữ liệu SQLite.", exc_info=True)


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@event.listens_for(SessionLocal, "after_commit")
def _checkpoint_after_commit(session) -> None:
    checkpoint_database(session.get_bind())
