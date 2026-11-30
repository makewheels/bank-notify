"""状态存 Tablestore：水位一行 + 已处理 UID 各一行（表 TTL 自动过期）。

为什么不放本地文件：这台机器会换、容器会重建，进度应该跟数据待在一起。
本地文件只留一份**离线缓存**，Tablestore 读不到时才用，且不会覆盖远端。

表结构（表名默认 bank_state，主键 key 为 STRING）：
    key="cursor"         → last_uid(INTEGER) / updated_at(STRING)
    key="sent#<uid>"     → summary(STRING) / at(STRING)      （TTL 过期自动清理）
"""

from __future__ import annotations

import logging
import os
from datetime import datetime

log = logging.getLogger(__name__)

PK_NAME = "key"          # 主键列名
CURSOR_VALUE = "cursor"  # 主键值：水位行
_client = None


def table_name() -> str:
    return os.getenv("BANK_NOTIFY_STATE_TABLE", "bank_state")


def enabled() -> bool:
    """没配 Tablestore 就退回本地文件，不影响发卡片。"""
    return bool(os.getenv("TABLESTORE_ENDPOINT") and os.getenv("ALIYUN_AK_ID") and os.getenv("ALIYUN_AK_SECRET"))


def _client_obj():
    global _client
    if _client is None:
        from tablestore import OTSClient

        _client = OTSClient(
            os.environ["TABLESTORE_ENDPOINT"],
            os.environ["ALIYUN_AK_ID"],
            os.environ["ALIYUN_AK_SECRET"],
            os.getenv("TABLESTORE_INSTANCE", "parcel-tracker"),
        )
    return _client


def _rows_of(res) -> list:
    """get_row 的返回值按 SDK 版本有两种形态：
    1) 对象带 .rows（批量读）
    2) 元组 (consumed, Row|None, next_token)——单行读，行在第二项
    """
    rows = getattr(res, "rows", None)
    if rows is not None:
        return list(rows)
    if isinstance(res, tuple):
        for item in res:
            if isinstance(item, list):
                return item
        for item in res:
            if hasattr(item, "primary_key"):
                return [item]
    if hasattr(res, "primary_key"):
        return [res]
    return []


def _attrs(row) -> dict:
    """attribute_columns 是 [(name, value[, type]), ...]，长度因 SDK 而异，按位置取前两项。"""
    out = {}
    for col in (row.attribute_columns or []):
        if len(col) >= 2:
            out[col[0]] = col[1]
    return out


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load() -> dict | None:
    """读远端状态；读不到返回 None（由调用方决定退回本地缓存）。"""
    if not enabled():
        return None
    try:
        from tablestore import Row

        res = _client_obj().get_row(table_name(), [(PK_NAME, CURSOR_VALUE)])
        rows = _rows_of(res)
        if not rows:
            return {"last_uid": 0, "sent": {}, "_remote": "empty"}
        attrs = _attrs(rows[0])
        return {
            "last_uid": int(attrs.get("last_uid") or 0),
            "sent": {},  # sent 明细单独按需取，启动不需要
            "_remote": "ok",
        }
    except Exception as exc:  # noqa: BLE001 - 远端不可用不能影响主流程
        log.warning("读 Tablestore 状态失败: %s", exc)
        return None


def save_cursor(uid: int) -> None:
    if not enabled():
        return
    try:
        from tablestore import Row, Condition, RowExistenceExpectation

        _client_obj().put_row(
            table_name(),
            Row([(PK_NAME, CURSOR_VALUE)], [("last_uid", int(uid)), ("updated_at", _now())]),
            Condition(RowExistenceExpectation.IGNORE),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("写 Tablestore 水位失败: %s", exc)


def mark_sent(uid: str, summary: str) -> None:
    """记一行的“处理结论”，表 TTL 到期自动清掉，不用手工裁剪。"""
    if not enabled():
        return
    try:
        from tablestore import Row, Condition, RowExistenceExpectation

        _client_obj().put_row(
            table_name(),
            Row([(PK_NAME, f"sent#{uid}")], [("summary", summary), ("at", _now())]),
            Condition(RowExistenceExpectation.IGNORE),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("写 Tablestore 已处理标记失败: %s", exc)


def was_sent(uid: str) -> bool:
    """断线重连时服务器可能重发同一个 UID，这里兜一层。"""
    if not enabled():
        return False
    try:
        res = _client_obj().get_row(table_name(), [(PK_NAME, f"sent#{uid}")])
        return bool(_rows_of(res))
    except Exception:  # noqa: BLE001
        return False


def ensure_table(ttl_seconds: int = 90 * 86400) -> str:
    """幂等建表；已经存在就返回提示。"""
    from tablestore import TableMeta, ReservedThroughput, CapacityUnit, TableOptions

    meta = TableMeta(table_name(), [(PK_NAME, "STRING")])
    try:
        _client_obj().create_table(meta, TableOptions(time_to_live=ttl_seconds, max_version=1),
                                   ReservedThroughput(CapacityUnit(0, 0)))
        return "created"
    except Exception as exc:  # noqa: BLE001
        return f"exists/err: {type(exc).__name__}: {exc}"