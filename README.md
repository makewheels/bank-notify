# 银行账户变动 → 飞书通知

银行在账户有收支时会发一封「账户变动通知」邮件。这个服务挂着 IMAP 长连接（IDLE），
邮件一到就解析并推一张飞书卡片到专用群，不用定时轮询、也不用开邮箱看。

> 仓库里不含账号、邮箱、发件人、卡号、金额等任何具体信息，全部通过环境变量注入；
> 本机从 Infisical 取，服务器从 `EnvironmentFile` 取。

## 卡片长什么样

```
💸 支出 -¥0.00
变动金额  -¥0.00
剩余余额  ¥0.00
────────────────────────────
交易方    某某商户
类型      快捷支付
时间      2026-01-02 17:27
卡号      •••• 0000
────────────────────────────
推送时间 2026-01-02 17:27:05　·　账户变动通知
```

金额和余额打头，其余字段一行一条。收入是绿色 `💰 收入 +¥…`，支出红色 `💸`。

## 怎么跑

```sh
bin/run test-card          # 发一张假数据卡片，检查群和样式
bin/run poll               # 立刻检查一次新邮件（幂等，发过的不会重发）
bin/run replay 12345       # 按 UID 回放某封历史邮件（排查解析问题用）
bin/run listen             # IDLE 长连接常驻（launchd 已在跑这个）
bin/run logs --days 3      # 看最近几天每条推送的延迟与 message_id
```

从零部署（拿授权码、建飞书应用和群、macOS / Ubuntu 两种装法、逐参数说明、排障表）
见 **[docs/SETUP.md](docs/SETUP.md)**。

## 配置

全部走环境变量，仓库里没有密钥。本机实际值放 Infisical，`bin/run` 自动注入。

| 变量 | 必填 | 说明 |
|---|---|---|
| `BANK_NOTIFY_IMAP_USER` | ✅ | IMAP 账号 |
| `BANK_NOTIFY_IMAP_PASSWORD` | ✅* | 邮箱授权码；不填则从 macOS 钥匙串读 |
| `BANK_NOTIFY_SENDER` | ✅ | 要监听的发件人地址 |
| `BANK_NOTIFY_SUBJECT_KEYWORD` | | 主题关键词，默认「账户变动」 |
| `BANK_NOTIFY_IMAP_HOST` | ✅ | IMAP 服务器地址 |
| `BANK_NOTIFY_IMAP_PORT` | | 默认 `993` |
| `BANK_NOTIFY_KEYCHAIN_SERVICE` | | 钥匙串条目名（macOS） |
| `BANK_NOTIFY_STATE` | | 状态文件路径 |
| `BANK_NOTIFY_CARD_FOOTER` | | 卡片页脚文案，默认「账户变动通知」 |
| `FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `FEISHU_CHAT_ID` | ✅ | 飞书自建应用 + 目标群 |
| `FEISHU_WEBHOOK` | | 应用凭据缺失时的退路：群机器人 webhook |

\* macOS 可用钥匙串；Linux 必须走环境变量。

## 常驻方式

### macOS（launchd）

`deploy/fit.a4.bank-notify.plist` 拷到 `~/Library/LaunchAgents/`，`KeepAlive` 常开。

```sh
launchctl list | grep bank-notify             # 看有没有在跑
tail -f ~/Library/Logs/bank-notify/out.log    # 看推送记录
```

睡眠会断连，醒来自动重连，并按 UID 补发期间漏掉的变动。

### Linux（systemd）

只用标准库（`imaplib` / `email` / `ssl` / `urllib`），Python ≥ 3.11，无需安装依赖：

```sh
sudo mkdir -p /opt/bank-notify && sudo chown $USER /opt/bank-notify
git clone <repo> /opt/bank-notify

sudo tee /etc/bank-notify.env >/dev/null <<'EOF'
BANK_NOTIFY_IMAP_HOST=<imap 服务器>
BANK_NOTIFY_IMAP_USER=<账号>
BANK_NOTIFY_IMAP_PASSWORD=<授权码>
BANK_NOTIFY_SENDER=<发件人>
FEISHU_APP_ID=<app id>
FEISHU_APP_SECRET=<app secret>
FEISHU_CHAT_ID=<群 id>
EOF
sudo chmod 600 /etc/bank-notify.env

sudo cp /opt/bank-notify/deploy/bank-notify.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now bank-notify
journalctl -u bank-notify -f
```

状态文件在 Linux 上落到 `~/.local/state/bank-notify/state.json`（遵循 `XDG_STATE_HOME`），
可用 `BANK_NOTIFY_STATE` 覆盖。

⚠️ 云函数（SCF / FC）跑不了 `listen`：IDLE 需要一条常驻 TCP 连接，函数是按请求起停的。
云函数只适合跑 `poll`（定时触发，延迟 = 触发间隔）。

## 行为约定

- 只转发主题含关键词的邮件；流水、营销邮件一律跳过（状态里记 `非变动通知`）。
- 正文格式认不出来时，原样推一张灰卡片并标「未识别格式」，不静默丢。
- 状态文件记录 `last_uid` 和最近 500 条已发送 UID，重启不重发。
- 金额按「元」记两位小数，余额取邮件原文数字。
- 邮箱只读：`SELECT ... readonly`，不标已读、不删除、不移动。

## 已知边界

- 一种发件人、一套正文格式。换银行或换模板要改 `parser.py` 的正则，并设置对应的 `BANK_NOTIFY_SENDER`。
- 邮件正文里通常没有商户细分，只有「渠道 + 对手方」串。
- 解析靠正则，正文文案一变就要跟着改；改完先 `replay --dry-run` 看 JSON 再真发。