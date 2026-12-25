# data/

由定时任务写入，不要手改。

- `records/<来源>/<记录>.jsonl`：每条官方记录的历史快照，只在实质字段变化时追加一行（抓取时间、指纹、字段）。相邻两行就能回答「哪天、从什么变成了什么」。
- `events/<年-月>.jsonl`：变更事件，`event_id` 唯一。
- `state/<来源>.json`：上次成功运行的日期（增量游标）。
- `health/runs-<年-月>.jsonl`、`health/latest.json`：每次运行每个来源的健康记录（条数、合理性查询、金丝雀、新鲜度、HTTP 错误）。
- `quarantine/`：检查没通过的原始响应。这里的数据不会并入正式记录。
- `outbox/published.jsonl`：已经发到 GitHub issue 的事件。
