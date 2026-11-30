"""把每笔变动抄一份到 Tablestore，给 lifeboard 之类的外部只读消费。

设计原则：这里只写，不读；写失败不能影响发卡片。
"""

from __future__ import annotations

import logging
import os
from datetime import datetime

log = logging.getLogger(__name__)

_client = None


def _table():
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


def put(txn, uid: str, pushed_at: str) -> None:
    """txn: parser.Txn；写一行 bank_tx，主键 tx_id = 日期#uid。"""
    if not os.getenv("TABLESTORE_ENDPOINT") or not os.getenv("ALIYUN_AK_ID"):
        return
    try:
        from tablestore import Row, Condition, RowExistenceExpectation

        parts = txn.when.split() if txn.when else []
        day = parts[0] if parts else datetime.now().strftime("%Y-%m-%d")
        tx_id = f"{day}#{uid}"
        row = Row(
            [("tx_id", tx_id)],
            [
                ("date", day),
                ("time", txn.when),
                ("direction", txn.direction),
                ("kind", txn.kind),
                ("amount", float(txn.amount)),
                ("balance", float(txn.balance)),
                ("counterparty", txn.counterparty or ""),
                ("card_tail", getattr(txn, "card_tail", "") or ""),
                ("pushed_at", pushed_at),
            ],
        )
        _table().put_row("bank_tx", row, Condition(RowExistenceExpectation.IGNORE))
    except Exception as exc:  # 抄送失败不影响主流程
        log.warning("mirror to tablestore failed: %s", exc)
