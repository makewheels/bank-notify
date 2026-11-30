"""状态：已处理到哪个 UID、哪些 UID 已经处理过。

**真源是 Tablestore**（表 bank_state，见 remote_state.py）：换机器、重建容器都不丢。
本地 JSON 只是**离线缓存**——远端读得到就以远端为准，读不到才用本地，且不会反向覆盖远端。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import remote_state


def _default_state() -> Path:
    """macOS 用 Application Support，Linux 用 XDG（~/.local/state）。"""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / "bank-notify" / "state.json"


DEFAULT_STATE = _default_state()


def state_path() -> Path:
    return Path(os.getenv("BANK_NOTIFY_STATE", DEFAULT_STATE))


def _read_local() -> dict | None:
    try:
        d = json.loads(state_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _write_local(state: dict) -> None:
    try:
        p = state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def load() -> dict:
    """返回 {"last_uid": int, "sent": {...}, "_source": remote|cache|cold}。"""
    local = _read_local()
    remote = remote_state.load()

    if remote is None:
        # 远端不可用 → 本地缓存顶上，本次运行仍能正确去重
        if local is not None:
            local["_source"] = "cache"
            return local
        return {"last_uid": 0, "sent": {}, "_source": "cold"}

    if remote.get("_remote") == "empty":
        # 远端空表：本地若已有水位（迁移/建表初期），先搬上去，避免把历史邮件重推一遍
        if local and int(local.get("last_uid") or 0) > 0:
            state = {"last_uid": int(local["last_uid"]), "sent": local.get("sent") or {}}
            remote_state.save_cursor(state["last_uid"])
            _write_local(state)
            state["_source"] = "remote-seeded"
            return state
        return {"last_uid": 0, "sent": {}, "_source": "cold"}

    state = {"last_uid": int(remote.get("last_uid") or 0), "sent": {}, "_source": "remote"}
    _write_local({"last_uid": state["last_uid"], "sent": {}})
    return state


def save(state: dict) -> None:
    """写水位：远端为主，本地缓存跟着写。"""
    uid = int(state.get("last_uid") or 0)
    remote_state.save_cursor(uid)
    _write_local({"last_uid": uid, "sent": state.get("sent") or {}})


def mark_sent(state: dict, uid: str, summary: str) -> None:
    state.setdefault("sent", {})[str(uid)] = summary
    state["last_uid"] = max(int(state.get("last_uid") or 0), int(uid))
    remote_state.mark_sent(str(uid), summary)
    save(state)


def seen_before(uid: str) -> bool:
    """进程内没记录时问一下远端：这个 UID 是否处理过（断线重连防重发）。"""
    return remote_state.was_sent(str(uid))