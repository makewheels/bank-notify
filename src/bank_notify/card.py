"""把解析出来的交易渲染成飞书卡片（interactive）。"""

from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

from .parser import Txn

TZ = "Asia/Shanghai"


def _money(value: float) -> str:
    return f"¥{value:,.2f}"


def _footer() -> str:
    return os.getenv("BANK_NOTIFY_CARD_FOOTER", "账户变动通知")


def _sent_at() -> str:
    """推送时间：年月日 时分秒（东八区）。"""
    return datetime.now(ZoneInfo(TZ)).strftime("%Y-%m-%d %H:%M:%S")


def _line(label: str, value: str) -> dict:
    """一行一个字段：标签加粗，值跟在后面。"""
    return {"tag": "div", "text": {"tag": "lark_md", "content": f"**{label}**　{value}"}}


def build_card(txn: Txn) -> dict:
    spend = txn.direction == "支出"
    sign = "-" if spend else "+"
    color = "red" if spend else "green"
    emoji = "💸" if spend else "💰"
    title = f"{emoji} {txn.direction} {sign}{_money(txn.amount)[1:]}"

    return {
        "config": {"wide_screen_mode": True, "enable_forward": True},
        "header": {"template": color, "title": {"tag": "plain_text", "content": title}},
        "elements": [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        f"**变动金额**\n"
                        f"<font size='30' color='{'red' if spend else 'green'}'>{sign}{_money(txn.amount)}</font>"
                    ),
                },
            },
            _line("剩余余额", f"**{_money(txn.balance)}**"),
            {"tag": "hr"},
            _line("交易方", txn.counterparty),
            _line("类型", txn.kind),
            _line("时间", txn.when),
            _line("卡号", f"•••• {txn.card_tail}"),
            {"tag": "hr"},
            {"tag": "note", "elements": [{"tag": "plain_text", "content": f"推送时间 {_sent_at()}　·　{_footer()}"}]},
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