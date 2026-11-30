"""IMAP 收信：按 UID 增量取新邮件，支持 IDLE 长连接。

IMAP 服务端在 capabilities 里返回 IDLE 时就可以挂着等推送，
不用定时轮询；断线后由 listen() 自动重连，并用 UID 补发漏掉的邮件。
"""

from __future__ import annotations

import email
import imaplib
import os
import select
import quopri
import re
import socket
import ssl
import subprocess
import sys
import time
from dataclasses import dataclass
from email.header import decode_header, make_header
from email.message import Message

DEFAULT_HOST = ""  # 必须由 BANK_NOTIFY_IMAP_HOST 提供
DEFAULT_PORT = 993
DEFAULT_SENDER = ""  # 必须由 BANK_NOTIFY_SENDER 提供


@dataclass
class Mail:
    uid: str
    subject: str
    body: str
    received_at: str
    sender: str


def _password() -> str:
    """密码来源：环境变量 > macOS keychain。Linux 上只认环境变量（Infisical/systemd EnvironmentFile）。"""
    env = os.getenv("BANK_NOTIFY_IMAP_PASSWORD")
    if env:
        return env
    if sys.platform != "darwin":
        raise RuntimeError("非 macOS 环境请用 BANK_NOTIFY_IMAP_PASSWORD 注入 IMAP 密码")
    service = os.getenv("BANK_NOTIFY_KEYCHAIN_SERVICE", "bank-notify-imap")
    out = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                         capture_output=True, text=True, check=False)
    if out.returncode != 0 or not out.stdout.strip():
        raise RuntimeError(f"取不到 IMAP 密码（keychain service={service}）")
    return out.stdout.strip()


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:  # noqa: BLE001 - 编码坏的邮件不该让整条链路中断
        return value


def _text_of(msg: Message) -> str:
    parts: list[str] = []
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, (bytes, bytearray)) or not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            text = payload.decode(charset, "replace")
        except LookupError:
            text = payload.decode("utf-8", "replace")
        if ctype == "text/html":
            text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
            text = re.sub(r"<br\s*/?>|</p>", "\n", text, flags=re.I)
            text = re.sub(r"<[^>]+>", " ", text)
            text = quopri.decodestring(text.encode()).decode("utf-8", "ignore") if "=\n" in text else text
        parts.append(text)
    return "\n".join(p.strip() for p in parts if p.strip())


def fetch_by_uid(conn: imaplib.IMAP4_SSL, uid: str) -> Mail | None:
    typ, data = conn.uid("FETCH", uid, "(RFC822)")
    if typ != "OK" or not data or not isinstance(data[0], tuple):
        return None
    msg = email.message_from_bytes(data[0][1])
    return Mail(
        uid=str(uid),
        subject=_decode(msg.get("Subject")),
        body=_text_of(msg),
        received_at=_decode(msg.get("Date")),
        sender=_decode(msg.get("From")),
    )


def search_since(conn: imaplib.IMAP4_SSL, sender: str, last_uid: int, limit: int = 50) -> list[str]:
    conn.select("INBOX", readonly=True)
    typ, data = conn.uid("SEARCH", None, "FROM", sender)  # type: ignore[arg-type]
    if typ != "OK":
        return []
    uids = [int(u) for u in (data[0].split() or []) if u.isdigit()]
    return [str(u) for u in sorted(u for u in uids if u > last_uid)[:limit]]


class ImapSource:
    def __init__(self, user: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 sender: str = DEFAULT_SENDER):
        self.user = user
        self.host = host
        self.port = port
        self.sender = sender
        self.conn: imaplib.IMAP4_SSL | None = None

    def connect(self) -> imaplib.IMAP4_SSL:
        ctx = ssl.create_default_context()
        conn = imaplib.IMAP4_SSL(self.host, self.port, ssl_context=ctx, timeout=60)
        conn.login(self.user, _password())
        if os.getenv("BANK_NOTIFY_IMAP_ID", "1") == "1":
            try:
                conn._simple_command("ID", '("name" "bank-notify" "version" "1.0")')  # noqa: SLF001
            except Exception:  # noqa: BLE001 - 有的服务端不接受 ID，忽略
                pass
        self.conn = conn
        return conn

    def max_uid(self) -> int:
        """当前邮箱里最大的 UID；冷启动时用它把水位一次性对齐，避免重推历史。"""
        conn = self.conn or self.connect()
        conn.select("INBOX", readonly=True)
        typ, data = conn.uid("SEARCH", None, "ALL")  # type: ignore[arg-type]
        if typ != "OK" or not data or not data[0]:
            return 0
        uids = [int(u) for u in data[0].split() if u.isdigit()]
        return max(uids) if uids else 0

    def close(self) -> None:
        if self.conn:
            try:
                self.conn.logout()
            except Exception:  # noqa: BLE001
                pass
            self.conn = None

    def new_mails(self, last_uid: int) -> list[Mail]:
        conn = self.conn or self.connect()
        mails = []
        for uid in search_since(conn, self.sender, last_uid):
            mail = fetch_by_uid(conn, uid)
            if mail:
                mails.append(mail)
        return mails

    def idle_wait(self, timeout: int = 600) -> bool:
        """挂 IDLE 等新邮件；返回 True 表示有新邮件（或需要重新扫描）。

        用 select 等可读，而不是给 socket 设超时再 readline——后者超时后 socket 处于
        「cannot read from timed out object」状态，后续 send/read 全部报错，实测会卡住整轮循环。
        """
        conn = self.conn or self.connect()
        conn.select("INBOX", readonly=True)
        tag = conn._new_tag().decode()  # noqa: SLF001
        conn.send(tag.encode() + b" IDLE\r\n")
        try:
            while True:
                sock = getattr(conn, "sock", None)
                if sock is None:
                    return True
                ready, _, _ = select.select([sock], [], [], timeout)
                if not ready:
                    return False          # 超时：由外层兜底扫描一遍
                line = conn.readline()
                if not line:
                    return True
                text = line.decode("utf-8", "ignore")
                if "EXISTS" in text or "RECENT" in text:
                    return True
        except (imaplib.IMAP4.abort, OSError, ValueError):
            self.close()
            return True
        finally:
            # 退出 IDLE 必须发 DONE；socket 已经坏了就断开，让外层重连
            try:
                conn.send(b"DONE\r\n")
                conn.readline()
            except Exception:  # noqa: BLE001
                self.close()
            if woke:
                pass