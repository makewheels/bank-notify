"""把解析出来的交易渲染成飞书卡片（interactive）。"""

from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

from .parser import Txn

TZ = "Asia/Shanghai"


def _money(value: float) -> str:
    return f"{value:,.2f}"


def _footer() -> str:
    return os.getenv("BANK_NOTIFY_CARD_FOOTER", "账户变动通知")


def _sent_at() -> str:
    """推送时间：与交易时间同一种格式（东八区）。"""
    return datetime.now(ZoneInfo(TZ)).strftime("%Y-%m-%d %H:%M:%S")


def _row(label: str, value: str) -> str:
    """一行一个字段：标签加粗 + 全角冒号，值跟在后面。换行由调用方拼接的 \n 负责。"""
    return f"**{label}**：{value}"


def build_card(txn: Txn) -> dict:
    spend = txn.direction == "支出"
    color = "red" if spend else "green"
    emoji = "💸" if spend else "💰"
    # 标题把余额放最前面：手机通知栏一眼就能看到，支出/收入跟在后面
    title = f"{emoji} 余额 {_money(txn.balance)} · {txn.direction} {_money(txn.amount)}"

    return {
        "config": {"wide_screen_mode": True, "enable_forward": True},
        "header": {"template": color, "title": {"tag": "plain_text", "content": title}},
        # 全部字段放进同一个文本块，行间不留元素间距
        "elements": [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": "\n".join(
                        [
                            _row("余额", _money(txn.balance)),
                            _row("交易方", txn.counterparty),
                            _row("类型", txn.kind),
                            _row("交易时间", txn.when),
                        ]
                    ),
                },
            },
            *(
                [{
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": "⚠️ " + "；".join(txn.warnings) + "\n以余额为准，已按余额变化判断收支",
                    },
                }]
                if txn.warnings
                else []
            ),
            {"tag": "hr"},
            {"tag": "note", "elements": [{"tag": "plain_text", "content": f"推送时间 {_sent_at()}"}]},
        ],
    }


def build_raw_card(subject: str, body: str) -> dict:
    """格式没认出来时，原样转发一份。"""
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": "grey", "title": {"tag": "plain_text", "content": "🏦 银行通知（未识别格式）"}},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": f"**{subject}**"}},
            {"tag": "div", "text": {"tag": "plain_text", "content": body[:1500]}},
            {"tag": "hr"},
            {"tag": "note", "elements": [{"tag": "plain_text", "content": f"推送时间 {_sent_at()}　·　解析失败，已原样转发；需要的话告诉我加规则"}]},
        ],
    }