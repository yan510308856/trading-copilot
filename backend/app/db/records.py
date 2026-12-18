import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from uuid import uuid4


def utc(value=None):
    if value is None:
        value = datetime.now(UTC)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        raise ValueError("时间必须包含时区")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def uid(prefix):
    return f"{prefix}_{utc()}_{uuid4().hex}"


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(dump(value).encode()).hexdigest()


def rows(db, sql, params=()):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    return [dict(row) for row in cursor.execute(sql, params)]


def one(db, sql, params=()):
    result = rows(db, sql, params)
    if not result:
        raise LookupError("记录不存在")
    return result[0]


def insert(db, table, data):
    # 只接收模块内构造的表名与列名，所有值通过参数绑定。
    columns = ", ".join(data)
    marks = ", ".join("?" for _ in data)
    db.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(data.values()))
