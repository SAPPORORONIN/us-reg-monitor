# 设计决定与和方案 v1 的偏离（批 1、批 2、批 3a、召回移除）

方案见 `/mnt/project-files/us-reg-monitor/plan.md`（项目共享文件夹，不在仓库里）。JAX 2026-12-25 选了「全按推荐」，接受方案里的 9 条推荐；其中 MVP 第一批接 FR、eCFR、召回三个来源。

> **2026-12-25 召回已移出本仓库**（见文末「召回移出本仓库」）。下面各批里关于召回的决定、回测和延后项都是当时的记录，保留作历史，不再适用。

## 与方案的偏离

| # | 方案写的 | 批 1 实际做的 | 原因 |
|---|---|---|---|
| D1 | 批 1 只接 FR；eCFR、日历、issue 在批 2；召回在批 3 | 批 1 接 FR + eCFR + 召回，并做了 90 天日历、T-30/T-7/T-1 提醒、issue 渲染和发布（默认关闭） | JAX 接受的推荐是 MVP 第一批接三个来源；验收 A 要求日历里有撤回截止和生效日 |
| D2 | 配置文件用 YAML（`categories.yml`） | 用 TOML（`scope/categories.toml`） | Python 标准库自带 TOML 解析，不用安装任何包 |
| D3 | 验收 B 是「2027-02-13 条文变化」 | B 分三层：①真实数据：eCFR 在 2026-11-18 给 1263.3 加了「Link to an amendment published at 91 FR 74090」，系统识别为「待生效修订」并关联到 FR 2026-23435；②合成数据：模拟 2027-02-13 条文真的变化；③合成数据：生效日过后条文没变 → P1 意外提醒 | eCFR 现在查不到未来日期（实测返回 404），2027-02-13 的变化只能模拟 |
| D4 | DFR 撤回截止没有专门字段，要从 `dates` 原文解析 | 仍从 `dates` 原文解析（保存原文片段），同时发现 FR API 把这一天放在 `comments_close_on`；两者不一致时在事件里提示人工核对 | 实测 2026-23435 和 2026-14822 都是这样 |
| D5 | eCFR 存范围内每个小节的文本和哈希 | 首次运行只存每个小节的版本列表（619 个小节，不产生事件）；之后某小节出现新版本时才取新旧两版全文比较 | 首次全量取全文要 600 多次请求；按需取够用，也减轻对 eCFR 的压力 |
| D6 | 原始响应压缩存档 180 天（`data/raw/`） | 没做；只在检查不通过时把原始响应放进 `data/quarantine/` | 正常数据已经有快照历史和 Git 历史；全量存原始响应会让仓库很快变大。需要的话后续批次加 |
| D7 | 看门狗工作流（36 小时没成功运行就告警） | 第一批修复时已做（`.github/workflows/watchdog.yml`，见下文 F-4） | 复核和 MUSE 审计都认为上线前要有 |
| D8 | 方案 7.1 里 UFLPA 通知 2026-15628 的案卷号 DHS-2026-0661 | FR API 的 `docket_ids` 字段是空的 | 实测；规则不依赖案卷号，按机构 + 标题识别 |
| D9 | 分支名 `claude/batch-1` | `claude/project-thread-1dqysa` | 本会话指定的开发分支 |

## 批 1 里的判断（复核时请重点看）

1. **首次运行不刷屏**：每个来源第一次运行看作「补历史」（FR 回看 90 天、召回回看 60 天）。补历史产生的 P1 只有「还有未来日期或撤回截止待确认」的才开 issue（第一批修复后不限 90 天日历窗口，见 F-3）。按 2026-12-25 第一批修复后的实跑，首次运行只会开 1 个 issue（16 CFR 1263 纽扣电池 DFR）。过去 60 天的 P1 召回（基线 dfa1e91 实跑 10 条，原文误写成 14 条，14 是 P2 召回数；修复后实跑 9 条）不会补开 issue，事件照样入库。
2. **只发 14 天内的事件**：issue 只处理 14 天内首次出现的事件，避免以后打开 `ISSUES_ENABLED` 时把积压一次性发出去。例外：FR 记录还有未来日期（或撤回截止已过待确认）的事件不受 14 天限制（F-3）。
3. **宽口径 CFR 部分只算 B 级**：16 CFR 1112（CPSC 每出一个新标准都会顺带修订）、19 CFR 12（也管文物进口限制）、19 CFR 102、19 CFR 134。
4. **16 CFR 1263 归到配饰和纺织玩具**，不归服装。方案草案里写过「发光服饰」，但没有官方依据，先不放。
5. **召回产品类型**取自 2024-12 至 2026-12 召回数据里实际出现的值；较早记录的类型多为空，所以同时用关键词。玩具类型很宽，只靠类型命中只到 B 级，标题或产品名出现 plush、stuffed、fabric 等纺织词才到 A 级；第一批修复后家纺也这样处理（F-2）。头盔（Headgear or Helmets）和 Bags, Not Specified 不算在内。
6. **排除词只降级不删除**：机动车、医疗器械、文物进口限制、衣柜类家具（召回标题常带 clothing storage）等。第一批修复后只降关键词类命中（F-2）。
7. **issue 用中文写结构和说明，标题和摘要保留官方英文原文**，附官方链接；所有日期都写出处字段，从原文解析的附原文片段。
8. **对 FR 的请求不带任何个人或项目信息**（User-Agent 是通用名称）。

## 复核后修改（2026-12-25）

- **必须改 1**：健康 issue 原来只看本次运行就关闭；eCFR 一天跑一次，FR 和召回一天两次，eCFR 坏了后 FR 和召回成功会误关 issue。现在按 `data/health/latest.json` 里每个来源最近一次的状态判断，评论列出仍未恢复的来源；`run` 结束时写 `data/health/last_run.json`，`publish` 找不到 90 分钟内的本次运行记录就当故障。
- **必须改 2**：「生效日已到但条文没变」原来按今天算，没看 eCFR 该编更新到哪天（现在 16、19、40 编都只到 2026-12-22）。现在只在生效日早于该编 `up_to_date_as_of` 至少一天、且在它之前 10 天内时才判断（留一天给 eCFR 当天入库）。

## 第一批修复（2026-12-25）

依据：MUSE 对批 1 的审计（JAX 2026-12-25 03:15Z 贴入）、逐条核实结果、JAX 03:27Z 定案。定案是准绳，和 MUSE 原写法不一致的地方以定案为准。五步分别提交在分支 `claude/project-thread-1dqysa` 上。

### JAX 的三项决定（2026-12-25 03:27Z，原话摘录）

1. **上线方式**：「建 main、默认分支改 main、MONITOR_ENABLED 与 ISSUES_ENABLED 同时开——但在修复完成、JAX 复审通过、用户明确说上线之后。本批不动。」本批没有建 main、没有改默认分支、没有设变量、没有开任何 issue。
2. **补历史**：「首跑不补开历史 issue，但只要有未来日期就开，不限 90 天。」已按此实现（F-3）。
3. **16 CFR 1263**：「归配饰和纺织玩具，不归服装。」维持。

### F-1 数据不丢（第 1 步）

- **先写事件，再写快照**（`Store.compare` / `Store.commit`）。建事件抛异常、或 eCFR 取不到条文全文时，不写新快照，下次运行会再次看到这条变化并补报。事件 ID 是确定的，重跑不会重复。
- **出故障不推进游标**：FR、召回任一检查不通过时，`cursor_date` 和 `last_success_at` 都不动，下次健康运行从旧游标往回看。新鲜度失败时仍保留已取到的有效官方数据（只是数据旧，不是数据错）；字段契约、合理性查询、金丝雀失败或 FR 翻页超上限时整批隔离、不并入。
- **eCFR 按 CFR 部分建基线**（`state.baselined_parts`）：首跑某部分失败、或以后往配置里新加的部分，第一次取到时静默建基线，不会把每个小节都报成「新增」；有任何部分失败，这次不记成功。
- **召回指纹**加入 API 实际返回的扩围字段：Products[].Model / Description、ProductUPCs、Injuries、Distributors、RemedyOptions、ConsumerContact、SoldAtLabel。数量、型号、UPC 有变化的 P1 召回更新仍为 P1，其他更新降 P2。2024-01 至 2026-12 的 1301 条召回里 Products[].Model / Description 全部为空，ProductUPCs 有 42 条非空。
- **变更事件 ID 带快照序号和前后指纹**（`changed:content:v3:h旧~h新`）。只带前后指纹时，A→B→A→B 第二次 A→B 和第一次撞 ID，会被去重吞掉，所以加了序号。

