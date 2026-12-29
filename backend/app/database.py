from collections.abc import Generator
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


_ENGINES: dict[str, Engine] = {}
_SESSIONMAKERS: dict[str, sessionmaker[Session]] = {}


def _ensure_sqlite_parent(database_url: str) -> None:
    if database_url.startswith("sqlite:///"):
        raw_path = database_url.removeprefix("sqlite:///")
        if raw_path and raw_path != ":memory:":
            parent = Path(raw_path).parent
            if str(parent) not in ("", "."):
                parent.mkdir(parents=True, exist_ok=True)


def get_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_settings().database_url
    if url in _ENGINES:
        return _ENGINES[url]

    _ensure_sqlite_parent(url)
    is_sqlite = url.startswith("sqlite")
    connect_args = {"check_same_thread": False} if is_sqlite else {}
    engine = create_engine(url, connect_args=connect_args, future=True)

    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _connection_record) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    _ENGINES[url] = engine
    _SESSIONMAKERS[url] = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    return engine


def _ensure_v2_columns(engine: Engine) -> None:
    """Idempotently add new nullable columns to existing SQLite databases."""
    if not str(engine.url).startswith("sqlite"):
        return
    with engine.begin() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(summary_versions)").fetchall()
        existing_cols = {row[1] for row in rows}
        if rows and "intelligence_json" not in existing_cols:
            conn.exec_driver_sql(
                "ALTER TABLE summary_versions ADD COLUMN intelligence_json TEXT"
            )


def run_alembic_migrations(database_url: str | None = None) -> bool:
    """Run Alembic migrations against a file-backed database if alembic assets exist."""
    url = database_url or get_settings().database_url
    if not url or url.endswith(":memory:"):
        return False
    backend_dir = Path(__file__).resolve().parents[1]
    ini_candidates = [backend_dir / "alembic.ini"]
    import sys

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        ini_candidates.insert(0, Path(meipass) / "alembic.ini")
    ini_path = next((p for p in ini_candidates if p.is_file()), None)
    if ini_path is None:
        return False
    try:
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(ini_path))
        script_loc = ini_path.parent / "alembic"
        if script_loc.is_dir():
            cfg.set_main_option("script_location", str(script_loc))
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
        command.upgrade(cfg, "head")
        return True
    except Exception:
        return False


def init_db(database_url: str | None = None) -> None:
    # Ensure ORM models are imported before metadata.create_all
    from app import models  # noqa: F401

    engine = get_engine(database_url)
    Base.metadata.create_all(bind=engine)
    _ensure_v2_columns(engine)


def get_db() -> Generator[Session, None, None]:
    url = get_settings().database_url
    if url not in _SESSIONMAKERS:
        init_db(url)
    session_local = _SESSIONMAKERS[url]
    db = session_local()
    try:
        yield db
    finally:
        db.close()


def dispose_engines() -> None:
    for engine in list(_ENGINES.values()):
        engine.dispose()
    _ENGINES.clear()
    _SESSIONMAKERS.clear()
