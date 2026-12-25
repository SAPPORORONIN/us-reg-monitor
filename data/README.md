# data/

由定时任务写入，不要手改。

- `records/<来源>/<记录>.jsonl`：每条官方记录的历史快照，只在实质字段变化时追加一行（抓取时间、指纹、字段）。相邻两行就能回答「哪天、从什么变成了什么」。
- `events/<年-月>.jsonl`：变更事件，`event_id` 唯一。
- `state/<来源>.json`：上次成功运行的日期（增量游标，来源不健康时不前进）；eCFR 另记已建基线的 CFR 部分（`baselined_parts`）。
- `health/runs-<年-月>.jsonl`、`health/latest.json`：每次运行每个来源的健康记录（条数、合理性查询、金丝雀、新鲜度、HTTP 错误）。批 3a 起另记 `http_retries`（本次 HTTP 重试次数）；之前的记录没有这个字段，看板显示「未记录」。
- `quarantine/`：检查没通过的原始响应。这里的数据不会并入正式记录。
- `outbox/published.jsonl`：已经发到 GitHub issue 的事件。只作缓存：发之前还会回查 issue 正文和评论里的事件标记，这个文件丢了也不会重复发。

召回已于 2026-12-25 移出本仓库（JAX 定案），召回留下的记录、状态、事件行和运行记录也已删除，git 历史里还在。`health/last_run.json` 的 `sources` 里还写着上一次运行跑过 `cpsc_recall`，下一次运行会整份重写。
