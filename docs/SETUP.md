# 部署说明书

从零把这个服务跑起来需要三样东西：**一个能收信的邮箱**、**一个飞书自建应用 + 一个群**、
**一台常驻的机器**（Mac 或 Linux 服务器）。

下面按顺序走，每一步都给了验证方法。文档里不写任何真实值，`<尖括号>` 都是要你自己填的。

---

## 0. 你需要准备的值

| 值 | 从哪来 | 例子（假） |
|---|---|---|
| `BANK_NOTIFY_IMAP_HOST` | 邮箱服务商的帮助页，搜「IMAP 服务器地址」 | `imap.example.com` |
| `BANK_NOTIFY_IMAP_PORT` | 同上，通常 `993`（SSL） | `993` |
| `BANK_NOTIFY_IMAP_USER` | 你的完整邮箱地址 | `someone@example.com` |
| `BANK_NOTIFY_IMAP_PASSWORD` | 邮箱设置里生成的**授权码**，不是登录密码 | `abcd efgh ijkl mnop` |
| `BANK_NOTIFY_SENDER` | 银行通知邮件的发件人地址 | `notice@bank.example` |
| `FEISHU_APP_ID` | 飞书开放平台 → 应用详情 | `cli_xxxxxxxxxxxxxxxx` |
| `FEISHU_APP_SECRET` | 同上 → 凭证与基础信息 | `xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx` |
| `FEISHU_CHAT_ID` | 创建群接口的返回值，或群设置里查 | `oc_xxxxxxxxxxxxxxxxxxxxxxxx` |

---

## 1. 邮箱侧：拿到 IMAP 授权码

1. 登录网页版邮箱 → 设置 → 账户 / POP3/IMAP/SMTP 服务。
2. **开启 IMAP 服务**（有的服务商默认关闭）。
3. 生成**授权码 / 应用专用密码**（多数服务商叫「授权码」，是一串独立于登录密码的字符）。
4. 记下服务商给的 IMAP 服务器地址和端口（一般是 `993` + SSL）。
5. 验证：

```sh
python3 - <<'PY'
import imaplib, os, getpass
host = input("IMAP 服务器: ").strip()
user = input("账号: ").strip()
pw = getpass.getpass("授权码: ")
M = imaplib.IMAP4_SSL(host, 993)
M.login(user, pw)
caps = [c.decode() if isinstance(c, bytes) else c for c in M.capabilities]
print("登录成功；IDLE 支持:", "IDLE" in caps)
M.logout()
PY
```

`IDLE 支持: True` 才能走推送模式；为 `False` 就只能用 `poll` 定时轮询。

---

## 2. 飞书侧：应用 + 群 + chat_id

### 2.1 建自建应用

1. 打开 <https://open.feishu.cn/app> → 「创建企业自建应用」。
2. 在「凭证与基础信息」里拿到 **App ID / App Secret**。
3. 「权限管理」里至少开通：
   - `im:message`（发消息）
   - `im:message:send_as_bot`（以机器人身份发）
   - 如果要程序建群：`im:chat`（建群、改群名/头像）
4. 「版本管理与发布」→ 创建版本 → 申请发布（企业管理员审批通过后生效）。

> 权限没生效时接口会返回 `99991672 Access denied ... required scopes`，按提示补齐再发版。

### 2.2 建群并把它拉进来

两种方式，任选：

**A. 用接口建（推荐，能直接拿到 chat_id）**

```sh
APP_ID=<你的 app id>
APP_SECRET=<你的 app secret>
TOKEN=$(curl -s -X POST https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal \
  -H 'Content-Type: application/json' \
  -d "{\"app_id\":\"$APP_ID\",\"app_secret\":\"$APP_SECRET\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["tenant_access_token"])')

curl -s -X POST https://open.feishu.cn/open-apis/im/v1/chats \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"账户变动通知","chat_mode":"group","chat_type":"private",
       "user_id_list":["<你的 open_id>"]}'
```

返回里的 `data.chat_id` 就是 `FEISHU_CHAT_ID`。
（`open_id` 怎么拿：应用收到你发的消息时，事件里的 `sender.sender_id.open_id`。）

**B. 手动建群**

在飞书里建群 → 群设置 → 添加机器人 → 选你的应用 → 群设置页可以复制 `chat_id`。

