# 测试数据（官方原始响应）

全部于 2026-12-25（UTC）从官方接口取回，未改动。美国联邦政府出版物，属公有领域。

| 文件 | 来源 URL |
|---|---|
| `fr/2026-23435.json` | https://www.federalregister.gov/api/v1/documents/2026-23435.json |
| `fr/2026-15628.json` | https://www.federalregister.gov/api/v1/documents/2026-15628.json |
| `fr/2026-22094.json` | https://www.federalregister.gov/api/v1/documents/2026-22094.json |
| `fr/2026-14822.json` | https://www.federalregister.gov/api/v1/documents/2026-14822.json |
| `fr/2026-19065.json` | https://www.federalregister.gov/api/v1/documents/2026-19065.json |
| `ecfr/titles.json` | https://www.ecfr.gov/api/versioner/v1/titles.json |
| `ecfr/versions-16-1263.json` | https://www.ecfr.gov/api/versioner/v1/versions/title-16.json?part=1263 |
| `ecfr/full-16-1263.3-2026-11-17.xml` | https://www.ecfr.gov/api/versioner/v1/full/2026-11-17/title-16.xml?part=1263&section=1263.3 |
| `ecfr/full-16-1263.3-2026-11-18.xml` | https://www.ecfr.gov/api/versioner/v1/full/2026-11-18/title-16.xml?part=1263&section=1263.3 |
| `recall/recalls-review2-26567-26275-26053-24109.json` | 从 https://www.saferproducts.gov/RestWebServices/Recall?format=json&RecallDateStart=2024-01-01&RecallDateEnd=2026-12-25 的响应里原样挑出 4 条（第二轮复核用） |
| `recall/recalls-review3-24366-25082.json` | 同一份响应里原样挑出 2 条儿童首饰召回（jewelry 强关键词） |
| `recall/recalls-2026-11-01_2026-12-24.json` | https://www.saferproducts.gov/RestWebServices/Recall?format=json&RecallDateStart=2026-11-01&RecallDateEnd=2026-12-24 |
| `recall/error-row-2026-12-25.json` | https://www.saferproducts.gov/RestWebServices/Recall?format=json&RecallDateStart=2026-11-25&RecallDateEnd=2026-12-25 偶发返回的错误行（HTTP 200），原样保存（批 2） |

测试里标明「合成（SYNTHETIC）」的数据是在这些原始响应上改出来的，用来模拟 eCFR 还查不到的未来日期。
