# AGENTS.md — bank-notify

## 这是什么

把银行「账户变动通知」邮件转发成飞书卡片的服务。用户要的是**通知（notification）**，
不是告警（alert）：收到就发，不设阈值、不做抑制、不静默。

## 硬约束

1. **仓库里不许出现具体信息**：账号、邮箱、发件人地址、卡号、金额、群 ID、银行名一律不写进代码和文档，
   全部走环境变量（本机由 Infisical 注入，服务器由 `EnvironmentFile` 注入）。示例数据只用 `0000`、`¥0.00`、`某某商户`。
2. **实时性靠 IMAP IDLE 长连接**，不要改成定时轮询当主路径。服务端 capabilities 里要有 `IDLE`。
3. **不能漏发**：断线、休眠后按 UID 补齐；状态文件里 `last_uid` 是唯一水位线。
4. **不能重发**：`state.json` 的 `sent` 记录已发 UID，重复触发要跳过。
5. **解析失败不许静默丢**：推灰卡片并标「未识别格式」，让用户能看见。
6. **只转发变动通知**：主题不含关键词（默认「账户变动」）的一律跳过，流水/营销邮件没有转发价值。
7. **凭据只在 Infisical**：项目 `tools`、路径 `/bank-notify`、环境 `dev`。代码里不写 key。
8. **不要动用户邮箱里的邮件**：只读（readonly SELECT），不标已读、不删除、不移动。

## 结构

```
bin/run                      infisical 注入 + 启动 CLI
src/bank_notify/parser.py    纯文本正则解析 → Txn（无网络，可单测）
src/bank_notify/card.py      飞书 interactive 卡片
src/bank_notify/feishu.py    tenant_access_token + im/v1/messages，退路 webhook
src/bank_notify/source.py    IMAP：UID 增量、IDLE 等待、自动重连
src/bank_notify/store.py     本地状态（macOS: Application Support；Linux: XDG）
src/bank_notify/cli.py       poll / listen / replay / test-card
deploy/                      launchd plist、systemd unit
```

## 改解析规则时

先 `bin/run replay <uid> --dry-run` 看卡片 JSON，确认字段对了再真发。
不同发件人/模板另起一套配置，不要在同一正则里堆 if。

## 排障

- 群没收到：`launchctl list | grep bank-notify` 看进程；`tail -30 ~/Library/Logs/bank-notify/out.log`。
- 进程活但不推送：`bin/run poll` 手动跑一次，看是否「没有新邮件」——可能是 UID 水位线超前。
- 断连：err.log 里会有「连接异常」，服务自己按 5s→300s 退避重连。
- Linux 上：`journalctl -u bank-notify -f`。