### F-2 相关度和范围（第 2 步）

- **排除词只降关键词类命中**：R2、R4、召回关键词、召回描述、弱 CFR。重点案卷（R0）、强 CFR（R1）、清单（R6）不降。召回产品类型命中（R5_recall_type）也不降：它来自结构化字段，和 CFR 引用同类（MUSE 原文只列了 R0/R1/R6，这一条是本批的判断）。这样 drinking water、hazardous waste 可以继续当排除词（复核建议改第 4 条不再需要）。
- **召回读 Description**：标题、产品名、产品类型都没命中时才看描述，描述命中最多 B 级，也不会把玩具类型升到 A。原因：描述里常有无关词（睡衣描述里的印花名 "Santa Hats"、婴儿弹跳椅的 fabric cover、洗衣液的 bag）。
- **召回关键词**按 JAX 定案：sock/socks、underwear、swimwear/swimsuit、shirt、dress 及常用复数加入服装；bag/bags 只看召回标题和产品名（`recall_title_keywords`）；belt、tote、wallet 不加。纽扣电池词（button cell、coin battery）改为只对 FR 生效（`fr_keywords`），否则卡尺、LED 灯、派对彩带等含纽扣电池的召回都会进配饰。通用关键词对召回生效（B 级）。关键词里的空格同时匹配连字符。
- **家纺召回类型只到 B**，标题或产品名含家纺词才升 A（复核建议改第 2 条）。副作用：只靠关键词命中的床垫、地毯、哺乳枕、桑拿毯召回也升到 A。同类产品在召回里填了产品类型时原本就是 P1，所以这是把口径拉齐。
- **召回回测**（2024-01-01 至 2026-12-25 全部 1301 条召回，第 1 步代码对比第 2 步代码）：P1 28 → 59，P2 272 → 270，P3 1001 → 972。其中 P2→P1 34 条（床垫、地毯等，见上条），P3→P1 1 条（被子），P1→P2 4 条（3 条充电暖手宝、1 条被标成电热垫的纹身麻醉湿巾），P2→P3 42 条（纽扣电池类），P3→P2 70 条（只在描述里命中，有真相关的睡裙、浴袍、婴儿床围，也有椅子描述里的 upholstered 等噪音；P2 暂无出口，批 3 做周报时再评估）。
- **服装召回强词（第二轮复核必须改）**：服装加 strong_keywords（sleepwear、pajama(s)、nightgown(s)、robe(s)、bathrobe(s)、loungewear、drawstring(s)）。产品类型为空的童睡衣、浴袍、抽绳童装召回原来只靠关键词到 B，现在标题或产品名含这些词即为 A。1301 条召回回测：49 条 P2→P1，品类不变，其他不变（P1 59 → 108，P2 270 → 221）。其中 26554 标题被 CPSC 写成 "Arctic Zone Titan Pro Coolers…"，产品名和描述都是儿童睡衣，属官方标题写错，升 A 正确。
- **配饰召回强词**（JAX 2026-12-25 定案）：配饰只把 jewelry 设为强关键词。产品类型为空的儿童首饰召回（铅、镉）原来只到 B，现在为 A；配饰其他词噪音大，不动。1301 条召回回测见「第二轮复核后」一节。
- **召回描述只作兜底，与定案字面有出入（登记）**：JAX 定案写「描述字段本身仍要进相关度文本」。现在的做法是只有标题、产品名、产品类型都没命中时才读描述，描述命中最多 B 级。第二轮复核回测：和「描述总是参与」相比，1301 条召回里只有 17 条的结果不同，多数是噪音（例如睡衣描述里的印花名 "Santa Hats" 把它挂到配饰）。JAX 2026-12-25 同意保留现状，在此登记。
- **FR 分类**：「Final rule; withdrawal.」「Interim final rule; withdrawal.」「Withdrawal of interim final rule.」→ 规则撤回（`fr.rule_withdrawal`，与同案卷的 DFR 关联时记为已撤回）；含 postpone 且含 effective → 推迟生效；「confirmation of effective date」→ DFR 确认。
- **eCFR 判定**看条文和待生效链接本身：条文不变、链接被删 → `ecfr.pending_amendment_removed`（P1，提示可能撤回或推迟）；条文变且链接有增删 → 两件事都写进同一事件；条文和链接都没变 → `ecfr.version_no_text_change`（P3）。eCFR 版本记录的 `substantive` 只写进事件作参考，不作判定依据（JAX 已核：1263.3 在 2026-11-18 只加了链接，substantive 仍是 true）。版本记录校验 `removed`、日期格式和字段类型，不对就判失败隔离，不会整轮崩。
- **UFLPA 清单**：机构 DHS、标题同时含 Entity List 和 UFLPA / Uyghur 任一即命中（JAX 定案从延后拉回本批）。
- **新增 CFR 部分**（JAX 已对 eCFR 官方目录核过名称；本批 2026-12-25 再用 eCFR structure 接口核对，目录日期 2026-12-22）：16 CFR 24（Guides for Select Leather and Imitation Leather Products，挂配饰）、16 CFR 260（Guides for the Use of Environmental Marketing Claims，通用）、16 CFR 323（Made in USA Labeling，通用）、16 CFR 1241（Safety Standard for Crib Mattresses，挂家纺）、40 CFR 751（Regulation of Certain Chemical Substances and Mixtures Under Section 6 of the Toxic Substances Control Act，通用，weak：该部分管很多与纺织无关的化学品）。通用关键词加 Made in USA、Green Guides、environmental marketing claims。加进配置后 FR 会自动对这些部分各发一次查询。
- **范围收窄的理由补记**：方案写 16 CFR 1602–1640 全部。eCFR structure 接口（2026-12-22 目录）这一段有 13 个部分，配置收了其中 9 个产品标准（1610、1611、1615、1616、1630、1631、1632、1633、1640），没收 1602（Statements of Policy or Interpretation）、1605（Investigations, Inspections and Inquiries Pursuant to the Flammable Fabrics Act）、1608（General Rules and Regulations Under the Flammable Fabrics Act）、1609（Text of the Flammable Fabrics Act of 1953 … Prior to 1967 Amendment）这类程序性和历史文本部分。判断是它们的修订很少改变产品要求；以后如有需要可以按 weak 补进来。方案写 16 CFR 1500 适用全部品类；配置只挂配饰和纺织玩具。判断是 1500（Hazardous Substances and Articles: Administration and Enforcement Regulations）里与本范围相关的主要是尖点、利边、小部件等儿童用品条款，服装和家纺的核心要求在易燃性标准里；婴童服装的小部件已由 16 CFR 1501 挂到服装。
- **案卷号写法**：「CPSC Docket No. 27-1」这类旧写法没有统一的规范形式，原样保留（复核建议改第 8 条的后半部分）。

### F-3 issue 发布（第 3 步）

