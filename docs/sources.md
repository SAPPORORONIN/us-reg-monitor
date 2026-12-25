# 来源登记（批 1）

访问日期均为 2026-12-25（UTC），方式均为在本开发环境用 HTTP 直接调用官方接口（实测）。测试用的原始响应保存在 `tests/fixtures/`，取回时间同上。

| ID | 来源 | URL | 用途 | 实测结果 |
|---|---|---|---|---|
| S1 | CPSC 召回 API（**2026-12-25 移除**） | https://www.saferproducts.gov/RestWebServices/Recall?format=json | 已不使用：JAX 定案召回交给 CPSC 召回看板项目 | 移除前实测：200，JSON 数组；无 key；`LastPublishDateStart`、`RecallDateStart/End`、`RecallNumber` 参数可用；无结果时返回 `[]`；2026-11-01 至 12-24 共 74 条 |
| S2 | Federal Register API | https://www.federalregister.gov/api/v1/documents.json | FR 规则、通知（CPSC、FTC、DHS、CBP、EPA） | 200；无 key；`conditions[docket_id]`、`conditions[cfr][title/part]`、`conditions[agencies][]`、`conditions[term]`、`fields[]` 可用；`documents/{n1},{n2}.json` 可一次取多份 |
| S2a | FR 机构清单 | https://www.federalregister.gov/api/v1/agencies.json | 核对机构 slug | CPSC = consumer-product-safety-commission；FTC = federal-trade-commission；EPA = environmental-protection-agency；DHS = homeland-security-department；CBP = u-s-customs-and-border-protection |
| S2b | FR 公众预览 | https://www.federalregister.gov/api/v1/public-inspection-documents/current.json | 核对有无撤回通知待发布 | 200；当天 138 份，其中 CPSC 2 份（15(c)(1) 命令、Sunshine Act 会议），没有撤回通知 |
| S3 | eCFR versioner API | https://www.ecfr.gov/api/versioner/v1/ | 条文版本、全文、目录 | 200；无 key；`/full/` 必须带 `Accept-Encoding` 压缩头（否则 406）；不能查最新期以后的日期（未来日期返回 404） |
| R1 | FR 2026-23435 | https://www.federalregister.gov/api/v1/documents/2026-23435.json | 验收 A | 见下 |
| R2 | eCFR 16 CFR 1263 版本 | https://www.ecfr.gov/api/versioner/v1/versions/title-16.json?part=1263 | 验收 B | 1263.3 版本日期：2023-10-23、2024-01-01、2026-11-18 |
| R3 | eCFR 1263.3 全文 | https://www.ecfr.gov/api/versioner/v1/full/2026-11-18/title-16.xml?part=1263&section=1263.3 | 验收 B | 2026-11-18 版只多了一行「Link to an amendment published at 91 FR 74090, Nov. 18, 2026.」，条文仍引用 2023 年 8 月 30 日批准的 ANSI/UL 4200A |
| R4 | FR 2026-15628 | https://www.federalregister.gov/api/v1/documents/2026-15628.json | 验收 C | type = Notice；cfr_references = []；docket_ids = []；91 FR 48913–48920；2026-08-03 |
| R5 | FR 2026-22094 | https://www.federalregister.gov/api/v1/documents/2026-22094.json | 测试 | 更新的一次 UFLPA 实体清单通知，2026-10-29 |
| R6 | FR 2026-14822 / 2026-19065 | https://www.federalregister.gov/api/v1/documents/2026-14822.json ；https://www.federalregister.gov/api/v1/documents/2026-19065.json | 撤回关联测试 | CPSC DFR（2026-07-22）及其撤回通知「Withdrawal of direct final rule.」（2026-09-17），同一案卷 CPSC-2026-0298 |
| R7 | eCFR 目录（structure） | https://www.ecfr.gov/api/versioner/v1/structure/2026-12-22/title-16.json ；https://www.ecfr.gov/api/versioner/v1/structure/2026-12-22/title-40.json?part=751 | 第一批修复新增 CFR 部分、1602–1640 收窄理由 | 2026-12-25 核对：16 CFR 24 Guides for Select Leather and Imitation Leather Products；260 Guides for the Use of Environmental Marketing Claims；323 Made in USA Labeling；1241 Safety Standard for Crib Mattresses；40 CFR 751 Regulation of Certain Chemical Substances and Mixtures Under Section 6 of the Toxic Substances Control Act；1602–1640 段共 13 个部分 |
| R8 | GitHub Actions 文档页（停用和启用工作流） | https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows | 60 天无活动停用 | 本环境代理拦截（403）；JAX 2026-12-25 下载核对，原文只有一句「In a public repository, scheduled workflows are automatically disabled when no repository activity has occurred in 60 days.」，没有定义 repository activity |

