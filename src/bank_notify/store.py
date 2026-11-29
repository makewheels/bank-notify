"""本地状态：已处理到哪个 UID、哪些 UID 已经发过卡片。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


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


def load() -> dict:
    p = state_path()
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"last_uid": 0, "sent": {}}


def save(state: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def mark_sent(state: dict, uid: str, summary: str) -> None:
    state.setdefault("sent", {})[str(uid)] = summary
    # 只留最近 500 条，避免状态文件无限长大
    sent = state["sent"]
    if len(sent) > 500:
        for key in list(sent)[:-500]:
            sent.pop(key, None)
    state["last_uid"] = max(int(state.get("last_uid") or 0), int(uid))
    save(state)