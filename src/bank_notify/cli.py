"""命令行：轮询一次 / 长连接监听 / 回放某封邮件 / 发测试卡片。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime

from . import card, feishu, parser, store
from .source import DEFAULT_HOST, DEFAULT_SENDER, ImapSource

DEFAULT_USER = ""  # 必填：BANK_NOTIFY_IMAP_USER（存在 Infisical）


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def _source() -> ImapSource:
    user = os.getenv("BANK_NOTIFY_IMAP_USER", DEFAULT_USER).strip()
    if not user:
        raise RuntimeError("缺 BANK_NOTIFY_IMAP_USER（IMAP 账号）")
    sender = os.getenv("BANK_NOTIFY_SENDER", DEFAULT_SENDER).strip()
    if not sender:
        raise RuntimeError("缺 BANK_NOTIFY_SENDER（要监听的发件人）")
    host = os.getenv("BANK_NOTIFY_IMAP_HOST", DEFAULT_HOST).strip()
    if not host:
        raise RuntimeError("缺 BANK_NOTIFY_IMAP_HOST（IMAP 服务器）")
    return ImapSource(
        user=user,
        host=host,
        port=int(os.getenv("BANK_NOTIFY_IMAP_PORT", "993")),
        sender=sender,
    )


def render(mail) -> dict:
    txn = parser.parse(mail.body)
    if txn is None:
        return card.build_raw_card(mail.subject, mail.body)
    return card.build_card(txn)


def deliver(mail, state: dict, *, dry_run: bool = False) -> str:
    uid = str(mail.uid)
    if uid in (state.get("sent") or {}):
        return "skip"
    # 只要主题里带关键词的通知；流水、营销邮件一律不转
    keyword = os.getenv("BANK_NOTIFY_SUBJECT_KEYWORD", "账户变动")
    if keyword not in (mail.subject or ""):
        store.mark_sent(state, uid, "非变动通知")
        return "skip-non-change"
    blob = render(mail)
    txn = parser.parse(mail.body)
    summary = (f"{txn.direction} {txn.amount:.2f} → 余额 {txn.balance:.2f}" if txn else "未识别格式")
    if dry_run:
        print(json.dumps(blob, ensure_ascii=False, indent=1))
        return "dry"
    feishu.send_card(blob)
    store.mark_sent(state, uid, summary)
    return summary


def cmd_poll(args) -> int:
    state = store.load()
    src = _source()
    try:
        mails = src.new_mails(int(state.get("last_uid") or 0))
    finally:
        src.close()
    if not mails:
        log("没有新邮件")
        return 0
    for mail in mails:
        result = deliver(mail, state, dry_run=args.dry_run)
        log(f"UID {mail.uid}: {result}")
    return 0


def cmd_listen(args) -> int:
    state = store.load()
    src = _source()
    log(f"开始监听 {src.user} 的 {src.sender}（IDLE）")
    backoff = 5
    while True:
        try:
            src.connect()
            backoff = 5
            # 先补发断线期间漏掉的
            for mail in src.new_mails(int(state.get("last_uid") or 0)):
                log(f"UID {mail.uid}: {deliver(mail, state)}")
            while True:
                if src.idle_wait(timeout=args.idle_timeout):
                    for mail in src.new_mails(int(state.get("last_uid") or 0)):
                        log(f"UID {mail.uid}: {deliver(mail, state)}")
        except KeyboardInterrupt:
            log("收到中断，退出")
            src.close()
            return 0
        except Exception as exc:  # noqa: BLE001 - 常驻进程要能自己恢复
            log(f"连接异常：{type(exc).__name__}: {exc}，{backoff} 秒后重连")
            src.close()
            time.sleep(backoff)
            backoff = min(backoff * 2, 300)


def cmd_replay(args) -> int:
    state = store.load()
    src = _source()
    try:
        conn = src.connect()
        conn.select("INBOX", readonly=True)
        from .source import fetch_by_uid

        for uid in args.uid:
            mail = fetch_by_uid(conn, str(uid))
            if not mail:
                log(f"UID {uid} 取不到")
                continue
            blob = render(mail)
            if args.dry_run:
                print(json.dumps(blob, ensure_ascii=False, indent=1))
            else:
                feishu.send_card(blob)
                log(f"已发送 UID {uid}")
    finally:
        src.close()
    return 0


def cmd_test_card(args) -> int:
    from .parser import Txn

    txn = Txn(card_tail="8888", when=datetime.now().strftime("%Y-%m-%d %H:%M"), amount=12.34,
              balance=5000.10, direction="支出", kind="快捷支付",
              counterparty="支付宝-某某科技有限公司", raw_middle="测试")
    blob = card.build_card(txn)
    if args.dry_run:
        print(json.dumps(blob, ensure_ascii=False, indent=1))
        return 0
    feishu.send_card(blob)
    log("测试卡片已发送")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="bank-notify", description="银行账户变动通知 → 飞书卡片")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("poll", help="检查一次新邮件并推送").add_argument("--dry-run", action="store_true")

    listen = sub.add_parser("listen", help="IDLE 长连接常驻")
    listen.add_argument("--idle-timeout", type=int, default=600)

    replay = sub.add_parser("replay", help="按 UID 回放已有邮件（测试用）")
    replay.add_argument("uid", nargs="+")
    replay.add_argument("--dry-run", action="store_true")

    test = sub.add_parser("test-card", help="发一张假数据卡片")
    test.add_argument("--dry-run", action="store_true")

    args = p.parse_args(argv)
    return {"poll": cmd_poll, "listen": cmd_listen, "replay": cmd_replay,
            "test-card": cmd_test_card}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())