## 验收用例的官方原文核实（2026-12-25）

FR 2026-23435（R1）：

- type：Rule；action：「Direct final rule.」
- 标题：Safety Standard for Button Cell or Coin Batteries and Consumer Products Containing Such Batteries
- 发布 2026-11-18；91 FR 74086，页 74086–74090
- CFR：16 CFR Part 1263；案卷：「Docket No. CPSC-2023-0004」；RIN：无
- `effective_on`：2027-02-13；`comments_close_on`：2026-12-18
- `dates` 原文：「The rule is effective on February 13, 2027, unless CPSC receives a significant adverse comment by December 18, 2026. If CPSC receives such a comment, it will publish a document in the Federal Register, withdrawing this direct final rule before its effective date.」引用标准批准日也是 2027-02-13。

撤回状态：在 FR API 按案卷 CPSC-2023-0004 查到 4 份文件、按 16 CFR 1263 查到 6 份，最新的都是 2026-23435 本身；CPSC 在 2026-11-18 之后发布或预定发布的 8 份文件里没有撤回通知；当天公众预览里也没有。**截至 2026-12-25，FR 上没有这份 DFR 的撤回通知。** 这只说明 FR 上还没有；按规则原文，没有撤回就在 2027-02-13 生效。

## 没能读到的页面

- eCFR 开发者文档 https://www.ecfr.gov/developers/documentation/api/v1 和 FR 开发者页 https://www.federalregister.gov/reader-aids/developer-resources/rest-api：网页跳转到 unblock.federalregister.gov（人机验证页），本环境不放行。需要确认的是两个接口有没有写明速率限制和使用条款。接口本身实测无需 key、可正常调用。

## 101 原文下载件登记（2026-12-25，仓库主人下载，101 数据小批核对）

下载件不入库，只在这里登记官方网址、取得方式和核对结果。cpsc.gov、ftc.gov 由 JAX 2026-12-25 11:13Z 批准加进手册链接白名单，D12–D18 都已写进对应的卡。FR 文件是 GPO 发布的文本版（govinfo 同款），网址登记 federalregister.gov 的文件页。

