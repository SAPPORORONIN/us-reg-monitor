# 美国消费品法规变更监测（us-reg-monitor）

定时检查美国联邦层面与服装、家纺、配饰、纺织玩具相关的法规变化，只在真正有变化时提醒，来源出故障时一定会报出来。

**当前是批 1**：接入 Federal Register API、eCFR API、CPSC 召回 API 三个来源（都不需要 key）。州来源、周报、静态看板、对外导出文件、看门狗按方案放在后续批次。

## 它做什么

1. 每个来源一个适配器（`monitor/adapters/`），把官方数据整理成统一的「变更事件」（`schema/event.schema.json`）。
2. 每条官方记录保留历史快照（`data/records/`），只在实质字段变化时追加一行，能回答「哪天、从什么变成了什么」。
3. 相关度用确定性规则判断（`monitor/relevance.py`），每条事件都写明命中了哪条规则、哪个字段、哪个值、对应配置里哪个品类。
4. 分三级：P1 开 GitHub issue；P2 进周报（周报在批 3）；P3 只入库。
5. 生成未来 90 天关键日期日历（`calendar/upcoming.json`、`calendar/upcoming.ics`），含生效日、意见截止、DFR 撤回截止，以及「撤回截止已过、FR 上未见撤回通知」的待确认条目。P1 记录在 T-30、T-7、T-1 各提醒一次（作为 issue 评论）。
6. 每次运行都留下健康记录：返回条数、不带过滤的合理性查询、金丝雀记录、字段契约、新鲜度。任何一项不通过：这次数据进隔离区不并入正式记录、工作流以失败结束（GitHub 发邮件）、健康 issue 打开。健康 issue 看的是每个来源最近一次运行的状态（eCFR 一天一次，FR 和召回一天两次），所有来源都恢复才关闭；本次运行没留下健康记录也算故障。

## 改关注范围

只改 `scope/categories.toml`（品类 → CFR 部分、关键词、召回产品类型、排除词、重点案卷、清单类通知），不改代码。改完跑：

```
python -m monitor check-config --online
```

它会核对每个 CFR 部分在 eCFR 当前目录里真实存在、每个 FR 机构代码有效。来源接口、频率和自检阈值在 `scope/sources.toml`。

## 上线开关（三道闸门）

定时工作流 `.github/workflows/monitor.yml` 只有同时满足下面条件才会做事：

| 闸门 | 作用 |
|---|---|
| 运行在 `main` 分支 | 其他分支上的工作流不会抓取、不会提交数据 |
| 仓库变量 `MONITOR_ENABLED` = `true` | 打开定时抓取和数据提交 |
| 仓库变量 `ISSUES_ENABLED` = `true` | 打开自动开 issue；没打开时只生成预览 |

仓库变量在 Settings › Secrets and variables › Actions › Variables。工作流要由仓库主人合并或修改 cron，GitHub 的定时任务失败邮件才会发给你。

## 本地运行

只用 Python 3.11 以上的标准库，不需要安装任何包。

```
python -m unittest discover -s tests -t .      # 单元测试、故障注入、验收回测 A/B/C（离线，用官方原始响应）
python -I tools/live_backtest.py               # 在线回测：直接调官方接口核对 A/B/C
python -m monitor run --sources fr,ecfr,recall # 抓取（默认写入 data/、calendar/）
python -m monitor publish                       # 没有 ISSUES_ENABLED 时只写预览到 out/issues-preview/
```

## 目录

```
monitor/            代码（adapters/ 三个适配器；relevance 相关度；calendar 日历；issues issue 渲染与发布）
scope/              关注范围和来源配置（TOML）
schema/             事件格式 JSON Schema（schema_version 1.0）
data/  calendar/    由定时任务写入
tests/              测试；tests/fixtures/ 是 2026-12-25 从官方接口取回的原始响应
tools/              在线回测脚本
docs/               来源登记、设计决定和与方案的偏离、issue 样例
```

## 对外接口（预留）

批 1 的事件数据在 `data/events/*.jsonl`，格式见 `schema/event.schema.json`，每条事件都带 CFR 引用和官方链接。批 3 再出固定网址的 `export/events.json`、`export/events.csv`、`export/cfr-index.json`。现在不接任何其他仓库。

## 资料规则

事实只取官方原文，来源和访问日期见 `docs/sources.md`。仓库里不放任何企业内部资料，也不放 ASTM、AATCC、ISO、UL 等标准原文。
