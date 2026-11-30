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

## 解析规则怎么持续迭代

银行会改邮件文案（2026-11 就从「在X快捷支付」改成了「收款X元，备注：Y」）。规则不是一次写完的，按这个闭环走：

1. **样例先入库**：拿到没见过的文案，脱敏后追加到 `tests/fixtures/samples.jsonl`（`body` + `prev` + `expect`）。
2. **再改规则**：`src/bank_notify/parser.py` 里改正则/词表，跑到这条例子里 `warnings == []`。
3. **全量回归**：`PYTHONPATH=src python3 -m unittest discover -s tests -q`，老样本不许退化。
4. **看存疑清单**：`~/Library/Logs/bank-notify/parse-watch-YYYY-MM.jsonl` 攒着所有「解析失败」和「余额与金额对不上」的邮件原文。每周扫一眼，有新格式就回到第 1 步。
5. **余额是硬证据**：有上笔余额时，收支方向按 `余额差` 判定，文案只作参考；两者矛盾会在卡片上标 ⚠️ 并记进 parse-watch。
6. 调试时 `bin/run replay <uid> --dry-run` 看卡片 JSON，确认字段对了再真发。
7. 不同发件人/模板另起一套配置，不要在同一正则里堆 if。

## 排障

- 群没收到：`launchctl list | grep bank-notify` 看进程；`tail -30 ~/Library/Logs/bank-notify/out.log`。
- 进程活但不推送：`bin/run poll` 手动跑一次，看是否「没有新邮件」——可能是 UID 水位线超前。
- 断连：err.log 里会有「连接异常」，服务自己按 5s→300s 退避重连。
- Linux 上：`journalctl -u bank-notify -f`。
## 解析规则怎么持续迭代

银行会改邮件文案（2026-11 就从「在X快捷支付」改成了「收款X元，备注：Y」）。规则不是一次写完的，按这个闭环走：

1. **样例先入库**：拿到没见过的文案，脱敏后追加到 `tests/fixtures/samples.jsonl`（`body` + `prev` + `expect`）。
2. **再改规则**：`src/bank_notify/parser.py` 里改正则/词表，跑到这条例子里 `warnings == []`。
3. **全量回归**：`PYTHONPATH=src python3 -m unittest discover -s tests -q`，老样本不许退化。
4. **看存疑清单**：`~/Library/Logs/bank-notify/parse-watch-YYYY-MM.jsonl` 攒着所有「解析失败」和「余额与金额对不上」的邮件原文。每周扫一眼，有新格式就回到第 1 步。
5. **余额是硬证据**：有上笔余额时，收支方向按 `余额差` 判定，文案只作参考；两者矛盾会在卡片上标 ⚠️ 并记进 parse-watch。

## 部署位置（2026-11 起）

生产跑在腾讯云 Lighthouse `lhins-5aaxanbe`（101.42.94.17）的 `/opt/bank-notify`，docker compose，容器名 `bank-notify`。

- 镜像：`registry.cn-beijing.aliyuncs.com/b4/bank-notify:latest`（GitHub Actions `docker.yml` 构建推送）
- 状态真源：Tablestore 表 `bank_state`（实例 parcel-tracker，主键列 `key`，TTL 90 天）
  - `key=cursor` → 水位 `last_uid`
  - `key=sent#<uid>` → 该封邮件的处理结论（TTL 到期自动清理，无需裁剪）
  - 本地 `/data/state.json` 只是**离线缓存**：远端读不到时顶上，不会反向覆盖远端
  - 冷启动（远端空表且本地无水位）会自动把水位对齐到当前最大 UID，绝不补发历史
- env：`/opt/bank-notify/bank-notify.env`（权限 600）。Linux 无 keychain，IMAP 密码走 `BANK_NOTIFY_IMAP_PASSWORD`；另需 `ALIYUN_AK_ID/SECRET`、`TABLESTORE_ENDPOINT/INSTANCE` 才能镜像到 `bank_tx`。
- 日志：`/data/logs/pushes-YYYY-MM-DD.jsonl`，每日检查、保留 7 天；容器 stdout 走 docker json-file 10MB×3。
- 镜像内置 `tablestore`，每笔变动抄送到 Tablestore `bank_tx` 表，供 lifeboard 查历史。**缺该依赖时 mirror 会静默跳过**，卡片照发但历史不增长。

Mac 端 LaunchAgent `fit.a4.bank-notify` 已停用（plist 保留在 `deploy/`）。需要回到本机跑时，在 GUI 会话里重新加载该 plist 即可。