| ID | 原文 | 官方网址 | 取得方式 | 核对了哪些卡 | 结果 |
|---|---|---|---|---|---|
| D1 | FR 2024-30826 Certificates of Compliance 终版规则（90 FR 1800，2025-01-08） | https://www.federalregister.gov/d/2024-30826 | 仓库主人下载件 | C-1110 | DATES：一般产品 2026-07-08，FTZ 入境产品 2027-01-08（整份规则）。卡上原写只有电子申报 2027-01-08 起适用，已改 |
| D2 | FR 2025-18521 技术更正（90 FR 45917，2025-09-24） | https://www.federalregister.gov/d/2025-18521 | 仓库主人下载件 | C-1110 | 一个生效日 2026-07-08，两个适用日，与卡一致 |
| D3 | FR 2021-26082 民事罚款调整（86 FR 68244，2021-12-01） | https://www.federalregister.gov/d/2021-26082 | 仓库主人下载件 | C-1119 | 120,000 / 17,150,000 美元，2022-01-01 之后，与卡一致 |
| D4 | FR 2026-24153 民事罚款调整（91 FR 76758，2026-11-27） | https://www.federalregister.gov/d/2026-24153 | 仓库主人下载件 | C-1119、L-CPSA、L-FFA、L-FHSA | 140,000 / 20,350,000 美元，2027-01-01 之后，与卡一致 |
| D5 | FR 2026-14822 婴儿弹跳椅等旧规则直接终版规则（91 FR 45992，2026-07-22） | https://www.federalregister.gov/d/2026-14822 | 仓库主人下载件 | C-1500 | 原定修改 1500.18(a)(6)、1500.86(a)(4)，不是删除；卡上措辞已改 |
| D6 | FR 2026-19065 撤回通知（91 FR 58817，2026-09-17） | https://www.federalregister.gov/d/2026-19065 | 仓库主人下载件 | C-1500 | 因重大反对意见撤回，与卡一致 |
| D7 | FR 2025-19882 PFAS 申报拟议修订（90 FR 50923，2025-11-13） | https://www.federalregister.gov/d/2025-19882 | 仓库主人下载件 | E-705 | 拟议豁免：0.1% 低浓度、进口物品、副产物、杂质、研发、非分离中间体；申报期改为终版生效后第 60 天起三个月。已写进待生效 |
| D8 | FR 2026-22094 UFLPA 实体清单通知（91 FR 68159，2026-10-29） | https://www.federalregister.gov/d/2026-22094 | 仓库主人下载件 | L-UFLPA | 新增三家基因测序企业到 (ii)，两家同时列入 (v)；与卡一致 |
| D9 | Pub. L. 110-314 CPSIA 公法原文 | https://www.govinfo.gov/app/details/PLAW-110publ314 | 仓库主人下载件 | L-CPSIA | §239、§103、§106、§108 生效时点与卡上法典条文一致 |
| D10 | CBP Forced Labor Enforcement Operational Guidance for Importers（Publication No. 5560-0526） | https://www.cbp.gov/document/guides/cbp-forced-labor-enforcement-operational-guidance-importers | 仓库主人下载件；网址经网页检索定位，cbp.gov 本环境被拦 | L-UFLPA、L-1307 | 扣货后期限、可申请的审查和服装追溯资料已写进卡 |
| D11 | CBP 暂扣令和认定清单 CSV（FY26 October 1） | https://www.cbp.gov/sites/default/files/2025-12/withhold-release-orders-findings-fy26-oct%201.csv | 仓库主人下载件 | L-1307 | 63 条，最新生效日 2025-11-18；纺织相关条目已写进卡 |
| D12 | CPSC Children's Products 页面 | https://www.cpsc.gov/Business--Manufacturing/Business-Education/Childrens-Products | 仓库主人下载件；网址在线核对标题一致 | C-1200、L-CPSIA | 现行年龄判定指南为工作人员 2020 年 1 月版；已写进卡 |
| D13 | CPSC Duty to Report 页面 | https://www.cpsc.gov/Business--Manufacturing/Recall-Guidance/Duty-to-Report-to-the-CPSC-Your-Rights-and-Responsibilities | 同上 | C-1115 | 按法律口径列须报告情形，含其他法律下规则不合规；24 小时、10 个工作日；没有写网上报告方式 |
| D14 | CPSC eFiling 页面 | https://www.cpsc.gov/eFiling | 同上 | C-1110 | 入口页，没有数据要素 |
| D15 | CPSC 实验室认可页面 | https://www.cpsc.gov/Business--Manufacturing/Testing-Certification/Lab-Accreditation | 同上 | C-1112 | 入口页，提供已接受检测机构检索；名单本身未核对 |
| D16 | FTC Clothes Captioning（护理标签业务指南） | https://www.ftc.gov/business-guidance/resources/clothes-captioning-complying-care-labeling-rule | 仓库主人下载件；网址经网页检索定位，ftc.gov 本环境被拦 | T-423 | 适用对象和豁免与卡一致；已写进卡 |
| D17 | FTC Green Guides 法规库页面 | https://www.ftc.gov/legal-library/browse/rules/green-guides | 仓库主人下载件；页面版式对应法规库页，网址经网页检索定位，ftc.gov 本环境被拦，未在线打开；仓库主人 2026-12-25 确认下载件即此页 | T-260 | 页面列出的 FR 文件最新为 2012-10-11，看不出审查结论 |
| D18 | FTC Complying with the Made in USA Standard | https://www.ftc.gov/business-guidance/resources/complying-made-usa-standard | 同上 | T-323、L-FTC5 | 「all or virtually all」的解释；纺织、羊毛、毛皮产品另有法律要求披露美国成分 |
| D19 | FR 2016-04533 成人服装一般合规证书执法裁量政策声明（81 FR 12587，2016-03-10） | https://www.federalregister.gov/d/2016-04533 | 仓库主人下载件（101 第二步 B 批，2026-12-25） | C-1610、C-1110、服装类目页 | 2016-03-25 起不追究 1610.1(d) 免检成人服装未出一般合规证书；只管证书，可提前 90 天通知收回。2025 年证书规则序言（D1，90 FR 1826）写明这类产品不需要证书 |
| D20 | FR 2026-19579 窗饰拉绳拟议修订（91 FR 60546，2026-09-24） | https://www.federalregister.gov/d/2026-19579 | 仓库主人下载件（101 第二步 B 批，2026-12-25） | C-1120 | 引用标准换 ANSI/WCMA A100.1-2022，扩大定制窗饰认定项，拟在终版发布 30 天后生效；不改抽绳一项；脚注 2 写明抽绳规则为 76 FR 42502，卡上原写 76 FR 37640，已改 |