- **eCFR 事件转投 FR issue 时用目标 marker**。目标记录还没有 issue 时的二选一，本批选择按级别分：P1 跟进事件用目标记录的 marker 新建 issue；P2 跟进事件（例如 eCFR 确认已报过的规则）不建 issue，等目标记录的主事件建好后再评论。
- **评论去重**：issue 正文和每条评论都带 `<!-- event: ... -->` 标记，发之前回查 issue 本身；`data/outbox/published.jsonl` 只作缓存，丢了也不会重复发。
- **单条失败不堵队列**：健康 issue 先处理、独立于事件；事件逐条 try/except，失败的记日志、不记为已发，下次重试。正文截断到 GitHub 上限（65536 字符）内，marker 保留；标题 256 字以内并优先保留日期。
- **提醒事件 ID 带日期值**（`reminder:effective:2027-03-15:T-30`）；publish 时重算剩余天数，日期已过或已不在当前日历里的提醒跳过。
- **补历史和 14 天窗口**：FR 记录有任意未来关键日期（不限 90 天）或撤回截止已过待确认，就算「还有日期」，这类记录的 P1 补历史事件照样开 issue，也不受 14 天发布窗口限制。已关闭的 issue 收到 P1 评论会重开。
- publish 和 calendar 命令都现场重建日历并补提醒事件，不读可能过期的 `calendar/upcoming.json`。

### F-4 运维（第 4 步）

- **整轮时限**：`run` 默认 20 分钟（`--budget-seconds`），到时不再发请求，每个来源照样写健康记录，工作流 30 分钟上限之前就能收尾。
- **HTTP**：429 按 Retry-After 等待（上限 120 秒）加抖动；断流、解压错误纳入重试并记入调用日志；收到 HTML 页（验证页或错误页）判失败，不当条文比对。
- **看门狗**：`python -m monitor watchdog` + `.github/workflows/watchdog.yml`，每天一次。超过 36 小时没有任何运行，或某来源超过 `watchdog_hours`（FR、召回 36 小时，eCFR 48 小时）没成功，就开或评论健康 issue，工作流以失败结束。看门狗不关 issue。复核建议过让看门狗调接口重新启用 monitor 工作流来保活，本批没做：那会推翻人为的停用，而且全仓库定时任务被停用时看门狗自己也停了。
- issue 预览上传为 Actions 产物（保留 30 天），ISSUES_ENABLED 没开时也能看到「本来会开的 issue」（复核建议改第 6 条）。
- 数据推送重试：冲突时以本次运行生成的文件为准（`git pull --rebase -X theirs`），仍失败就放弃这次 rebase，最后一次 pull 之后再推一次，最终失败则工作流失败。

### F-5 60 天无活动停用（未验证）

- 官方原文只有一句（JAX 2026-12-25 下载核对 https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows ）：「In a public repository, scheduled workflows are automatically disabled when no repository activity has occurred in 60 days.」全页没有定义 repository activity，也没说 GITHUB_TOKEN 的机器人提交算不算。**查不到官方口径，不假设每天的数据提交能保活。**
- 仓库内的看门狗管不了这种情况：全仓库定时工作流被停用时，看门狗也一起停用。
- **仓库外的兜底，二选一，本批选择：靠仓库主人每月看一次。** 每月第一天打开仓库首页看 `data/health/last_run.json` 的提交时间（或 Actions 页），超过两天没有新提交就去 Actions 页把 monitor 和 watchdog 工作流点 Enable。GitHub 停用时会不会发邮件，上面那页没有写，不作依据。没选「外部定时触发 workflow_dispatch」，因为那要在仓库外再放一个带写权限的 token 和定时器，多一处要维护的东西。
- 验证办法：上线后满 60 天时看 Actions 页 monitor 工作流是否仍为启用状态；如果被停用，说明机器人提交不算活动，届时再评估外部触发方案。

### 延后项（登记：理由、今天的实测影响、必须补上的触发条件）

| # | 延后的内容 | 理由 | 今天的实测影响 | 出现什么情况必须补上 |
|---|---|---|---|---|
| L1 ✅ | FR 首跑补抓发布早于 90 天、生效日或意见截止在未来的长合规期规则（MUSE 2.5） | 已知缺口：这类规则首跑抓不到。FR API 能用的条件是 `conditions[effective_date][gte]` 和 `conditions[comment_date][gte]`（JAX 实测；`comments_close_date` 返回 400） | 五个机构「发布早于 2026-09-26、生效晚于 2026-12-26」实测范围内 0 条 | 批 2 用这两个条件补上；在此之前往配置里新加 CFR 部分或机构时必须先补（新查询只往回看 overlap_days = 3 天，比首跑更窄）。**已完成：2026-12-25，提交 ba50b79，见「批 2」一节** |
| L2 | 撤回、确认与原规则的第二关联键（原文引用的 FR 页码或文件号，MUSE 2.6 后半） | FR API 没有结构化字段，要解析正文 | CPSC 2019 年以来 100 份规则类文件里唯一一份 DFR 撤回（2026-19065）按案卷关联正确 | 出现没有案卷号、或案卷号与原规则不同的撤回或确认文件；或范围内出现没有 docket_ids 的 DFR |
| L3 | 字段契约补盲：空列表、空字典、纯空白算缺字段；召回金丝雀加核 Products[].Type 与 LastPublishDate 格式（MUSE 2.4 其余部分） | 本批只给 FR 金丝雀加核意见截止日、案卷号、机构 slug，eCFR 版本记录加类型校验 | 实测没有出现这类字段为空的记录 | 任何来源第一次出现字段契约失败、改版，或召回 API 返回格式变化 |
| L4 | FR 翻页 count/total_pages 与实际条数一致性校验（MUSE 2.2 d） | 翻页超上限已判失败隔离；条数不一致目前没有风险证据 | 0 | 任一查询结果数超过 per_page × max_pages 的一半，或 FR API 翻页方式变化 |
| L5 ✅ | 规则撤回或生效后自动关闭 issue（方案 5.1，MUSE 3.5） | 本批不实现，issue 需手动关闭（README 已注明）；P1 状态变化评论会重开已关闭的 issue | 首跑只开 1 个 issue | 2027-02-13 前（1263 DFR 生效日）必须补上，或开着的监测 issue 超过 10 个时。**已完成：2026-12-25，提交 bbed43b，见「批 2」一节** |
| L6 | schema 收紧：event_type 枚举、additionalProperties、嵌套 required、日期值真实校验（MUSE 5.2） | 放到批 3 对外导出时做；本批先让 eCFR 和提醒事件也过 schema 测试 | 现有事件都通过现行 schema | 批 3 开始对外导出 `export/` 文件之前 |
| L7 | 召回产品类型在线真值核对（MUSE 5.1 的在线部分） | 要拉一段召回数据比对，check-config 会变慢 | 配置里的类型取自 2024-12 至 2026-12 召回数据实际出现的值 | 修改 `recall_product_types` 时，或批 3 |

### 没有照做的地方（逐条）

- MUSE 1.2 召回描述里加 bags、belt、tote、wallet，以及描述命中可到 A 级：按 JAX 定案收窄，理由见 F-2。
- MUSE 2.3「substantive 纳入判定」：按 JAX 定案只作参考。
- MUSE 2.5 的 `comments_close_date` 参数：不存在，见 L1。
- 复核建议改第 1 条里的「看门狗调接口重新启用工作流」：没做，理由见 F-4。
- 复核建议改第 4 条（删掉 drinking water、hazardous waste 排除词）：F-2 修好排除词口径后不再需要。

## 第二轮复核后（2026-12-25）

- 服装强关键词（复核必须改）和配饰 jewelry 强关键词（JAX 定案）合计：1301 条召回里 54 条 P2→P1（服装 49、配饰 5：25424、25197、25082、24366、24151），品类和其他分级都没变。第一批修复前后到现在：P1 28 → 113，P2 272 → 216，P3 1001 → 972。
- 首跑结果不变：只开 1 个 issue（16 CFR 1263）。
- README 上线顺序加了「设好变量后手动 Run workflow 一次」，大小写说明改为「统一写小写 true」。

## 批 2（2026-12-25）：FR 补抓和自动关闭 issue

依据：JAX 2026-12-25 04:43Z 批 2 需求原话。两步各一个提交，在分支 `claude/project-thread-vytbuf` 上，基于 main 9e64d34。

### 第 1 步：FR 补抓长合规期规则（L1，提交 ba50b79）

