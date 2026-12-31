# 美国消费品法规变更监测（us-reg-monitor）

定时检查美国联邦层面与服装、家纺、配饰、纺织玩具相关的法规变化，只在真正有变化时提醒，来源出故障时一定会报出来。

**当前是批 3b 第一步**（批 1 含第一批修复；批 2 的 FR 长合规期补抓和 issue 自动关闭；批 3a 的静态看板；批 3b 第一步的月度汇总）：接入 Federal Register API、eCFR API 两个来源（都不需要 key），外加看门狗、发布到 GitHub Pages 的静态看板和每月一期的汇总 issue。对外导出文件（批 3b 其余部分）和州来源按方案放在后续批次。

**CPSC 召回已于 2026-12-25 移出本仓库**（JAX 定案：召回提醒和统计和另一个项目「CPSC 召回看板」重叠，交给那边；本仓库只管法规变化）。不再抓召回、不开召回 issue、看板上没有召回页，看门狗也不再查召回。`data/` 里以前留下的召回数据已删除（JAX 定案），git 历史里还在。设计决定、和方案的偏离、延后项及其触发条件见 `docs/decisions.md`。

## 101 手册（看板的另一半，2026-12-25 起）

看板是一个整体两部分：**101 手册**讲「这个产品应该遵守什么」（服装、家纺、配饰、纺织玩具四个类目，每个子品类涉及哪些美国法规），**监测**讲「什么变了、什么时候生效」。两部分同仓库、一起构建，网址上的「101 手册」就是它。

- 数据在 `handbook/`（法规清单、适用矩阵、品类树、材料触发、加州清单），是 101 页面唯一的数据来源，页面从数据生成，不手写表格。格式、强度定义、标记规则见 `handbook/README.md`。
- 校验：`python -m monitor check-handbook`（`check-config` 也会跑），CI 每次推送都跑，发布前也跑。
- 监测只给法规卡**打标记**（拟议中未生效 / 已发布 X 日生效待更新 / 已生效待更新），不改写卡片正文；正文改写走批次复核。
- 每张法规卡带监测编号和监测状态（已在监测 / 来源已接只缺配置 / 没有来源）；不在监测范围的汇总在缺口表，扩不扩等批准。
- 每张法规卡预留 cpsc-cases 联动键（CFR 编号 + 品类标签），本批不联动。
- 第一步只有骨架数据（核心义务一句话、适用强度、监测状态），卡片正文第二步分批填：A 批横切层和四类目共用法规，B 批服装专属法规和服装类目页（子品类速查、常见误分类，数据在 `handbook/categories/`）。

## 它做什么

1. 每个来源一个适配器（`monitor/adapters/`），把官方数据整理成统一的「变更事件」（`schema/event.schema.json`）。
2. 每条官方记录保留历史快照（`data/records/`），只在实质字段变化时追加一行，能回答「哪天、从什么变成了什么」。
3. 相关度用确定性规则判断（`monitor/relevance.py`），每条事件都写明命中了哪条规则、哪个字段、哪个值、对应配置里哪个品类。
4. 分三级：P1 开 GitHub issue；P2 进月度汇总（JAX 2026-12-25 改为月度，见下面「月度汇总」）；P3 只入库。三级都在看板上可查。
5. FR 除了按发布日回看，还对每条查询用「生效日 ≥ 今天」「意见截止 ≥ 今天」各补抓一次（每条查询只在第一次出现时跑），抓发布很早但日期还在以后的长合规期规则。
6. 生成未来 90 天关键日期日历（`calendar/upcoming.json`、`calendar/upcoming.ics`），含生效日、意见截止、DFR 撤回截止，以及「撤回截止已过、FR 上未见撤回通知」的待确认条目。P1 记录在 T-30、T-7、T-1 各提醒一次（作为 issue 评论）。
7. 每次运行都留下健康记录：返回条数、不带过滤的合理性查询、金丝雀记录、字段契约、新鲜度。任何一项不通过：工作流以失败结束（GitHub 发邮件）、健康 issue 打开、增量游标不前进（下次从旧游标往回看）；字段契约、合理性查询、金丝雀失败或翻页超上限时，这次数据进隔离区不并入正式记录。健康 issue 看的是每个来源最近一次运行的状态（eCFR 一天一次，FR 一天两次），所有来源都恢复才关闭；本次运行没留下健康记录也算故障。
8. 事件先写、快照后写：建事件失败或取不到条文全文时不写新快照，下次运行补报。
9. 整轮时限 20 分钟，到时不再发请求，照常写健康记录和发布，不会被工作流 30 分钟上限直接杀掉。
10. 看门狗（`.github/workflows/watchdog.yml`）每天检查一次：超过 36 小时没有任何运行，或某个来源太久没成功，就开或评论健康 issue。批 3a 起还读一次线上看板的 `data/build.json`，看板数据比仓库里最近一次运行落后超过 24 小时，就开或评论单独的看板健康 issue（追上后自己关；`expect_live = true` 时网站返回 404 也告警）。
11. FR 规则撤回后、或生效日已过且没有待确认事项时，自动关闭对应 issue，关前评论写明依据。

