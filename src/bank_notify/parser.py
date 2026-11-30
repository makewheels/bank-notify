"""解析银行「账户变动通知」类邮件正文。

正文通常是一条纯文本，形如：
    您账户8888于1月2日17:27在支付宝-某某科技有限公司快捷支付12.34元，余额5000.10
    您账户8888于1月2日09:12在某某有限公司工资收入5000.00元，余额10012.44
    您账户8888于1月2日10:00向李四转账100.00元，余额9912.44

这里只做纯函数解析，不碰网络，方便单测。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

# 账户 8888 于 1月2日17:27 在 支付宝-某某科技有限公司 快捷支付 12.34 元，余额 5000.10
PATTERN = re.compile(
    r"您账户(?P<card>\d{4}).*?"
    r"(?P<month>\d{1,2})月(?P<day>\d{1,2})日(?P<hour>\d{1,2}):(?P<minute>\d{2})"
    r"(?P<middle>.*?)"
    r"(?P<amount>\d+(?:,\d{3})*(?:\.\d{1,2})?)元"
    r"[，,]\s*余额(?P<balance>\d+(?:,\d{3})*(?:\.\d{1,2})?)"
    r"(?:[，,]\s*备注[：:](?P<memo>.+))?",   # 新版文案把对手方放在备注里
    re.S,
)

# 没有时点的新版文案：您账户5778于11月30日他行实时转入人民币1.00，余额13951.48，付方乔彬
PATTERN_SHORT = re.compile(
    r"您账户(?P<card>\d{4})于?"
    r"(?P<month>\d{1,2})月(?P<day>\d{1,2})日"
    r"(?P<middle>.*?)"
    r"(?:人民币|￥|¥)\s*(?P<amount>\d+(?:,\d{3})*(?:\.\d{1,2})?)"
    r"[，,]\s*余额(?P<balance>\d+(?:,\d{3})*(?:\.\d{1,2})?)",
    re.S,
)

# 先判收入，再判支出。注意「支付宝 / 微信支付 / 云闪付」是渠道名，不能当成支出动词，
# 否则「支付宝-某某店退款」会被误判成支出（真实踩过）。
INCOME_HINTS = ("退款", "收入", "转入", "入账", "工资", "利息", "收益", "返现", "红包", "收款")
EXPENSE_HINTS = ("快捷支付", "消费", "扣款", "取款", "缴费", "还款", "转出", "转账", "支出")


@dataclass
class Txn:
    card_tail: str
    when: str            # 2026-11-29 17:27
    amount: float
    balance: float
    direction: str       # 支出 / 收入
    kind: str            # 快捷支付 / 转账 / 收入 …
    counterparty: str    # 支付宝-北京三快在线科技有限公司 / 张三
    raw_middle: str
    warnings: list[str] = None  # 解析存疑点（余额与金额对不上等），空表示没问题

    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []

    @property
    def signed_amount(self) -> float:
        return -self.amount if self.direction == "支出" else self.amount


def _clean_number(text: str) -> float:
    return float(text.replace(",", ""))


def parse(body: str, *, year: int | None = None, prev_balance: float | None = None) -> Txn | None:
    """解析一封变动通知；格式不认识时返回 None（调用方决定是否转发原文）。"""
    text = re.sub(r"\s+", " ", body or "").strip()
    m = PATTERN.search(text)
    if not m:
        # 「于11月30日他行实时转入人民币1.00」这类没有时点的文案
        m = PATTERN_SHORT.search(text)
    if not m:
        return None

    year = year or datetime.now().year
    month, day = int(m.group("month")), int(m.group("day"))
    # 跨年：12 月的通知在 1 月收到
    if month > datetime.now().month + 1:
        year -= 1
    groups = m.groupdict()
    if groups.get("hour"):
        when = f"{year}-{month:02d}-{day:02d} {int(m.group('hour')):02d}:{m.group('minute')}"
    else:
        when = f"{year}-{month:02d}-{day:02d} 时间未知"

    middle = m.group("middle").strip()
    memo = (m.groupdict().get("memo") or "").strip().rstrip("….")
    amount = _clean_number(m.group("amount"))
    balance = _clean_number(m.group("balance"))

    warnings: list[str] = []

    keyword_dir = ""
    if any(h in middle for h in INCOME_HINTS) or (memo and any(h in memo for h in INCOME_HINTS)):
        keyword_dir = "收入"
    elif any(h in middle for h in EXPENSE_HINTS):
        keyword_dir = "支出"

    if prev_balance is not None:
        delta = round(balance - prev_balance, 2)
        # 余额变化是硬证据：涨了就是收入，跌了就是支出
        if abs(delta - amount) < 0.01:
            direction = "收入"
        elif abs(delta + amount) < 0.01:
            direction = "支出"
        else:
            direction = keyword_dir or "支出"
            warnings.append(f"余额变化 {delta:+.2f} 与金额 {amount:.2f} 对不上")
        if keyword_dir and direction != keyword_dir:
            warnings.append(f"文案像是{keyword_dir}，余额变化显示{direction}")
    else:
        direction = keyword_dir or "支出"

    kind = "交易"
    for hint in ("快捷支付", "退款", "收款", "他行实时转入", "转入", "转出", "转账", "取款", "消费", "缴费", "还款", "工资", "收入"):
        if hint in middle:
            kind = hint
            break

    # 新版文案：对手方在「备注」里（如「财付通-财付通支付科技有限公司-微信营…」）
    if memo:
        counterparty = re.sub(r"\s+", " ", memo).strip()
    else:
        counterparty = middle
        for noise in ("快捷支付", "转账", "收入", "工资", "退款", "收款", "消费", "扣款", "取款", "缴费", "还款", "支出", "他行实时转入", "实时转入", "转入"):
            counterparty = counterparty.replace(noise, "")
        counterparty = counterparty.strip("在向于 ，,.-")
        # 「…，余额13951.48，付方乔彬」——对手方在余额后面
        tail = re.search(r"(?:付方|收方|对方)[：:]?\s*([^，。,]+)", text)
        if tail:
            counterparty = tail.group(1).strip()

    return Txn(
        card_tail=m.group("card"),
        when=when,
        amount=amount,
        balance=balance,
        direction=direction,
        kind=kind,
        counterparty=counterparty or middle[:40],
        raw_middle=middle,
        warnings=warnings,
    )