- **查询**：对现有每条 FR 查询（5 条机构查询 + 每个 CFR 部分 + 每个重点案卷，现为 48 条）再各发两次补抓查询：`conditions[effective_date][gte]=今天` 和 `conditions[comment_date][gte]=今天`，不带发布日条件，其余范围条件和常规查询完全一样，不做无界全量拉取。两个参数 2026-12-25 实测可用；`comments_close_date` 返回 400（`{"errors":{"comments_close_date":"is not a valid field"}}`），check-config 会拒绝它。条件列表写在 `scope/sources.toml` 的 `horizon_conditions`。
- **每条查询只补抓一次**：`data/state/federal_register.json` 的 `horizon_done` 记下已补抓的（查询 id、条件、查询范围哈希）。首跑全部补抓；以后往配置里新加查询、CFR 部分、重点案卷，或改了某条查询的机构或检索词，只补抓那一条。**整轮通过才记为已补抓**，失败的下次重跑。
- **批 1 的防线照样生效**：补抓查询用同一个翻页函数，超过翻页上限判失败、整批隔离、不并入；任何一项检查不通过，游标、`last_success_at`、`horizon_done` 都不前进；查询抛错时整轮失败（和常规查询一样），健康记录照写。
- **去重和分级**：补抓到的文件和常规查询的结果合并去重，走同一套相关度、快照和事件流程；已入库的记录没有变化就不产生事件、不重复开 issue。**只被补抓查询找到的新记录按补历史处理**（`backfill = true`）：有任意未来关键日期（不限 90 天）的 P1 开 issue，没有未来日期的不补开（F-3 口径）。
- **为什么不每次都跑**：每次都跑要多发 96 个请求（一天两次）。规则发布后日期一般不会再往后移；真被推迟、意见期重开时 FR 会另发新文件，新文件在常规窗口里就能抓到；已入库记录的日期变化由原有的「仍有未来日期的记录逐条刷新」接住。
- **真实数据预览（2026-12-25，用 main 9e64d34 的 data/ 跑分支代码，没开 issue）**：96 条补抓查询全部成功，共返回 18 份文件（其中 17 份这次只有补抓查询找到），发布日最早 2026-10-30，都在首跑 90 天窗口（2026-09-26 起）里、已经入库；发布早于窗口的 0 份。补抓新发现 0 条，其中 P1 0 条；合并后首跑预计新开 issue 0 个，预计自动关闭 0 个。

### 复核必须改：撤回只认原文明确引用的那份规则（提交 13988ee）

- **问题**（独立复核 2026-12-25）：批 1 的 `link_dfr_actions` 只按「同案卷 + 发布更晚」把撤回、确认文件关联到 DFR。CPSC 一个案卷会用很多年，同案卷后一份 DFR 被撤回时，前一份也会被判成已撤回：状态错、日历条目被删、issue 被自动关闭。
- **改法**：撤回或确认文件的 dates 或 abstract 引用了这份 DFR（FR 卷页落在它的页码范围内，例如「91 FR 45992」，或文件号）才算关联到它（cited）。同案卷撤回文件一份 DFR 都没引用、且发布在该 DFR 生效日之前的，记为 unconfirmed：状态「同案卷有撤回文件但未引用本 DFR，待人工核对」，不算撤回、不自动关、日历照留，并发一条 P1 状态事件（事件 ID 带 `-unconfirmed`）请人工核对。引用了别的 DFR 的撤回文件不会再挂到同案卷其他 DFR 上。没引用的确认文件不关联（不改状态）。
- 状态、日历、自动关闭、eCFR 生效检查用的都是同一个关联结果，所以三处一致。真实一对 2026-14822 / 2026-19065 的 dates 原文写了「(91 FR 45992)」，照常关联和关闭。
- JAX 2026-12-25 05:06Z 定案：「只认撤回文件明确引用的那一份规则，找不到引用不自动关、留人工；日历删除同样只认明确引用。」

### 第 2 步：撤回或生效后自动关闭 issue（L5，提交 bbed43b）

- **范围**：只处理带 `<!-- record: fr:… -->` 监测 marker、当前开着的 FR 规则 issue。健康 issue、人工开的 issue（没有 record marker）、召回 issue、只跟踪 eCFR 条文的 issue 都不自动关。
- **撤回**：引用了这份 DFR 的撤回文件已发布（状态为「已撤回」，关联规则见下文「复核必须改」）→ 先评论写明撤回文件号、action 原文、发布日、FR 引用和链接，再关闭。
- **生效**：终版、临时终版、DFR、DFR 确认这四类文件，今天已晚于生效日，并且没有待确认事项，才关闭。「待确认事项」是指以下任一项：
  1. 其他关键日期（意见截止、DFR 撤回截止、IBR 批准日）还在今天或以后；
  2. 同案卷在其后发布了推迟生效、规则撤回、DFR 撤回、意见期变更或更正文件，或原文件自己的 `corrections` / `correction_of` 字段不为空（原记录里的生效日已不可信；更正可能改了生效日，FR 接口不会回写原文件）。更正一项是独立复核建议一，**JAX 2026-12-25 05:06Z 定案采纳**；
  2a. dates 原文里写着今天或以后的日期（合规日、申报期等），或者原文读不确定：有相对日期（如「18 months after」）、有没构成完整日期的月份或年份、有无法解析的日期写法。独立复核建议二，**JAX 2026-12-25 05:06Z 定案采纳**（原话：「解析不确定的也按不关处理」）。月份按大写匹配，避免把动词 may 当成五月；
  3. 出现过 eCFR「生效日已到但条文未变」或「待生效修订链接被删」提醒；
  4. 规则涉及的 CFR 部分在 eCFR 监测范围内，但 eCFR 上还没有生效日当天的新版本（eCFR 没跟上，或条文没变）。不在 eCFR 范围内的部分只按日期判断，评论里写明。
  关闭前的评论写明生效日和出处（FR 文件号的 `effective_on`、FR 引用、链接）以及上面几项的核对结果。
- **顺序**：先发本轮所有事件（例如撤回的状态变化评论），再判断关闭；本轮某条记录的跟进发失败或在等 issue，这条记录下轮再判。
- **重开**：已关闭 issue 收到 P1 跟进自动重开（批 1 行为不变）。**自动关过、后来又被重开的 issue 不再自动关闭**，留给人工；否则 P1 跟进刚重开，下一轮又会被同样的日期条件关掉。这一条是写作方加的，**JAX 2026-12-25 05:04Z 批准**（原话：「自动关后被 P1 重开的 issue 不再自动关，批准，登记进 decisions」）。
- **撤回通知自己的 issue 随原规则一起关（JAX 2026-12-25 05:04Z 定案）**：原规则因撤回被自动关闭时，引用了它的撤回通知（批 1 起会单独开一个 issue）在同一轮里一起关闭；两条关闭评论互相写出对方的 issue 号。撤回通知只在它撤回的、有 issue 的原规则都已关闭时才关；原规则 issue 留着（例如自动关过又被重开），撤回通知也留着。关联不上原规则的撤回（延后项 L2）维持人工关。
- **记录和预览**：关闭写进 `data/outbox/closed.jsonl`；`ISSUES_ENABLED` 没开时，预览目录多出 `close-<记录>.md`，列出本来会关的 issue 和关闭评论。`published.jsonl` 新写的行加了 `record_id`。
- **#1（16 CFR 1263 DFR）**：生效日 2027-02-13 未到，现在不关。按上面的规则，它会在 2027-02-14 以后、eCFR 第 16 编 1263 部分出现 2027-02-13 版本的那次运行里关闭；如果 eCFR 一直没有这个版本，会照批 1 开出「生效日已到但条文未变」P1 提醒，issue 留着给人工看。
- **没做的**：非 DFR 规则（终版、临时终版）的撤回目前关联不上原规则（属延后项 L2），所以这类撤回不会触发自动关闭；同案卷出现撤回文件时按第 2 项留给人工。

### 召回错误行和重试（JAX 2026-12-25 05:14Z、05:18Z 定）

