# 工时报价（work-quotes）

跟单员拿织单号开一张工时报价：系统从机位工况里选**一档**，回报该机位在
**开班后第几分钟交样**（`delivery_minute`）与**占用几分钟调机**
（`setup_minutes`）。报价一旦开出，两项分钟即冻结；每张报价只承诺一档。

## 业务规则

1. **相对班头计时，与记时起点无关。** 两项分钟都是相对开班时刻的整数分钟。
   请求可带 `clock_origin`（整数偏移或文本钟点，别名 `origin` /
   `clock_base` / `day_offset` 等），它只被记录在报价上，**不参与任何排序
   或计算**。同一织单连续五天换起点，返回同一机位和同一对分钟数。
2. **选档评分**沿用换线推荐的机会成本口径：

   ```
   score = setup_minutes + wait_fee_coef * delivery_minute / due_minute
   ```

   `due_minute`（客户交期，叙事中为 80）与 `wait_fee_coef`（等机费系数，
   叙事中为 20）取请求覆盖值，否则取织单的 `due_by` 与 `wait_fee_coef`
   （旧数据回退到 `hold_cost`）。排序键为
   `(score, delivery_minute, setup_minutes, loom)`，全部确定可复现。
   叙事世界中：甲机 `(14,12)` 得 15.5，乙机 `(58,6)` 得 20.5，故报甲机。
3. **纱批合用是可行性闸门。** 复用 `eligible-spools` 的捻向、直径偏差、
   干燥、色号与克重校验；没有合用纱批时返回 `shortage`，没有可行机位时
   返回 `manual_schedule`，均不写报价。
4. **报价号即业务幂等键。** `issue-work-quote` 的 `code`（别名
   `quote` / `quote_no` 等）是报价号；同号重试且织单相同，直接返回原报价
   （响应带 `idempotent_replay: true`），不新增报价行、不重复出价。
   同号对应不同织单返回 `quote_conflict`。
5. **晚到停机只追加。** `record-loom-downtime` 向
   `loom_downtime_records` 写一条不可改、不可删的记录；有停机记录的机位
   视为当下不可用。
6. **替机二维匹配与待重议。** `quote-replacements` 凭报价号取出当初承诺的
   `(delivery_minute, setup_minutes)`，在“除报价机位外、无停机记录、仍能
   做该织单”的机位中要求**同时**满足：

   ```
   delivery_minute <= promised_delivery_minute
   setup_minutes   <= promised_setup_minutes
   ```

   * 存在双满足机位：报价状态推进为 `covered`，结果在 `replacements`。
   * 没有双满足，但同时存在
     `partial_delivery`（交样赶得上、调机超支）与
     `partial_setup`（调机够短、交样迟到）两类：报价标记
     `pending_review`（响应 `status_text="待重议"`、`verdict="cross_partial"`、
     `cross_pattern=true`），并在 `work_quotes_revisions` 留
     `reviewed` 证据。
   * 只有一侧局部机或无候选，同样置 `pending_review`，`verdict` 分别为
     `partial_one_side` / `no_viable_replacement`。
   * 复核重复调用且状态未变时不新增修订。

## 命令一览（主名；另登记了大量同义命令名）

| 命令 | 角色 | 关键入参 | 说明 |
|---|---|---|---|
| `issue-work-quote` | operator/admin | `code?`, `order`(织单号), `clock_origin?`, `due_minute?`, `wait_fee_coef?` | 开报价；`code` 缺省生成 `Q000001` 式报价号 |
| `get-work-quote` | 任意 | `code` | 读报价（含中英文字段别名与 `status_text`） |
| `browse-work-quote` | 任意 | `limit?`, `after?`, `order_code?`, `loom?`, `status?` | 列报价 |
| `revisions-work-quote` | operator/admin | `code` | 报价修订证据链 |
| `record-loom-downtime` | operator/admin | `loom`, `code?`, `minute?`, `clock_origin?`, `reason?`, `note?` | 追加晚到停机记录 |
| `browse-loom-downtime` / `get-loom-downtime` | 任意 | `loom?` / `code` | 停机台账 |
| `quote-replacements` | 任意 | `code` | 查替机并推进复核状态 |
| `register-quote-loom` | operator/admin | `code`, `condition_class?`, `delivery_minute`, `setup_minutes`, `note?` | 登记独立工时工况机位 |
| `browse-quote-loom` / `get-quote-loom` | 任意 | 过滤/`code` | 工况机位台账 |
| `revisions-quote-loom` / `withdraw-quote-loom` | 证据 TEAM / 撤回 ADMIN | 同既有登记命令 | 证据与撤回 |

响应同时给出规范字段与叙事别名（如 `machine`/`loom_code`、
`sample_minute`/`finish`、`setup`/`preparation`、`quote_no`），便于不同
调用方对照。所有命令同样经 HTTP：先 `POST /session` 取令牌，再
`POST /commands/<命令名>`（中文命令名需 URL 编码）。

## 数据模型（迁移 `domain/migrations/05_work_quotes.sql`）

* `work_quotes`：报价主表，承诺两项分钟、评分、系数、交期、记时起点标签与
  `status ∈ {quoted, pending_review, covered}`；状态推进按既有修订触发器
  要求 `revision+1`，撤回后只读。
* `work_quotes_revisions`：`registered / reviewed / revised / withdrawn`
  不可改写证据。
* `loom_downtime_records`：只追加停机台账，带 `UPDATE/DELETE` 拒绝触发器。
* `work_quote_machines` + `_revisions`：甲乙工况机位的独立两项分钟登记。
* 既有 `weave_orders` 增加 `wait_fee_coef`（默认 0，旧算法仍用
  `hold_cost`）；既有 `loom_positions` 增加可空的
  `quote_delivery_minute` / `quote_setup_minutes`，登记机位时也可直接用
  `delivery_minute` / `setup_minutes` 等别名写入；为空时仍按张力距离公式
  折算（`loom-change-time` 原算法不变）。

## 性能

64 台机（甲乙工况各 32）与 32 筒合用纱的世界由
`quote_scenario.seed_story(scale=True)` 装载；选档只做几条批量 SQL 加
内存排序，单次引擎计算约 0.2 ms。经完整 `dispatch.invoke`（每请求独立
连接、同一事务写报价+审计并提交）连开五张报价，`python3 -m app quote-demo`
在本仓环境测得中位约 6–10 ms（沙箱 fsync 抖动时偶发升高），满足
“中位不超过 12 毫秒”的接口预算；HTTP 环回另加少量传输开销。

## 自检

```sh
python3 -m unittest tests.test_work_quotes -v
python3 -m app quote-demo            # 完整叙事回放 + 计时，全部不变量通过时退出 0
python3 -m app quote-seed            # 装入故事 + 64 机世界到默认/--database 库
```
