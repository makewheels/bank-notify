"""腾讯云 SCF 入口：定时触发跑一次 poll（不用 IDLE 长连接）。"""

from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "src"))

os.environ.setdefault("BANK_NOTIFY_STATE", "/tmp/state.json")
os.environ.setdefault("BANK_NOTIFY_LOG_DIR", "/tmp/logs")

from bank_notify.cli import main  # noqa: E402


def main_handler(event, context):  # noqa: ARG001
    code = main(["poll"])
    return {"ok": code == 0, "exit_code": code}


if __name__ == "__main__":
    print(main_handler({}, None))