## 改关注范围

只改 `scope/categories.toml`（品类 → CFR 部分、关键词、排除词、重点案卷、清单类通知），不改代码。改完跑：

```
python -m monitor check-config --online
```

它会核对每个 CFR 部分在 eCFR 当前目录里真实存在、每个 FR 机构代码有效。来源接口、频率和自检阈值在 `scope/sources.toml`。

## 上线开关（三道闸门）

定时工作流 `.github/workflows/monitor.yml`、看门狗 `.github/workflows/watchdog.yml` 和月度汇总 `.github/workflows/summary.yml` 只有同时满足下面条件才会做事：

| 闸门 | 作用 |
|---|---|
| 运行在 `main` 分支 | 其他分支上的工作流不会抓取、不会提交数据 |
| 仓库变量 `MONITOR_ENABLED` = `true` | 打开定时抓取和数据提交 |
| 仓库变量 `ISSUES_ENABLED` = `true` | 打开自动开 issue；没打开时只生成预览（每次运行都上传为 Actions 产物，保留 30 天） |

仓库变量在 Settings › Secrets and variables › Actions › Variables。工作流要由仓库主人合并或修改 cron，GitHub 的定时任务失败邮件才会发给你。

## 上线顺序（必须按这个顺序）

1. 建 `main` 分支，并在 Settings › General 把**默认分支改成 `main`**。定时任务只在默认分支上触发；默认分支不是 main 时，工作流会一声不响地什么都不做。
2. `main` 如果设了分支保护，要给 `github-actions[bot]` 留直推通道，否则每次数据提交都会失败。
3. **两个变量同时设**：`MONITOR_ENABLED` 和 `ISSUES_ENABLED` 统一写小写 `true`。不要先开 `MONITOR_ENABLED` 跑一段时间再开 `ISSUES_ENABLED`：只有「还有未来日期」的 FR 记录不受 14 天发布窗口限制，其他积压的 P1（例如没有关键日期的清单更新）超过 14 天就不再开 issue。
4. 设好变量后，到 Actions › monitor 点 **Run workflow** 手动运行一次（来源保持默认 `fr,ecfr`；填 `recall` 会直接报错）。这样一上线就有运行记录，看门狗当天不会因为找不到运行记录而误报。
5. 首跑只会开 1 个 issue（16 CFR 1263 纽扣电池 DFR，2026-12-25 实跑）。

## 需要人工做的事

- **关 issue**：FR 规则 issue 在规则撤回、或生效日已过且没有待确认事项时自动关闭，关前留评论写明原因和依据；撤回通知自己的 issue 随原规则一起关，两条评论互相引用（批 2，规则见 `docs/decisions.md`「批 2」）。下面这些仍要人工关：只跟踪 eCFR 条文的 issue、关联不上原规则的撤回通知 issue、健康以外你自己开的 issue，以及自动关过又被 P1 跟进重开的 issue（重开后不再自动关）。关掉的 issue 以后收到 P1 跟进会自动重开。
- **每月看一次是否还在跑**：GitHub 对公开仓库「60 天没有仓库活动」会停用所有定时工作流，机器人提交算不算活动官方没有写明（未验证）。被停用时看门狗也一起停用，所以每月第一天看一眼 `data/health/last_run.json` 的提交时间或 Actions 页；超过两天没有新提交，就到 Actions 页把 monitor、watchdog 和 summary 点 Enable。详见 `docs/decisions.md` F-5。
- **月度汇总 issue 看完后人工关**：每月一期，不自动关（见「月度汇总」）。