### 2.3 验证能发卡片

```sh
cd /path/to/bank-notify
FEISHU_APP_ID=$APP_ID FEISHU_APP_SECRET=$APP_SECRET FEISHU_CHAT_ID=<chat_id> \
  PYTHONPATH=src python3 -m bank_notify.cli test-card
```

群里出现一张 `¥0.00` 的假卡片就说明飞书侧通了。

---

## 3. macOS：用 Infisical + 钥匙串 + launchd

### 3.0 或者用 Docker（推荐，最省事）

镜像里只有代码和 Python 标准库，**不含任何账号/密钥**，全靠环境变量注入：

```sh
docker run -d --name bank-notify --restart unless-stopped \
  -e BANK_NOTIFY_IMAP_HOST=<imap 服务器> \
  -e BANK_NOTIFY_IMAP_USER=<账号> \
  -e BANK_NOTIFY_IMAP_PASSWORD=<授权码> \
  -e BANK_NOTIFY_SENDER=<发件人> \
  -e FEISHU_APP_ID=<app id> \
  -e FEISHU_APP_SECRET=<app secret> \
  -e FEISHU_CHAT_ID=<群 id> \
  -v bank-notify-state:/data \
  <registry>/<namespace>/bank-notify:latest
```

状态文件在容器内 `/data/state.json`，**必须挂卷**，否则重建容器会忘记推到哪一封、可能重发。
compose 用法见仓库根目录 `docker-compose.yml`。

镜像地址由你自己的 registry 决定，形如 `<registry>/<namespace>/bank-notify:latest`（linux/amd64 + arm64 双架构）。
由 `.github/workflows/docker.yml` 在 GitHub Actions 里构建，本机不需要装 Docker。
推送目标：GHCR（`ghcr.io/<owner>/bank-notify`）与 ACR（`<namespace>/bank-notify`）双推，
配好仓库 secrets `ACR_REGISTRY` / `ACR_NAMESPACE` / `ACR_USERNAME` / `ACR_PASSWORD` 即启用 ACR 那一路。

私有仓库拉取前需要先登录：

```sh
echo "<密码>" | docker login --username <用户名> --password-stdin <registry>
docker pull <registry>/<namespace>/bank-notify:latest
```

### 3.1 存密钥

`bin/run` 用 `infisical run` 注入环境变量（也可以换成任何 env 注入方式，比如 direnv、systemd EnvironmentFile）：

```sh
infisical secrets set BANK_NOTIFY_IMAP_HOST=<...> --projectId <项目 id> --env dev --path /bank-notify
infisical secrets set BANK_NOTIFY_IMAP_USER=<...> --projectId <...> --env dev --path /bank-notify
infisical secrets set BANK_NOTIFY_SENDER=<...>     --projectId <...> --env dev --path /bank-notify
infisical secrets set FEISHU_APP_ID=<...>         --projectId <...> --env dev --path /bank-notify
infisical secrets set FEISHU_APP_SECRET=<...>     --projectId <...> --env dev --path /bank-notify
infisical secrets set FEISHU_CHAT_ID=<...>        --projectId <...> --env dev --path /bank-notify
```

> 如果路径不存在，先 `infisical secrets folders create --path / --name bank-notify --projectId <...> --env dev`。

邮箱授权码建议单独放 macOS 钥匙串，不落任何文件：

```sh
security add-generic-password -s bank-notify-imap -a "$USER" -w
```

`BANK_NOTIFY_KEYCHAIN_SERVICE` 填 `bank-notify-imap`（不填也是这个默认值）。

### 3.2 装常驻服务

```sh
cp deploy/fit.a4.bank-notify.plist ~/Library/LaunchAgents/
# 改里面的路径（如果不是 /Users/<你>/workspace/tools/bank-notify）
launchctl load ~/Library/LaunchAgents/fit.a4.bank-notify.plist
launchctl list | grep bank-notify
tail -f ~/Library/Logs/bank-notify/out.log
```

看到「开始监听 …（IDLE）」就是跑起来了。

---

## 4. Ubuntu / Debian：systemd