- **问题**：召回健康检查在本开发环境预览时两次误报。复核方查明原因：saferproducts.gov 偶尔返回 HTTP 200，内容只有一行错误记录（RecallID 0，Title「Error retrieving Recalls: The underlying provider failed on Open.」，LastPublishDate 为空），连调 27 次碰到 3 次；本线程 2026-12-25 也取到了一次，原样存为 `tests/fixtures/recall/error-row-2026-12-25.json`。HTTP 是 200，原有的 HTTP 重试接不住：合理性查询碰上时新鲜度判失败、开健康 issue；业务查询碰上时会被判成字段契约失败、整批隔离。
- **改法**：
  1. 三个召回请求（业务查询、合理性查询、金丝雀）都识别错误行：任一行 RecallID 为 0，或 Title 以「Error retrieving Recalls」开头。
  2. 碰到错误行，或合理性查询不通过（0 条、少于 `sanity_min_count` = 5 条、最新发布日超过 `freshness_days`），最多重试 3 次，依次等 2、5、10 秒（`retry_delays_seconds`）；4 次都不行才判失败。每次不通过都记进健康记录的 warnings，`sanity.attempts` 记尝试次数。
  3. 失败信息写明「接口返回错误行」和共试几次。业务查询 4 次都是错误行时：本次不并入、不推进游标，**不当字段契约失败、不隔离**（隔离只用于数据看起来有错的情况）。
  4. 「少于 5 条」是新加的判定（30 天实测 46 条）；新鲜度失败照旧保留已取到的数据、不推进游标。
- 重试次数和间隔是 JAX 05:18Z 定的（原话：「重试定为最多 3 次，间隔递增（2/5/10 秒）」）；a38e801 里的第一版是「重试 1 次、隔 5 秒」，已由本节取代。

## 批 3a（2026-12-25）：静态看板

方案见 `/mnt/project-files/us-reg-monitor/dashboard-plan.md`（基于 main 05e07fe）。JAX 2026-12-25 07:38Z 整包批准，7 个待定问题全按推荐，另加两处修正（原话摘录）。08:09Z 上线定案：expect_live 打开（复核必须改）；pages 权限收窄（G12）和页面预先隐藏（G13）上线前做；G3 按写作方算法；G2、G11 保留。

- 「首页『P1 未结』数据里没有 issue 开关状态，须写清口径（如状态未关闭且有未来关键日期的 P1），不得呈现为 issue 未结数。」
- 「开启 Pages 由仓库主人在合并前手动完成（Settings → Pages → Source 选 GitHub Actions）；合并后手动跑一次 pages 工作流验证部署。」

分支上五步，每步一个提交：①健康记录补结构化重试次数；②看板数据模型 `monitor/site/model.py`；③渲染 `monitor/site/render.py` + `assets/`；④`pages.yml` 和文档；⑤看门狗读线上 `build.json`。不改事件格式、不改分级规则。

### 和方案不一致或方案没写细的地方

| # | 方案写的 | 实际做的 | 原因 |
|---|---|---|---|
| G1 | 首页「P1 未结」 | 改名「P1 待跟进」，页面上写明口径：最高级别为 P1 的 FR 记录，当前状态不是「已撤回」「已生效」，且至少有一个今天或以后的关键日期（生效日、意见截止、DFR 撤回截止、引用标准批准日）；并写明不是 issue 开着的数量 | JAX 修正一。召回和清单类 P1 没有未来日期，不计入 |
| G2（JAX 08:09Z 定案保留） | 召回不显示 `consumer_contact` | 另外把补救、危害、描述原文里的邮箱和电话换成「（联系方式见 CPSC 原文）」 | 2026-12-25 数据里补救原文也写了企业邮箱（例如「Consumers will be asked to email …」），只去掉字段达不到「不显示企业联系方式」的本意。要原样显示就删 `redact_contacts` 一处 |
| G3（JAX 08:09Z 定案） | 「召回日早于一年的标旧召回重新发布」 | 召回日比该召回的发布日（LastPublishDate）早 365 天以上才标 | 和「重新发布」的意思一致，也不随看板构建日期变化 |
| G4 | CFR 条文页列「名称（eCFR）」 | 部分名称不列，给 eCFR 原文链接；小节名称照列 | 本地数据只有小节名称（`data/records/ecfr/`），构建不联网，取不到部分名称 |
| G5 | 「近 7 天重试次数」 | 重试次数 = HTTP 重试（`http_retries`）+ 召回三个请求多试的次数（`query_attempts`）；批 3a 之前的运行没有这两个字段，显示「未记录」 | 方案第 5 节第 1 步 |
| G6 | 页面时间 | 统一显示新加坡时间（UTC+8），「每天重试次数」也按新加坡日期分天 | 方案线框写的是新加坡时间 |
| G7 | 事件的「当前状态」 | FR 记录按参考时间（最近一次运行）用 `status.fr_status` 重新算，不用事件写入时的旧状态；召回、eCFR 用事件自带状态 | 事件里的状态是写入那一刻的，DFR 撤回截止过后会过时 |
| G8 | 输出转义 | HTML 全部转义；JSON 里的 `<` `>` `&` 也写成 `\u` 转义；每页带 Content-Security-Policy（只允许本站资源，禁止任何网络请求） | 多一道保险，确保页面不发外部请求 |
| G9 | 健康页「健康 issue 链接」 | 链接到本仓库带 health 标签的 issue 列表（白名单里只放这一个带查询的 GitHub 地址） | 健康 issue 编号不在数据里 |
| G11（JAX 08:09Z 定案保留） | 「看板落后数据超过 24 小时开健康 issue」 | 开一个单独的看板健康 issue（标记 `<!-- dashboard -->`，标签 monitor + health），看门狗自己开、评论、重开，看板追上后自己评论并关闭。落后 = 仓库 `data/health/last_run.json` 的 `run_at` 减线上 `build.json` 的 `data_as_of`。404：`[dashboard].expect_live = true`（本批设定，复核必须改：上线后 Pages 被关或部署被删也要告警）时算问题，false 时只记警告；其他取不到（网络错误、5xx、不是 JSON、没有 data_as_of）算问题。网址和阈值放在 `scope/sources.toml` 的 `[dashboard]` | monitor 会在所有来源都健康时关掉它自己的健康 issue，并评论「所有来源都恢复」，看板问题如果共用那个 issue，会被它误关 |
| G12（JAX 08:09Z 定案，复核建议） | pages 工作流权限 contents read / pages write / id-token write 放在顶层 | 顶层和构建只有 `contents: read`；`pages: write`、`id-token: write` 只给发布那一步（deploy job）。去掉了 `configure-pages`（它要读 Pages 设置，只读构建用不上） | 最小权限：构建跑的是仓库代码，不该拿到发布权限 |
| G13（JAX 08:09Z 定案，复核建议） | 「不开 JS 也能看全」 | 生成页面时就按默认筛选把行藏好：事件页藏不相关的，召回页藏不相关的和旧召回重新发布；计数也预先算好。脚本只管切换。没开 JS 时只能看默认视图 | 本地预览和线上默认看到的一样，不会先闪出全部再收起 |
| G10 | pages 工作流步骤 | 构建前先跑一遍看板测试，构建时 `--check` 自检；CI 也加了一步构建自检（不发布） | 方案第 2.2 节「构建自检」 |

### 第 1 步：重试次数字段

- `monitor/http.py`：`HttpClient.retries_done` 每次运行累计重试次数（429/5xx、断流、解压错误、HTML 验证页），运行记录写 `http_retries`。
- `monitor/adapters/cpsc_recall.py`：业务查询、合理性查询、金丝雀各记尝试次数，运行记录写 `query_attempts`（`sanity.attempts` 照旧保留）。
- `monitor/adapters/base.py`：`retries_of(row)` 旧记录返回 None（看板显示「未记录」）。

### 第 5 步：看门狗读线上 build.json