## 月度汇总（批 3b 第一步）

JAX 2026-12-25 07:30Z 定「按每月」：月初发，列上个月的 P2 和未来 90 天的关键日期，当月什么都没有就不发；P1 照旧在发现时立即开 issue。

- **什么时候**：`.github/workflows/summary.yml` 每月 1 日 UTC 03:23（新加坡 11:23）运行，汇总上个月。GitHub 排队可能晚几个小时，不影响内容（按「首次入库时间」算月份）。和 monitor 一样只在 main、`MONITOR_ENABLED = true` 时运行，真开 issue 还要 `ISSUES_ENABLED = true`。
- **一期 issue 里有什么**（标题 `[月度汇总] YYYY-MM：…`，标签 monitor、summary，正文中文，官方英文标题和链接照原文）：
  1. 上个月首次入库的 P2 事件，分「命中关注范围」「未归类（CPSC 规则类文件没命中范围）」「首跑补入的历史记录」三组；
  2. 从运行当天起未来 90 天的关键日期（和 `calendar/upcoming.json` 同一份日历），P1 记录写明已有的 issue 号（T-30/T-7/T-1 提醒在那里），P2 记录写明不开 issue；另列撤回截止已过、未见撤回通知的 DFR；
  3. 上个月每个来源运行了几次、几次没通过。
- **不重复、不漏**：P1 不进汇总（已有自己的 issue）；已作为评论发在 P1 规则 issue 上的 P2（例如 eCFR 确认某条 P1 规则）只列一行编号，不重复正文；P3 只在看板和 `data/` 里。上个月没有 P2、未来 90 天也没有关键日期时不发（记录为「空月」）。同一个月已有汇总 issue（标记 `<!-- monthly: YYYY-MM -->`）就不再开第二个。
- **手动运行**：Actions › summary › Run workflow。`mode` 默认 **preview**：只生成预览（Actions 产物 `summary-preview-<运行号>`，保留 30 天），不开 issue、不往仓库写东西；选 **publish** 才真开 issue。`month` 不填就是上个月，只能填已经过完的月份。本地：`python -m monitor summary --month 2026-12`（默认 preview，写 `out/summary-preview/`）。
- **不会静默失败**：publish 模式每次都写 `data/summary/<YYYY-MM>.json`（已开 / 已存在 / 空月 / 只生成预览 / 失败）。开 issue 失败时记录写「失败」、工作流以失败结束（GitHub 发邮件）。看门狗每天查：从 `scope/sources.toml [summary].first_month` 起，每个月在下月 1 日 00:00 UTC 之后 48 小时（`grace_hours`）还没有完成的记录，就开单独的月度汇总健康 issue（标记 `<!-- summary-health -->`，标签 monitor、health），补好后看门狗自己关。

## 静态看板（批 3a）

网址：`https://sappororonin.github.io/us-reg-monitor/`（仓库名小写化后的 Pages 默认地址，以开启后 GitHub 显示的为准）。