```sh
sudo mkdir -p /opt/bank-notify && sudo chown $USER /opt/bank-notify
git clone <repo> /opt/bank-notify

sudo tee /etc/bank-notify.env >/dev/null <<'EOF'
BANK_NOTIFY_IMAP_HOST=<imap 服务器>
BANK_NOTIFY_IMAP_PORT=993
BANK_NOTIFY_IMAP_USER=<账号>
BANK_NOTIFY_IMAP_PASSWORD=<授权码>
BANK_NOTIFY_SENDER=<发件人>
FEISHU_APP_ID=<app id>
FEISHU_APP_SECRET=<app secret>
FEISHU_CHAT_ID=<群 id>
EOF
sudo chmod 600 /etc/bank-notify.env

sudo cp /opt/bank-notify/deploy/bank-notify.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now bank-notify
journalctl -u bank-notify -f
```

状态文件默认在 `~/.local/state/bank-notify/state.json`（遵循 `XDG_STATE_HOME`），可用 `BANK_NOTIFY_STATE` 指定。
Python 只要 ≥ 3.11，无需 `pip install`。

---

## 5. 参数逐个说明

| 变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `BANK_NOTIFY_IMAP_HOST` | ✅ | — | IMAP 服务器；缺了启动即报错 |
| `BANK_NOTIFY_IMAP_PORT` | | `993` | SSL 端口 |
| `BANK_NOTIFY_IMAP_USER` | ✅ | — | 完整邮箱地址 |
| `BANK_NOTIFY_IMAP_PASSWORD` | ✅* | — | 授权码；macOS 可省，改读钥匙串 |
| `BANK_NOTIFY_KEYCHAIN_SERVICE` | | `bank-notify-imap` | 钥匙串条目名 |
| `BANK_NOTIFY_SENDER` | ✅ | — | 只处理这个发件人的邮件 |
| `BANK_NOTIFY_SUBJECT_KEYWORD` | | `账户变动` | 主题关键词，不匹配的邮件直接跳过 |
| `BANK_NOTIFY_CARD_FOOTER` | | `账户变动通知` | 卡片底部小字 |
| `BANK_NOTIFY_STATE` | | 平台默认 | 状态文件路径（`last_uid` + 已发 UID） |
| `FEISHU_APP_ID` | ✅ | — | 自建应用 |
| `FEISHU_APP_SECRET` | ✅ | — | 应用密钥 |
| `FEISHU_CHAT_ID` | ✅ | — | 目标群 |
| `FEISHU_WEBHOOK` | | — | 三条飞书变量缺失时的退路：群机器人 webhook |

\* macOS 上可用钥匙串替代；Linux 必须提供环境变量。

---

## 6. 自检与排障

```sh
bin/run test-card              # 卡片能不能发出去（不碰邮箱）
bin/run poll                   # 邮箱能不能连上、有没有新邮件
bin/run replay <uid> --dry-run # 看某封邮件解析出来的 JSON，不发
```

| 现象 | 排查 |
|---|---|
| 启动就报「缺 BANK_NOTIFY_xxx」 | 环境变量没注入，检查 Infisical 路径或 `EnvironmentFile` |
| 「取不到 IMAP 密码」 | 钥匙串条目名不对，或 Linux 上没设 `BANK_NOTIFY_IMAP_PASSWORD` |
| 登录失败 | 用的是登录密码而不是授权码；或服务商没开 IMAP |
| 群里没卡片 | `poll` 先手动跑一次；确认发件人地址、主题关键词、`last_uid` 水位线 |
| 卡片内容是「未识别格式」 | 邮件正文格式变了，改 `parser.py` 正则，先 `replay --dry-run` 验证 |
| 重复推送 | 删掉 `state.json` 里的对应 UID 记录会导致重发；正常情况只发一次 |
| 长时间没反应 | Mac 睡眠会断连，醒来自动重连并补发；服务器看 `journalctl -u bank-notify` |
| `99991672 Access denied` | 飞书应用缺权限，按提示补 scope 后**重新发版** |

---

## 7. 安全约定

- 任何真实值都不进仓库：代码里只有变量名和占位示例。
- 服务器上 `chmod 600 /etc/bank-notify.env`，只有服务账号能读。
- 授权码可以随时在邮箱设置里吊销重发；泄露了就重发一个，改环境变量重启即可。
- 应用密钥泄露同样去开放平台重置，`FEISHU_APP_SECRET` 换掉重启。
- 邮箱只读：服务不会标已读、不会删除、不会移动邮件。