- `monitor/watchdog.py`：`dashboard_state` 读线上 `build.json`、算落后小时数；`publish_dashboard` 管看板健康 issue（见 G11）。`python -m monitor watchdog` 两项检查都做，任一有问题就以失败结束；`--skip-dashboard` 可跳过看板检查。

## 召回移出本仓库（2026-12-25，JAX 定案）

- **定案**：JAX 2026-12-25 08:27Z 指出「召回 和 CPSC召回看板 也有点重叠严重了」，08:28Z 定「召回全部去掉」。召回的提醒和统计都交给另一个项目「CPSC 召回看板」，本仓库只管法规变化。
- **去掉的**：召回适配器 `monitor/adapters/cpsc_recall.py`；`run` 的 recall 来源（默认改为 `fr,ecfr`，写 recall 直接报错并说明原因）；`monitor.yml` 里的召回（定时 `17 0,12` 只跑 FR，手动默认 `fr,ecfr`）；召回相关度规则 R5（`score_recall`）；`scope/categories.toml` 的召回专用键（`recall_product_types`、`recall_type_tier`、`strong_keywords`、`recall_title_keywords`，写回来按未知键报错）；`scope/sources.toml` 的 `[cpsc_recall]`（含合理性查询、`sanity_min_count`、重试间隔 `retry_delays_seconds`、金丝雀 27147）；召回 issue 标题、正文和 `src:cpsc-recall`、`type:recall` 标签；运行记录的 `query_attempts`；看门狗对召回新鲜度的检查；看板的召回页、导航里的「召回」、召回事件类型分组、「旧召回重新发布」、召回联系方式脱敏、健康页的召回来源、关注范围页的召回配置；链接白名单里的 saferproducts.gov（cpsc.gov 留着，是 CPSC 官网）。对应测试和 `tests/fixtures/recall/` 一起删。
- **留下没动的，以及原因**：
  - 排除词 clothing storage、dresser(s) 当初为衣柜类家具召回加，也作用在 FR 上（例如 CPSC 衣柜规则标题命中 clothing 时降一级）。删掉会改 FR 判级，所以留着。
  - 事件的 `dates` 里每个键都有（不用的是 null），`recall` 键留在 `events.DATE_FIELDS` 里，否则 FR、eCFR 事件少一个键。
  - `schema/event.schema.json` 的 `record_id` 原先为历史数据留着 `cpsc-recall:` 前缀；召回数据删除后 JAX 2026-12-25 08:53Z 定案一起去掉，现在只允许 `fr:`、`ecfr:`，误写的召回事件会被 schema 拦下（`tests/test_schema.py` 有用例）。
  - 看板自检照旧查 `consumer_contact`，另加一条：出现召回页（`recalls.html`、`r/cpsc-recall*`）就报错。
- **FR、eCFR 不变**：用 `tests/fixtures` 的官方原始响应在 main 3a50f32 和本分支各跑一遍 FR + eCFR + 日历提醒，事件、issue 标题、标签、正文、日历逐字相同。唯一可见的差别：命中排除词的事件，相关度说明里 X1 那句从「（案卷、强 CFR、清单、召回产品类型不降）」改成「（案卷、强 CFR、清单不降）」；级别、命中规则、指纹、事件 ID 都不变。现有 `data/` 里 7 条 FR 事件存的是旧说法，数据不改写，看板显示时换成新说法（`site/model.py` 的 `OLD_WORDING`），所以看板上一个「召回」字都没有。
- **`data/` 里的召回历史**：程序不再读取。`monitor/store.py` 的 `RETIRED_SOURCES = {"cpsc_recall"}`：读事件时跳过这个来源的行（进不了 issue、日历、看板，也不算进事件去重），健康汇总不算它（一条旧的召回失败记录不会开健康 issue，也不会让已开的健康 issue 关不掉），下一次运行写 `latest.json` 时把它的条目去掉。看板读运行记录时也只读 FR、eCFR。JAX 2026-12-25 08:46Z 定「直接删除，保留 101 的纯粹性」：`data/records/cpsc_recall/`（96 个文件）、`data/state/cpsc_recall.json` 删掉，`data/events/2026-12.jsonl` 删 96 行召回事件（151 → 55）、`data/health/runs-2026-12.jsonl` 删 2 行（6 → 4），其余行逐字节不变；`latest.json` 去掉召回条目；`last_run.json` 不改（记的是那次运行实际跑过的来源，下次运行整份重写）。git 历史里还在。`RETIRED_SOURCES` 留作防线，删后看板构建结果和删前逐字节相同。
- **作废的延后项**：L3 里「召回金丝雀加核 Products[].Type 与 LastPublishDate 格式」一半、L7（召回产品类型在线核对）随召回一起作废；G2、G3、G5 里关于召回的部分、G13 里「召回页藏旧召回」作废。
- **测试**（加 schema 拦召回事件 1 个后共 182 个）：删 38 个只测召回的用例（`tests/test_recall_sanity_retry.py` 9 个，`test_relevance_scope.py` 11 个，`test_data_safety.py` 5 个，`test_health.py` 4 个，`test_retry_counts.py` 3 个，`test_site_model.py` 3 个，`test_site_render.py` 2 个，`test_units.py` 1 个）；召回当载体的通用用例（一条坏事件不堵队列、14 天发布窗口、schema、看板 fixture、排除词降级）改用 FR、eCFR 数据；加 18 个：`tests/test_recall_removed.py` 11 个（来源已移除、recall 报错、召回历史进不了 issue 和日历、旧召回健康记录不误开不卡住、看门狗不查召回、配置写回召回键报错），看板和重试计数测试里补的 7 个（召回历史不上看板、没有召回页、自检认出召回页、只看相关默认值、旧说法换新说法、重试只算 HTTP）。

## 101 手册地基（2026-12-25，JAX 定案）

- **定案**：看板是一个整体两部分，101 手册讲「应该遵守什么」，监测讲「什么变了」，同仓库一起构建（JAX 08:35Z、08:36Z）；监测只标记不改写（08:37Z）；本批五项地基（09:08Z）：骨架数据以结构化文件进仓库作唯一数据源、数据校验进 CI、页面地基、监测标记数据层、cpsc-cases 联动键预留。骨架三处判断按研究方推荐：监测状态保留「来源已接，只缺配置」一档；HT-08、AC-06 两个子品类保留；加州单州法规不进矩阵、单列加州清单。「材」= 含某种材料、部件或化学物质时才适用（JAX 定案），「推」只管落入通用定义。
- **数据来源版本**：骨架冻结版 `handbook-101-v1`（复核方确认无必须改后冻结），导入前 `sha256sum -c handbook-101-v1.sha256` 通过，五个数据文件的 sha256 记在 `handbook/sources.toml`。以后更新走同样流程。
- **格式**：`handbook/` 下 TOML（品类树、来源）、JSON（法规清单、加州清单、标记确认）、CSV（矩阵、材料触发，便于逐格对比）；`schema/handbook.schema.json`。强度存英文代码，页面显示中文。工具 `tools/import_handbook.py` 只做结构转换，不认识的强度、记号或列一律停下。
- **「待」和「材」怎么处理**：都不是第五档强度。「待」= 本批没读到决定性原文，页面单列「待核实（强度未定）」，绝不显示或计为不适用，校验要求写明缺什么原文；「材」单列，不并入推定。
- **监测编号**：保留研究原文，另按确定规则解析成结构（U.S.C.、CFR 部分 / 节、案卷号、FR 文件号、FR 清单、公法、文字），校验两者一致；州法规等没有机器格式的保留为文字。
- **监测状态与监测配置一致**（本批新加的检查）：「已在监测」至少一个编号在 `scope/categories.toml` 里，另两档一个都没有，监测配置的每个 CFR 部分都对应一部「已在监测」法规，（弱匹配）标注与配置的宽口径一致。试跑时它查出了骨架的两处问题（C-1112 漏标弱匹配、材料触发引用了清单外的 X-CITES），研究方已在 v1 改掉。
- **标记规则**（确定性，写在 `monitor/handbook/flags.py` 和 `handbook/README.md`）：按编号落卡，不按文字；拟议 / 终版待生效 / 已生效三档；通知、会议、征求意见公告、清单更新、意见期变更、撤回、已撤回 DFR、eCFR 无条文变化不标记，列为卡上「相关监测动态」并写原因。
  - 只经宽口径 CFR 部分（19 CFR 12/102/134、16 CFR 1112、40 CFR 751）命中的规则不自动标记，列为相关动态：这些部分管很多与卡片无关的内容（例：40 CFR 751 的 TCE 规则会落到 decaBDE/PIP 卡）。这是本批的判断，复核时请看。
  - 写着某一节的编号（40 CFR 721.10536）只匹配 eCFR 里同一节，FR 只给到部分号，不按部分匹配。
  - 标记的日期取 FR 记录的最新快照（事件保留首次发现时的日期，生效日改了会不一致）。
  - 清除：`handbook/flag-acks.json` 按（卡、记录、档）确认；记录升档时标记以新档重现。
  - 现有数据：落 1 张卡（C-1263「已发布，2027-02-13 生效，待更新」，按 16 CFR 1263 和案卷 CPSC-2023-0004）；UFLPA 清单更新落 L-UFLPA 为相关动态。
