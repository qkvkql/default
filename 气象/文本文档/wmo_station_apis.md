# 全球气象交换站（WMO 站）坐标查询网站与 API 速查表

> 备忘：之前提到的 **Russ Vose 元数据表**只是 1995–2004 年左右的旧版静态快照，托管在第三方文档站上，**没有 API，也不再更新**，无需收藏。以下 4 个才是官方、持续维护、免费且**免 API Key** 的权威入口。

---

## 快速对比

| 数据源 | 定位与优势 | 输出形式 | 鉴权 |
| :--- | :--- | :--- | :--- |
| **WMO OSCAR/Surface** | 全球交换站官方注册总源头（最推荐） | 网页 + JSON REST API | 免 Key |
| **NOAA NCEI HOMR** | 跨系统站号互查（WMO/GHCND/ICAO/WBAN）+ 站史 | 网页 + JSON API | 免 Key |
| **NOAA NCEI GHCNh** | 新一代逐时库站点表（已接替停更的 ISD） | 直连 TXT（适合本地缓存） | 免 Key |
| **NOAA NCEI GHCNd** | 历史日值库站点表 + 极值数据拉取接口 | 直连 TXT + JSON/CSV API | 免 Key |

---

## 1. WMO OSCAR/Surface（首选：官方总源头）

所有参与国际交换的台站均在此注册并分配 **WIGOS 编号**（传统 5 位 WMO 站号通常对应 `0-20000-0-XXXXX`，如仁钦伦布为 `0-20000-0-44203`）。

- **网页端：** https://oscar.wmo.int/surface/
- **REST API：** `https://oscar.wmo.int/surface/rest/api/search/station`
- **WADL 文档：** https://oscar.wmo.int/surface/rest/api?_wadl

### 常用查询示例
- 按 WIGOS 编号查单站：
  `https://oscar.wmo.int/surface/rest/api/search/station?wigosId=0-20000-0-44203`
- 按国家/地区代码拉全量站点（如蒙古 `MNG`、加拿大 `CAN`）：
  `https://oscar.wmo.int/surface/rest/api/search/station?territoryName=MNG`
- 筛选 GSN 全球气候基准网：
  `https://oscar.wmo.int/surface/rest/api/search/station?programAffiliation=GSN`

### Python 调用示例
```python
import requests

wmo_id = "44203"  # 仁钦伦布
url = "https://oscar.wmo.int/surface/rest/api/search/station"
resp = requests.get(url, params={"wigosId": f"0-20000-0-{wmo_id}"}, timeout=15)
resp.raise_for_status()

for s in resp.json():
    print(s.get("name"), s.get("latitude"), s.get("longitude"), s.get("elevation"))
```

> **注意：** 坐标精度取决于各国气象局自行上报的程度；个别站点使用非 `0-20000-0-` 前缀的新式 WIGOS 号，查不到时可改用 `territoryName` 或站名过滤。

---

## 2. NOAA NCEI HOMR（站号映射与历史沿革）

适合在 **WMO / GHCND / ICAO / WBAN / COOP** 等不同编号体系之间互查，以及核对站史迁址信息（美国站最详尽，亦收录全球交换站）。

- **网页端：** https://www.ncei.noaa.gov/access/homr/
- **JSON API：** `https://www.ncei.noaa.gov/homr/services/station`
- **WADL 文档：** `https://www.ncei.noaa.gov/access/homr/services/station?_wadl&_type=xml`
- **常用瘦身参数：** 范围较大时附加 `headersOnly=true`、`definitions=false`、`phrData=false`，可大幅减小响应体积并避免超时。

---

## 3. NOAA NCEI GHCNh（新一代逐时库站点表）

> **重要变更：** 旧版 **ISD 已于 2025 年 8 月正式停更**，NOAA 已切换至 **GHCNh**。新写工具建议直接基于 GHCNh。

- **产品主页：** https://www.ncei.noaa.gov/products/global-historical-climatology-network-hourly
- **直连站点表（TXT，适合缓存到本地查询）：**
  `https://www.ncei.noaa.gov/oa/global-historical-climatology-network/hourly/doc/ghcnh-station-list.txt`
- **旧版 ISD 站点表（仅历史兼容参考）：**
  `https://www.ncei.noaa.gov/pub/data/noaa/isd-history.csv`

---

## 4. NOAA NCEI GHCNd + 数据 API v1（挖历史日值极值）

- **直连站点清单（TXT）：**
  `https://www.ncei.noaa.gov/pub/data/ghcn/daily/ghcnd-stations.txt`
- **数据查询 API v1（JSON/CSV）：**
  `https://www.ncei.noaa.gov/access/services/data/v1`
- **单站日最低温（TMIN）查询示例：**
  `https://www.ncei.noaa.gov/access/services/data/v1?dataset=daily-summaries&stations=USW00094728&startDate=2006-01-01&endDate=2006-12-31&dataTypes=TMIN&units=metric&format=json`

---

## 自制查询小工具的推荐架构

1. **实时元数据源：** 走 **WMO OSCAR/Surface REST API** 获取官方最新坐标、海拔与 WIGOS 号。
2. **离线索引缓存：** 定期下载 **`ghcnh-station-list.txt`** 和 **`ghcnd-stations.txt`** 到本地，用于毫秒级模糊搜索、ID 互转及跨库坐标比对。
3. **人工核验闭环：** 输出结果时自动拼接一条 **Google Maps / OpenStreetMap 卫星图链接**。遇到小数位数存疑（如整角分换算的 `0.1167°` 假高精度）或旧坐标系（如 SK-42 相对 WGS84 约 100 m 偏移）时，点开卫星图直接找观测场即可确认真实位置。