- 页面：首页、101 手册（`handbook/` 下每部法规、每个子品类各一页，另有总览、四个类目页、法规清单、适用矩阵、横切层、材料触发、加州清单、缺口表，见上一节）、事件、日历、CFR 条文、系统健康、关注范围，另外每条有事件的官方记录一页（`r/<记录>.html`，页上写这条记录落到了哪张 101 法规卡）。召回页已随召回一起去掉（2026-12-25）。内容预渲染进 HTML，生成时就按默认筛选（只看相关）把其余行藏好，不开 JavaScript 看到的和线上默认视图一样；一小段原生 JS 只做切换和筛选、把筛选条件写进网址 `#` 后面（可收藏、可分享）、按浏览器当前时间判断来源是否超时（超过 `scope/sources.toml` 的 `watchdog_hours` 就变红）。不用任何前端库、不连 CDN，页面不发外部请求（每页带 Content-Security-Policy）。
- 事件列表默认「只看相关」（P1、P2 和任何有品类的事件），可切「全部」。
- 首页「P1 待跟进」的口径写在页面上：最高级别为 P1 的 Federal Register 记录中，当前状态不是「已撤回」「已生效」，且至少有一个今天或以后的关键日期。**它不是 GitHub issue 开着的数量**：issue 开关状态不在数据里，看板只给 issue 链接。
- 发布：`.github/workflows/pages.yml` 在 monitor、watchdog 每次运行结束后、有人推 main 时、或手动运行时，检出 main 最新提交，跑看板和 101 手册测试、校验 101 手册数据，构建 `site/` 并自检，用 GitHub Actions 方式发布。构建只有读权限，写权限（pages、id-token）只给发布那一步。网站不提交进仓库。
- **开启 Pages（仓库主人手动做一次）**：Settings › Pages › Build and deployment › Source 选 **GitHub Actions**，不用选分支、不用填自定义域名。开启后到 Actions › pages 点 Run workflow 手动跑一次。
- 看板自己停更：看门狗每天读一次线上的 `data/build.json`（网址在 `scope/sources.toml` 的 `[dashboard]`），看板的数据比仓库里最近一次运行落后超过 24 小时就开单独的看板健康 issue（标签 monitor、health），追上后看门狗自己评论并关闭。`[dashboard]` 的 `expect_live = true`（本批设定）时，网站返回 404（Pages 被关或部署被删）也开这个 issue；设成 false 时 404 只记警告（网站还没开的阶段用）。
- 本地构建：`python -m monitor site --out site --check`，打开 `site/index.html` 即可（不需要服务器）。直接从本地文件打开时，有的浏览器按安全策略不运行页面脚本，这时只能看默认视图（切换和筛选不起作用）；发布到 Pages 后不受影响。

## 本地运行

只用 Python 3.11 以上的标准库，不需要安装任何包。

```
python -m unittest discover -s tests -t .      # 单元测试、故障注入、验收回测 A/B/C（离线，用官方原始响应）
python -I tools/live_backtest.py               # 在线回测：直接调官方接口核对 A/B/C
python -m monitor run --sources fr,ecfr        # 抓取（默认写入 data/、calendar/）
python -m monitor publish                       # 没有 ISSUES_ENABLED 时只写预览到 out/issues-preview/
python -m monitor watchdog                      # 看门狗：最近运行是否按时、看板是否停更、月度汇总是否按时
python -m monitor summary                       # 月度汇总：默认只写预览到 out/summary-preview/；--mode publish 才开 issue
python -m monitor check-config --online         # 配置检查（未知键、品类、州代码、FR 清单、查询 id 等）+ 在线核对
python -m monitor site --out site --check       # 构建静态看板并自检（不联网，只读 data/、calendar/、scope/）
```

## 目录

```
monitor/            代码（adapters/ 两个适配器；relevance 相关度；calendar 日历；issues issue 渲染与发布；summary 月度汇总；site/ 静态看板）
scope/              关注范围和来源配置（TOML）
schema/             事件格式 JSON Schema（schema_version 1.0）
data/  calendar/    由定时任务写入
tests/              测试；tests/fixtures/ 是 2026-12-25 从官方接口取回的原始响应
tools/              在线回测脚本
docs/               来源登记、设计决定和与方案的偏离、issue 样例
```

## 召回留下的历史数据

召回移除前写进 `data/` 的召回数据已按 JAX 定案从 main 删除（`data/records/cpsc_recall/`、`data/state/cpsc_recall.json`、`data/events/` 和 `data/health/runs-*.jsonl` 里的召回行、`data/health/latest.json` 的召回条目），git 历史里还在。程序仍保留一道防线（`monitor/store.py` 的 `RETIRED_SOURCES`）：万一旧的召回行回到 `data/`，读事件时跳过、健康汇总不算，进不了 issue、日历和看板，也不会开或卡住健康 issue。

## 对外接口（预留）

批 1 的事件数据在 `data/events/*.jsonl`，格式见 `schema/event.schema.json`，每条事件都带 CFR 引用和官方链接。批 3 再出固定网址的 `export/events.json`、`export/events.csv`、`export/cfr-index.json`。现在不接任何其他仓库。

## 资料规则

事实只取官方原文，来源和访问日期见 `docs/sources.md`。仓库里不放任何企业内部资料，也不放 ASTM、AATCC、ISO、UL 等标准原文。
