"""命令行：轮询一次 / 长连接监听 / 回放某封邮件 / 发测试卡片。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime

from . import card, feishu, mirror, parser, pushlog, store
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


WATCH_DIR = os.path.expanduser("~/Library/Logs/bank-notify")


def watch(mail, txn, warnings) -> None:
    """把解析存疑/失败的样本记下来，攒够再迭代规则。"""
    try:
        os.makedirs(WATCH_DIR, exist_ok=True)
        path = os.path.join(WATCH_DIR, f"parse-watch-{time.strftime('%Y-%m')}.jsonl")
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "uid": str(mail.uid),
                "subject": mail.subject,
                "body": (mail.body or "")[:400],
                "warnings": warnings,
                "parsed": None if txn is None else {
                    "direction": txn.direction, "kind": txn.kind,
                    "amount": txn.amount, "balance": txn.balance,
                    "counterparty": txn.counterparty,
                },
            }, ensure_ascii=False) + "\n")
    except Exception as exc:  # 记录失败不能影响推送
        log(f"写 parse-watch 失败: {exc}")


def render(mail, prev_balance: float | None = None) -> dict:
    txn = parser.parse(mail.body, prev_balance=prev_balance)
    if txn is None:
        return card.build_raw_card(mail.subject, mail.body)
    return card.build_card(txn)


def deliver(mail, state: dict, *, dry_run: bool = False) -> str:
    uid = str(mail.uid)
    if uid in (state.get("sent") or {}):
        return "skip"
    # 进程内没记过，问一下 Tablestore：断线重连时服务器可能重发同一封
    if store.seen_before(uid):
        return "skip-remote"
    # 只要主题里带关键词的通知；流水、营销邮件一律不转
    keyword = os.getenv("BANK_NOTIFY_SUBJECT_KEYWORD", "账户变动")
    if keyword not in (mail.subject or ""):
        store.mark_sent(state, uid, "非变动通知")
        return "skip-non-change"
    prev_balance = state.get("last_balance")
    blob = render(mail, prev_balance=prev_balance)
    txn = parser.parse(mail.body, prev_balance=prev_balance)
    summary = (f"{txn.direction} {txn.amount:.2f} → 余额 {txn.balance:.2f}" if txn else "未识别格式")
    if txn is None or txn.warnings:
        watch(mail, txn, [] if txn is None else txn.warnings)
    if dry_run:
        print(json.dumps(blob, ensure_ascii=False, indent=1))
        return "dry"
    res = feishu.send_card(blob)
    message_id = ((res or {}).get("data") or {}).get("message_id", "")
    if txn is not None:
        state["last_balance"] = txn.balance
    store.mark_sent(state, uid, summary)
    pushlog.append(
        {
            "uid": uid,
            "mail_at": mail.received_at,
            "latency_s": pushlog.latency_seconds(mail.received_at),
            "summary": summary,
            "direction": txn.direction if txn else "",
            "amount": txn.amount if txn else None,
            "balance": txn.balance if txn else None,
            "message_id": message_id,
            "kind": txn.kind if txn else "",
            "counterparty": txn.counterparty if txn else "",
            "card_tail": getattr(txn, "card_tail", "") if txn else "",
        }
    )
    if txn is not None:
        mirror.put(txn, uid, time.strftime("%Y-%m-%d %H:%M:%S"))
    return summary


def _drain(src, state: dict) -> int:
    """把水位线之后的新邮件全部处理掉，返回处理条数。"""
    mails = src.new_mails(int(state.get("last_uid") or 0))
    for mail in mails:
        log(f"UID {mail.uid}: {deliver(mail, state)}")
    return len(mails)


def cmd_poll(args) -> int:
    state = store.load()
    src = _source()
    try:
        # 云函数每次调用都是新进程：冷启动先把水位对齐到最新一封，绝不补发历史
        _ensure_cursor(src, state)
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


_pruned_day = None


def _prune_daily() -> None:
    """常驻进程里每天清理一次过期推送日志（只 prune 一次不够，容器可能几个月不重启）。"""
    global _pruned_day
    today = time.strftime("%Y-%m-%d")
    if _pruned_day == today:
        return
    removed = pushlog.prune()
    if removed:
        log(f"清理旧推送日志 {len(removed)} 个：{', '.join(removed)}")
    _pruned_day = today


def _ensure_cursor(src, state: dict) -> None:
    """冷启动（Tablestore 和本地都没有水位）时把水位对准最新一封，绝不补发历史。"""
    if int(state.get("last_uid") or 0) > 0:
        return
    if state.get("_source") not in ("cold",):
        return
    top = src.max_uid()
    if top <= 0:
        log("冷启动：邮箱为空或取不到 UID，水位保持 0")
        return
    state["last_uid"] = top
    store.save(state)
    log(f"冷启动：水位初始化到 UID {top}（不补发历史邮件）")


def cmd_listen(args) -> int:
    state = store.load()
    src = _source()
    _prune_daily()
    log(f"开始监听 {src.user} 的 {src.sender}（IDLE + {args.idle_timeout}s 兜底扫描）"
        f"｜状态源 {state.get('_source')}｜水位 {state.get('last_uid')}")
    backoff = 5
    while True:
        try:
            src.connect()
            backoff = 5
            _ensure_cursor(src, state)
            # 先补发断线期间漏掉的
            _drain(src, state)
            while True:
                _prune_daily()
                # IDLE 有动静会立刻返回；超时也照样扫一遍，保证最坏延迟 = idle_timeout
                woke = src.idle_wait(timeout=args.idle_timeout)
                if woke:
                    _drain(src, state)
                else:
                    n = _drain(src, state)
                    if n == 0:
                        log(f"IDLE {args.idle_timeout}s 无事件，兜底扫描无新邮件")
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


def cmd_logs(args) -> int:
    """打印最近几天的推送记录（排查延迟用）。"""
    files = sorted(pushlog.log_dir().glob("pushes-*.jsonl"))[-args.days:]
    if not files:
        print("还没有推送记录")
        return 0
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            print(f"{r.get('pushed_at')}  uid={r.get('uid')}  "
                  f"延迟={r.get('latency_s')}s  {r.get('summary')}  msg={r.get('message_id','')[:18]}")
    return 0


def cmd_test_card(args) -> int:
    from .parser import Txn

    income = getattr(args, "income", False)
    txn = Txn(
        card_tail="8888",
        when=datetime.now().strftime("%Y-%m-%d %H:%M"),
        amount=12.34,
        balance=5000.10,
        direction="收入" if income else "支出",
        kind="退款" if income else "快捷支付",
        counterparty="某某商贸有限公司",
        raw_middle="测试",
    )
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
    listen.add_argument("--idle-timeout", type=int, default=90)

    replay = sub.add_parser("replay", help="按 UID 回放已有邮件（测试用）")
    replay.add_argument("uid", nargs="+")
    replay.add_argument("--dry-run", action="store_true")

    logs = sub.add_parser("logs", help="看最近的推送记录")
    logs.add_argument("--days", type=int, default=3)

    test = sub.add_parser("test-card", help="发一张假数据卡片")
    test.add_argument("--dry-run", action="store_true")
    test.add_argument("--income", action="store_true", help="发收入样式的卡片")

    args = p.parse_args(argv)
    return {"poll": cmd_poll, "listen": cmd_listen, "replay": cmd_replay,
            "logs": cmd_logs, "test-card": cmd_test_card}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())