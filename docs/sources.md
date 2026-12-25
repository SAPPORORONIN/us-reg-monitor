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
