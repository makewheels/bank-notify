"""推送日志：每次发卡片记一行 JSONL，按天分文件，保留 7 天。

目的：事后能查「这条什么时候到的邮件、什么时候推的、延迟多少、message_id 是多少」。
message_id 很重要——内容发错了只有靠它才能撤回（群消息读不回来）。
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
KEEP_DAYS = int(os.getenv("BANK_NOTIFY_LOG_KEEP_DAYS", "7"))
_NAME = re.compile(r"^pushes-(\d{4}-\d{2}-\d{2})\.jsonl$")


def log_dir() -> Path:
    d = Path(os.getenv("BANK_NOTIFY_LOG_DIR", Path.home() / "Library" / "Logs" / "bank-notify"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _today_file() -> Path:
    return log_dir() / f"pushes-{datetime.now(TZ).strftime('%Y-%m-%d')}.jsonl"


def append(record: dict) -> None:
    record.setdefault("pushed_at", datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"))
    with _today_file().open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def prune(days: int = KEEP_DAYS) -> list[str]:
    """删掉超过保留天数的日志文件，返回删掉的文件名。"""
    cutoff = datetime.now(TZ).date() - timedelta(days=days)
    removed = []
    for f in log_dir().glob("pushes-*.jsonl"):
        m = _NAME.match(f.name)
        if not m:
            continue
        try:
            day = datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            continue
        if day < cutoff:
            try:
                f.unlink()
                removed.append(f.name)
            except OSError:
                pass
    return removed


def latency_seconds(mail_date: str) -> float | None:
    """邮件 Date 头 → 与现在的时差（秒）。解析失败返回 None。"""
    from email.utils import parsedate_to_datetime

    try:
        dt = parsedate_to_datetime(mail_date)
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ)
        return round(time.time() - dt.timestamp(), 1)
    except (TypeError, ValueError):
        return None