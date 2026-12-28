import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from time import perf_counter

MIGRATIONS = Path(__file__).resolve().parents[2] / "alembic_or_migrations"


@contextmanager
def connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, autocommit=True)) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA synchronous = NORMAL")
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 5000")
        yield db


@contextmanager
def immediate(db: sqlite3.Connection, *, metrics=None):
    start = perf_counter()
    try:
        db.execute("BEGIN IMMEDIATE")
    finally:
        if metrics is not None:
            metrics["db_wait_ms"] = round((perf_counter() - start) * 1000, 3)
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def migrate(path: Path):
    # autocommit=True 让 executescript 保留显式事务，版本号和 DDL 一起提交。
    with connect(path) as db, immediate(db):
        version = db.execute("PRAGMA user_version").fetchone()[0]
        scripts = sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))
        if not scripts or version > len(scripts):
            raise RuntimeError("数据库版本与迁移目录不匹配")
        for number, script in enumerate(scripts, start=1):
            if int(script.name[:3]) != number:
                raise RuntimeError(f"迁移编号不连续 {script.name}")
            if number > version:
                db.executescript(script.read_text(encoding="utf-8"))
                db.execute(f"PRAGMA user_version = {number}")


@contextmanager
def snapshot_read(db: sqlite3.Connection):
    """多条 SELECT 共享一个 WAL 读快照；嵌套调用沿用外层事务。"""
    if db.in_transaction:
        yield
        return
    db.execute("BEGIN")
    try:
        yield
    finally:
        db.execute("ROLLBACK")