| D21 | CPSC Drawstrings in Children's Upper Outerwear 业务指南页 | https://www.cpsc.gov/Business--Manufacturing/Business-Education/Business-Guidance/Drawstrings-in-Childrens-Upper-Outerwear | 仓库主人下载件（101 数据小批 2，2026-12-25）；cpsc.gov 本环境 403，网址与复核方在线打开的页面一致 | C-1120 | 腰部、下摆抽绳：2T–16 码撑到最宽时露出通道不超过 3 英寸、末端不得有拨扣或结等附件、连续一根须加固缝死；已写进卡，对应查不到项删掉。没有提浴袍。Resources 只列 FAQ、16 CFR 1120、ASTM F1816-97；仓库主人说明 CPSA 15(j) 抽绳说明 PDF 查不到 |
| D22 | CPSC 抽绳 FAQ 页 | https://www.cpsc.gov/Business--Manufacturing/Business-Education/Business-Guidance/Drawstrings-in-Childrens-Upper-Outerwear/Frequently-Asked-Questions-FAQs/ | 仓库主人下载件（数据小批 2 时答案折叠；2026-12-25 补交展开答案打印件，101 第二步 C 批核对）；复核方 2026-12-25 在线读取在先；网址取自 D21 页内链接 | C-1120（矩阵 C-1120 AP-05 依据，冻结版 v6） | 补交的打印件只展开「What does "upper outerwear" include?」一问：upper outerwear 指一般穿在其他衣服外面的服装，如夹克、运动衫；不含内衣和内层，含适合暖和地区的轻薄外套；裤、短裤、裙不在内。与复核方在线读取和卡上写法一致，C-1120 卡 S7 改登记为仓库主人下载件。其余各问仍折叠。101 数据小批 3 补交「Are belts considered drawstrings?」一问的展开答案打印件：腰带不在自愿标准和委员会 15(j) 抽绳规则内，委员会认定某种腰带构成重大产品危害时另按 CPSA 或 FHSA 第 15 条处理；与复核方在线读取一致，本环境同日也在线打开核对（网址跳到 https://www.cpsc.gov/FAQ/Drawstrings-in-Children%E2%80%99s-Upper-Outerwear）。已写进 C-1120 卡和矩阵 C-1120 AP-05 依据（冻结版 v7）；没有提浴袍，浴袍格维持待。仓库主人 2026-12-25 补交的腰带一问打印件文件名写的是 upholstered-furniture，内容是抽绳 FAQ（三份打印件文件名和内容错位，按内容登记）。 |
| D23 | CPSC Flammable Fabrics Act (FFA) 业务指南页（服装、证书两节） | https://www.cpsc.gov/Business--Manufacturing/Business-Education/Business-Guidance/Flammable-Fabrics-Act | 仓库主人下载件；网址经网页检索定位，cpsc.gov 本环境 403，未在线打开 | C-1610 | 证书第 2 项（section 2）写法；有豁免使检测不必要时证书仍须列引用；婴儿服装、紧身睡衣列 1615.1(c)、(o) 和 1616.2(m) 下的 1610；1610.1(d) 免检成人服装不需一般合规证书。没有说免检织物儿童服装能否免第三方检测。站内没有单独 Clothing 指南页，Clothing 条目指向本页服装一节（仓库主人说明） |
| D24 | CPSC Clothing FAQ 页 | https://www.cpsc.gov/FAQ/Clothing | 仓库主人下载件（数据小批 2 时答案折叠；2026-12-25 补交展开答案打印件，101 第二步 C 批核对）；展开后的答案由复核方 2026-12-25 在线读取；网址取自 D23 页内链接 | C-1610 | 补交的打印件只展开「Are there additional requirements for children's wearing apparel?」一问：受 1610 管的儿童服装含一般服装和符合婴儿服装（1615.1(c)）、紧身款（1615.1(o)、1616.2(m)）定义的儿童睡衣；儿童产品须由 CPSC 认可的第三方实验室检测、出具儿童产品证书、加追踪标签；铅、邻苯规定及 1500.91(d)(7) 纺织品免检认定。与 C-1610、C-1500 卡一致。101 数据小批 3 补交免检织物一问（「Are there any fabrics that are exempt from flammability testing?」）的展开答案打印件：儿童产品证书第 2 项仍列 part 1610，建议把豁免引用写在第 6 项；成人服装依免检的按 81 FR 12587 不追究证书。与复核方在线读取和卡上写法一致，本环境同日也在线打开核对；C-1610 卡 S14 改登记为仓库主人下载件。仓库主人 2026-12-25 补交的免检织物一问打印件文件名写的是 drawstrings-belts，内容是 Clothing FAQ（三份打印件文件名和内容错位，按内容登记）。 |
| D25 | CPSC 1610 概况说明 Summary Information for Clothing Textiles（2023 年 3 月版） | https://www.cpsc.gov/s3fs-public/1610-Fact-Sheet-Clothing-Textiles-English.pdf | 仓库主人下载件；网址经网页检索定位，cpsc.gov 本环境 403，未在线打开 | C-1610 | 免检织物说法与 1610.1(d) 一致；只写儿童服装另有第三方检测要求（part 1110），没有正面回答免检织物儿童服装的问题。检测步骤不写进卡 |
| D26 | CPSC Upholstered Furniture FAQ 页 | https://www.cpsc.gov/FAQ/Upholstered-Furniture | 仓库主人下载件（101 数据小批 3，2026-12-25）；复核方 2026-12-25 在线读取在先，本环境同日也在线打开核对 | C-1640、家纺类目页（矩阵 C-1640 HT-02、HT-04 依据，冻结版 v7） | 打印件展开「Is a pillow considered upholstered furniture?」一问：单独出售、不供坐的小型装饰靠垫不在 part 1640 范围内；单独出售、供室内坐的坐垫或靠枕可能在范围内，除非不符合 1640.3(e) 定义或按 4 CCR 1374.2（1640.5(b)）豁免。与复核方在线读取一致，已写进卡和类目页。蒲团、沙发床一问在打印件里折叠，类目页误分类按复核方和本环境在线读取的答案写。仓库主人 2026-12-25 补交的打印件文件名写的是 clothing-exempt-fabrics，内容是软垫家具 FAQ（三份打印件文件名和内容错位，按内容登记）。 |
仍缺：软垫家具 FAQ「Are futon mattresses and sofa beds subject to …?」一问的展开答案打印件（D26，家纺类目页沙发床误分类目前以在线读取为据）；FTC 纺织品和羊毛标签业务指南《Threading Your Way》及问答（L-TFPIA、T-303 的床垫护垫 pads 范围、背带是否属服装）；CPSC eFiling 文件库（PGA Message Set）；CPSC 年龄判定指南原文；FTC 美国原产宣称执法政策声明；DHS 四份 UFLPA 执法战略 PDF 正文。