- **深度手册**：只链到两个仓库首页（github.com/SAPPORORONIN/…，2026-12-25 用 git ls-remote 确认存在）；GitHub Pages 网址这台机器打不开，没有核对；逐章对链原定第二步做，JAX 2026-12-25 改为暂不对链（见下文第二步 A 批）。
- **页面**：118 页并入看板，导航加「101 手册」，记录页写落到哪张卡，CFR 页加「101 法规卡」列。默认视图都是「全部」，没有需要预先藏起的行。
- **复核后修改（2026-12-25）**：必须改 1 条：图例「推」的定义去掉「含某种材料时」，改为「条文没点名，落入通用定义，或只在作某种声明时适用」（与 JAX 09:24Z 定案和骨架第 3 节一致），handbook/README.md 同步，加测试防回退；建议改 1 条：「材」格也必须写依据（校验规则）。CLAUDE.md 措辞、HT-08/AC-06 说明两项等 JAX 定，未动。
- **数据第二版（JAX 09:50Z 定案：上线前导入）**：冻结版 `handbook-101-v2`（sha256 校验通过，记在 `handbook/sources.toml`）。和 v1 比：2,212 格强度和记号一格不变（明 161、推 317、兜 140、材 477、— 1,108、待 9）；依据改 26 格（S-PFAS 24 格补加州 AB 1817 等；S-HM 的 AC-02、AC-05 补伊利诺伊 430 ILCS 140）；registry 改 C-1632 证据、S-PFAS 证据和成员州（加 AB 2515）、S-HM 证据；加州清单改 CA-06、07、08、10、17、19、21 七行（多数按 JAX 下载的 leginfo 打印件和 DTSC 两份 PDF 补核，CA-10 改为进群 S-PFAS）；品类树 HT-08、AC-06 去掉「边界子品类，请定是否保留」。下载件本身不进仓库。
- **测试**：首交加 49 个（`test_handbook_data.py` 6、`test_handbook_validate.py` 19、`test_handbook_flags.py` 12、`test_handbook_site.py` 11、`test_workflows.py` 1）；复核后修改加 2 个（「推」图例定义防回退、「材」格必须写依据），共 51 个。

## 101 第二步 A 批：横切层和四类目共用法规填卡（2026-12-25，JAX 定案）

- **定案**：JAX 2026-12-25 10:04Z 确认 101 地基上线，第二步分批填卡：卡片正文含适用品类与边界条件、核心义务、检测认证标签要点、现行状态（与监测标记联动）、官方链接、来源登记；深度只到 101；与深度手册对链先不做，卡上不预留外链位；先填横切层和四类目共用法规。10:06Z 批准 CLAUDE.md 第 2 节改为「儿童睡衣、潮玩已有深度手册；101 自成完整，暂不对链，卡上不预留外链位，以后要对链另行提案」（本批单独提交）。sources.toml 注释、法规卡上「逐章对链在第二步」的说明同步改写；JAX 10:33Z 定案法规卡上「深度手册」那行仓库首页链接也去掉：页面不再显示，看板链接白名单不再收深度手册网址；`sources.toml` 只留名称登记，供校验核对 registry.json 的 deep_handbook 字段和矩阵依据里的「→X手册」写法（这两处是骨架冻结版数据，不改）。
- **格式**：每部法规一个 `handbook/cards/<法规ID>.toml`，字段见 `handbook/README.md`「卡片正文」一节，schema 在 `schema/handbook.schema.json`（`card*`）。适用范围按强度分条，和矩阵逐格比对；不改矩阵强度。拟议、待生效的变化单列 `pending`，页面标「不是现行要求」。查不到的写进 `not_found`（什么查不到、需要什么原文）。来源种类决定证据强度：条文原文、FR 原文、法院判决为强，机构官网为中。
- **校验**（`check-handbook` 第 11 项，CI 每次推送都跑）：见 README。另加 schema 的 `maxLength`（每条 ≤400 字，101 只写要点）。
- **范围**：横切层 26 部里，22 部联邦法规填了；4 个州层群（S-P65、S-PFAS、S-CHEM、S-PKG）没填，原因是这台机器读不到州议会和州机构网站（oehha.ca.gov、leginfo、各州 legislature、ecology.wa.gov、revisor.mn.gov 等代理拦截），只靠仓库主人下载的 CA、VT、NH、IL 几份文件写不完整一个多州群。「四类目共用」按矩阵判定为：横切层以外、在四个类目里都至少有一格明文、推定或兜底适用的法规，只有 L-FFA、C-1500 两部。另有 10 部材料层法规（L-REESE、C-1263、L-WPLA、T-300、L-1308、T-312、E-721、E-751、E-152、X-FCC15）四个类目都有格子，但都只是「材」，JAX 10:33Z 定案排到后面的材料层批次，本批不填。州层 4 群没填、查不到 31 处，JAX 认可口径，不硬写。
- **措辞**：卡片里不用「召回」二字（JAX 08:28Z 定案召回移出本仓库，看板自检要求全站没有这个词）；法条里的 corrective action / recall 一律写「纠正行动」及其通知。
- **取得方式**：eCFR 接口（2026-12-22 版本）、uscode.house.gov（现行至 Pub. L. 119-162）、FR API 元数据和摘要、dhs.gov 在线读取；UFLPA 公法用仓库主人下载件（govinfo 被拦），只以官网网址登记。FR 全文页会跳到人机验证页，本批没有去做验证，只用 FR API 的元数据和摘要，并在 `not_found` 里写明；有一处初稿用了网页抓取工具返回的存储副本（FR 2025-19882），按红线删掉了从副本得来的豁免细节，只留摘要能支持的话。
- **规模**：24 张卡，来源登记 133 条，查不到 31 处，待生效或拟议 7 条。
- **测试**：加 `tests/test_handbook_cards.py` 21 个、`tests/test_handbook_site.py` 6 个（含不出现深度手册链接 1 个），改 2 个（骨架卡说明文字；深度手册网址不再进白名单），共 260 个。

## 101 数据小批：矩阵 9 处修正、拆床垫子品类、cbp.gov 白名单（2026-12-25，JAX 定案）

