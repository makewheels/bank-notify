"""发飞书卡片：优先自建应用 Open API，退路是群机器人 webhook。"""

from __future__ import annotations

import json
import os
import time
import urllib.request

BASE = "https://open.feishu.cn"
_token_cache: dict[str, tuple[str, float]] = {}


def _post(url: str, payload: dict, token: str = "") -> dict:
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, json.dumps(payload).encode(), headers)
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - 固定 https 域名
        return json.loads(resp.read())


def tenant_token(app_id: str, app_secret: str) -> str:
    key = app_id
    cached = _token_cache.get(key)
    if cached and cached[1] > time.time() + 120:
        return cached[0]
    data = _post(f"{BASE}/open-apis/auth/v3/tenant_access_token/internal",
                 {"app_id": app_id, "app_secret": app_secret})
    token = data.get("tenant_access_token", "")
    if not token:
        raise RuntimeError(f"取 tenant_access_token 失败: {data}")
    _token_cache[key] = (token, time.time() + int(data.get("expire", 7200)))
    return token


def send_card(card: dict) -> dict:
    """发到 FEISHU_CHAT_ID。应用凭据缺失时退回 FEISHU_WEBHOOK。"""
    content = json.dumps(card, ensure_ascii=False)

    chat_id = os.getenv("FEISHU_CHAT_ID", "").strip()
    app_id = os.getenv("FEISHU_APP_ID", "").strip()
    app_secret = os.getenv("FEISHU_APP_SECRET", "").strip()
    if chat_id and app_id and app_secret:
        token = tenant_token(app_id, app_secret)
        res = _post(f"{BASE}/open-apis/im/v1/messages?receive_id_type=chat_id",
                    {"receive_id": chat_id, "msg_type": "interactive", "content": content}, token)
        if res.get("code") != 0:
            raise RuntimeError(f"飞书返回错误: {res}")
        return res

    webhook = os.getenv("FEISHU_WEBHOOK", "").strip()
    if webhook:
        res = _post(webhook, {"msg_type": "interactive", "card": card})
        if res.get("code") not in (0, None) or res.get("StatusCode") not in (0, None):
            raise RuntimeError(f"webhook 返回错误: {res}")
        return res

    raise RuntimeError("没有飞书凭据：需要 FEISHU_APP_ID/FEISHU_APP_SECRET/FEISHU_CHAT_ID 或 FEISHU_WEBHOOK")