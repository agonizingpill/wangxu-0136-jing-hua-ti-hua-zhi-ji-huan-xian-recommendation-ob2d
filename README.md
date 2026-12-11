# 经花 · 提花织机换线推荐

虚构的白砂提花作坊有两台教学织机和一个小工单仓。领料单、打样片和织机停台记号过去分三本。课堂插单时容易把同颜色不同细度的纱误作替代，并高估可及时换色的机位。经花接收纹样、库存和在机状态，交给领班锁纱后开始编排。

查询围绕提花织机的待织纹样和已装经轴，交付能保留前一工作单交期的改线排产和锁纱凭证。同色纱的直径、捻向或剩余毛量不适配时不下达换线令。

## 启动和复盘

需要 Python 3.11.2。以下命令在仓库根目录运行。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app call motif-material --role viewer --body '{"code":"FERN","meters":2}'
python3 -m unittest
docker compose up -d --build --wait
curl http://127.0.0.1:19815/health
```

服务 HTTP 的 `POST /session` 接受 `role` 和 `password` 并发放短期令牌。以 `Authorization: Bearer` 提交到 `POST /commands/<命令>`。`GET /commands` 列出当前权限范围。演示账号为 `admin`、`operator`、`viewer`，默认密码分别为 `admin-demo`、`operator-demo`、`viewer-demo`。

## 业务命令

| 模块 | 命令 | 用途 |
|---|---|---|
| 纹样规格 | `motif-material` | 按织物长度估算包含固定穿经余耗与累计损耗的毛料。 |
| 可配色批卷 | `eligible-spools` | 按捻向、直径偏差和克数找合格纱批，缺测不得当零损耗。 |
| 经轴当前机位 | `loom-change-time` | 把已装经轴的张力距离折算成调整工时，容量不够则不占排产队列。 |
| 待织插单 | `suggest-loom-turn` | 组合机位与纱批，按延误机会成本、设置距离与夹耗推荐。 |
| 锁纱领料凭证 | `reserve-loom-turn` | 事务内根据实时推荐扣减毛纱并占用机位，重试使用同一锁纱单。 |

在线算法采用换线张力距离、损耗毛量与交期机会成本。有效记录、修订证据和操作回执经 SQLite WAL 持久化；命令执行和审计提交在同一事务。接口可用相应 `get-*`、`browse-*` 和 `revisions-*` 命令复核旧值与修订来源。

`fixtures/day.json` 包含虚构业务样例、操作和预期响应。第二次运行 `seed` 保留在线修订。`demo` 使用独立临时数据库并逐步输出 JSON。

容器包含 API、HTTP 网关、后台检查、SQLite 一致性备份与审计处理。默认数据库为 `data/service.sqlite3`。本地操作与容器的配置方法见 [运行手册](docs/operating.md)。项目采用 [MIT License](LICENSE)。