- **定案**：JAX 2026-12-25 10:50Z：A 批先上线；复核方 9 处矩阵意见单独做数据小批，T-303 删「帽」排第一；批准 HT-03 拆子品类（床垫本体与床垫护垫、褥垫分开）；其余 7 处按复核方意见改；cbp.gov 加进手册链接白名单，暂扣令清单可引用。
- **数据版本**：冻结版 `handbook-101-v3`（共享文件夹，`sha256sum -c handbook-101-v3.sha256` 通过；v2 未动），之后出 v4，见下。改法：在 v2 的生成脚本 `tools/build_skeleton.py` 里改数据，重新生成全部文件，逐格对比 v2（v2 用原脚本可逐字节复现）。
- **品类树**：HT-03 改名「床垫本体（成人）」；新增 HT-10「床垫护垫、褥垫（成人）」，放在家纺末尾，不重编号（HT-03 编号保留，cpsc-cases 联动键不变）。子品类 28 → 29（家纺 9 → 10），矩阵 2,212 → 2,291 格（新增 79 格）。
- **原有 2,212 格**：强度变 14 格，只改依据 14 格，其余不变（B-102 的 HT-03、HT-04 强度未变、只加了 † 边界记号，算在只改依据的 14 格里）。
  - 第 4 项 T-303：AC-04、AC-05 依据删「帽」，写明帽类按 15 U.S.C. 70j(a)(11) 豁免（强度不变）。
  - 第 5 项 T-303 HT-03：待 → 材†。原文：303.1(k) 床品不含床垫，外罩和软垫填充物由 70j(a)(1)(2) 豁免；但 303.32（及 70b(h)）要求含再用填充物的床垫挂「再用填充物」标签，所以没有记成「—」，而是按所含材料记「材」。这一点和 JAX 批准时的「床垫本体（不适用）」不同；JAX 2026-12-25 11:13Z 接受「材†」，复核方对照原文确认。HT-10：明（303.1(k) 床品含 pads）。
  - 第 1、2 项：C-1109 TY-05 —→推†；C-1109、C-1110 AC-04 —→推†（围巾受 1610 管须出 GCC，1110.5；帽、≤14 英寸手套按 1610.1(c) 例外）；HT-06 维持 —。
  - 第 3 项 L-TFPIA 跟 T-303 对齐：HT-03 —→材†（同上），HT-04 —→推†，AC-06 —→待，TY-06 —→推†；HT-10 推。
  - 第 6 项 B-102：AC-06、TY-06 —→推†；HT-03、HT-04 依据改为按 HTS 品目（102.21(b)(5) 含 9404.90，不含 9404.21/.29、9401），强度仍为推，加边界记号；HT-10 推†。
  - 第 8 项 C-1200：TY-01～TY-04 推→明（1200.2 原文）。
  - 第 9 项 C-1500：9 格依据改为「限值在 15 U.S.C. 1278a；1500.91(d)(7) 认定未处理或仅染色的纺织品不超限」。
  - 拆分带来的依据改动：C-1632 HT-03（只写床垫，1632.1(a)）、C-1633 HT-03（1633.2(a)、(c)）。
  - 第 7 项 L-CPSIA：矩阵不改，卡上加「成人产品的一般合规证书见 C-1110」。
- **HT-10 的 79 格**：明 3（C-1632†、T-303、S-STUFF†）、推 10、兜 5、材 17、— 43、待 1。逐格按原文判：C-1632 明†（1632.1(b) 定义床垫护垫，顶垫看是否「薄、平」）；C-1633 —（1633.2(a)(2) 排除床垫护垫和顶垫）；C-1109、C-1110 推（受 1632 约束须出 GCC）；G-CPSC-OFR 材（指南摘要明文列 mattress pads，FR API 2017-20733）；S-STUFF 明†（加州 BHGS 标签要求列床垫垫）；S-PFAS、S-FR 推→材（按床品通用定义，逐州核对）；S-EPR 待（加州排除未固定的床垫垫、顶垫，CT、RI、OR 定义未读）；其余跟随 ALL、HT 通用格。加州清单 CA-11 参考列加 HT-10（BHGS 标签要求列床垫垫）。
- **规模**：明 161→168、推 317→330、兜 140→145、材 477→496、— 1,108→1,142、待 9→10。
- **卡片**：19 张卡按新矩阵补 HT-10 或改适用范围（B-102、C-1109、C-1110、C-1115、C-1119、C-1200、E-705、L-1304、L-1307、L-CPSA、L-FFA、L-FHSA、L-FTC5、L-TFPIA、L-TSCA、L-UFLPA、T-260、T-303、T-323），并在 L-CPSIA、C-1200 的不适用格补 HT-10。C-1109、C-1110 新增来源 16 CFR 1610.1。
- **白名单**：`handbook/sources.toml` 的 official_hosts 加 cbp.gov（JAX 10:50Z）和 cpsc.gov、ftc.gov（JAX 11:13Z）。L-1307 卡引用暂扣令和认定清单 CSV（63 条，最新生效日 2025-11-18）和 CBP 强迫劳动执法进口商指南（2026 年版）；L-UFLPA 卡引用同一份指南。
- **原文核对**（仓库主人 2026-12-25 下载，登记在 docs/sources.md，下载件不入库）：
  - 补进卡片：FR 2024-30826、2025-18521（C-1110）；2021-26082、2026-24153（C-1119、L-CPSA、L-FFA、L-FHSA）；2026-14822、2026-19065（C-1500）；2025-19882（E-705 写明拟议豁免清单和申报期）；2026-22094（L-UFLPA）；Pub. L. 110-314（L-CPSIA，生效时点和法典一致）；CBP 指南和暂扣令清单（L-1307、L-UFLPA）。对应的查不到项删掉。
  - 和卡上不一致、已改：C-1110 FTZ 适用日原写「电子申报要求自 2027-01-08 起适用」，原文是整份最终规则对 FTZ 入境产品自 2027-01-08 起适用；C-1500 原写 2026-07-22 直接终版规则「删除」旧条款，原文是修改 1500.18(a)(6)、1500.86(a)(4)，把受 1229、1238 管的产品排除出去。
  - CPSC 四个页面（儿童产品、第 15(b) 条报告、eFiling、实验室认可）写进 C-1200、L-CPSIA、C-1115、C-1110、C-1112；FTC 三个页面（护理标签指南、Green Guides、Made in USA 指南）写进 T-423、T-260、T-323、L-FTC5。CPSC 网址在线打开核对过标题；FTC 网址经网页检索定位，ftc.gov 本环境被拦，没能打开核对，来源登记里写明。复核发现 Green Guides 下载件是 FTC 法规库页（legal-library/browse/rules/green-guides），不是专题页，已改网址和标题。证据强度为中（工作人员说明）。
- **数据第四版**：JAX 接受「材†」后，把 T-303、L-TFPIA 的 HT-03 依据写清为「含再用填充物时须挂专门的再用填充物标签（16 CFR 303.32、15 U.S.C. 70b(h)）」，出冻结版 `handbook-101-v4`（只这 2 格依据和 skeleton.md 版本说明不同于 v3；registry、加州清单、材料表逐字节相同），导入的是 v4。
- **留给以后**：S-STUFF HT-10「明†」的依据（加州 BHGS 标签要求 Type No. 6 列床垫垫）来自研究底稿，bhgs.dca.ca.gov 本环境被拦，本批没有核原文；S-STUFF 还没有卡，填 S-STUFF 卡时列为待核。
- **测试**：加 5 个（`tests/test_handbook_data.py` 4 个、`tests/test_handbook_site.py` 1 个），共 265 个。

## 测试数

基线 dfa1e91：唯一测试 45 个，`test_health.py` 重复导入 `AcceptanceB` 导致跑 50 次。第一批修复去掉了重复导入，之后都按唯一测试数报告。批 1 上线时 114 个；批 2 加 28 个（`tests/test_fr_horizon.py` 8 个、`tests/test_autoclose.py` 12 个、`tests/test_dfr_link.py` 4 个、`tests/test_recall_sanity_retry.py` 9 个），共 147 个。批 3a 加 51 个（`tests/test_retry_counts.py` 7 个、`tests/test_site_model.py` 18 个、`tests/test_site_render.py` 18 个、`tests/test_dashboard_watchdog.py` 9 个、`tests/test_workflows.py` 2 个），共 201 个。召回移除（2026-12-25）删 38 个、加 19 个，共 182 个。101 手册地基（2026-12-25）加 51 个（含复核后修改 2 个），共 233 个。101 第二步 A 批加 27 个，共 260 个。101 数据小批加 5 个，共 265 个。
