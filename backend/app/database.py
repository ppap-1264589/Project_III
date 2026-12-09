import json
import logging
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, sessionmaker

logger = logging.getLogger("uvicorn.error")


class Base(DeclarativeBase):
    pass


def _serialize_json(value) -> str:
    """Lưu JSON tiếng Việt UTF-8 gọn nhẹ (không khoảng trắng thừa)."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_URL = f"sqlite:///{(DATA_DIR / 'timetable.db').as_posix()}"
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    json_serializer=_serialize_json,
)


@event.listens_for(engine, "connect")
def _configure_sqlite(connection, _record):
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def checkpoint_database(target_engine=engine, mode: str = "TRUNCATE") -> None:
    """Gộp dữ liệu từ file WAL về file .db chính và thu gọn file -wal (dùng khi tắt máy chủ)."""
    if target_engine is None or target_engine.url.database in (None, "", ":memory:"):
        return
    try:
        with target_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql(f"PRAGMA wal_checkpoint({mode})")
    except SQLAlchemyError:
        logger.warning("Không thể checkpoint WAL vào cơ sở dữ liệu SQLite.", exc_info=True)


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
