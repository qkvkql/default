# VIIRS 多卫星夜间 Band I5（375m）红外亮温查询工具

本地 Flask Web 应用，用于查询 **NOAA-20 / VIIRS**、**NOAA-21 / VIIRS** 和 **Suomi NPP / VIIRS** 卫星在指定经纬度与 UTC 日期下的夜间 Band I5（375m）原始红外亮温（单位：`K` 与 `°C`）。

## 功能特点

- **NASA Earthdata 自动鉴权**：支持 `.env`（`EARTHDATA_USERNAME` / `EARTHDATA_PASSWORD`）、环境变量及 `~/.netrc`（非交互式登录，避免服务端阻塞）。
- **多卫星可选（375m 分辨率，无云掩膜依赖）**：
  - **NOAA-20**：`VJ102IMG(_NRT)` + `VJ103IMG(_NRT)`（`observation_data/I05` + `I05_brightness_temperature_lut`、`geolocation_data/*`）
  - **NOAA-21**：`VJ202IMG(_NRT)` + `VJ203IMG(_NRT)`（归档版 `2023-02-10` 起，`NRT` `2025-01-27` 起）
  - **Suomi NPP**：`VNP02IMG` + `VNP03IMG`（`2012-01-19` 至 `2026-11-02`，仅归档版，无 `_NRT`）
  - 支持页面复选框多选，合并全部选中卫星的夜间过境轨次并跨卫星标出最低/最高亮温极值及其精确坐标。
  - 不再依赖 `CLDMSK` 云掩膜产品，避免寒潮/强逆温冷池被误判为云以及历史归档缺失导致的查询失败，同时查询更快更省流量。
- **数据源模式**：支持 `auto`（近期自动优先 `_NRT`，历史优先归档版，无结果时自动回退）/ `nrt` / `archive`。
- **高纬度多轨优选**：
  - 在 375m（`VJ103IMG` / `VJ203IMG` / `VNP03IMG`）中提取距离目标点最近的像元，同时读取 **`I05_quality_flags`**（像元质量旗标）与 **`I05_uncert_index`**（官方公式 `1.0 + scale * index²` 换算辐射不确定度 `%`），并计算可配置半径窗口（默认 `2.5 km`）统计量：最小值/最大值及其精确经纬度、中位数、标准差、`center - median` 局部冷池差值。
  - 保留当日所有夜间轨次明细。
  - 在具备有效中心亮温的轨次中，优先选 `sensor_zenith < max_zenith`（默认 `30°`）且角度最小者；当角度相差 `<= 5°` 时，优先选过境时间更晚（更接近当地黎明前）的轨次。
- **本地查询历史**：使用本地 SQLite（`data/viirs_app.db`）保存查询结果，可为每条历史记录设置名称和备注、查看缓存结果或回填重查；搜索半径支持 `0.5–500 km`。
- **默认省流量 HTTP Range 分片读取（`range` 模式）**：通过 `range_reader.py`（`h5py` + HTTP `206 Partial Content`）按需仅读取目标点与周边搜索窗口对应的 HDF5 压缩 chunk，无需下载整轨大文件；在服务器不支持或分片失败时自动回退至整文件下载，页面也支持手动切换 `download` 并勾选本地缓存。流量统计区分 Range 响应、失败 Range、重试/错误响应和整文件下载。
- **多日查询实时系统流量**：查询执行期间每秒显示从任务启动起整机网卡累计接收/发送字节，包含其他程序的网络流量；同时显示当前多日任务自身的累计读取量。
- **本地小补丁缓存（`data/patch_cache/`）**：通过 `patch_cache.py` 自动将每轨读取到的局部小窗口（`I05` / `LUT` / `QF` / `UNC` / `lat` / `lon` / `zenith`）无损压缩保存为 `.npz`（约 `100–200 KB / 轨`）。重复查询同一区域、缩小搜索半径或调整异常值过滤参数重算多日平均时直接命中缓存（**0 流量、秒级完成**）；侧边栏提供缓存数量/大小显示与一键清理按钮（`DELETE /api/cache/patches`）。
- **多日平均模式（单颗 VIIRS 卫星，最大 92 天）**：通过 `multiday.py` 将多日各轨次以最近邻像元（无插值平滑）对齐到局部地理网格；搜索半径最大 `500 km`，较大范围会自动降低网格密度并在结果中显示实际间距。逐日逐网格选取未异常轨次中的最低亮温，并内置**双层异常值剔除**（物理范围 `[-100, +60]°C` + `I05_quality_flags == 0` + 逐像元中位数/MAD 时序异常过滤；当某日最低轨次异常时自动回退至当日次低轨次）。结果同时展示中心像元多日均温、平均最低/最高像元及其精确坐标、2D 空间均温热力图及逐日异常剔除明细。
- **自动清理大体积文件**：使用 `download` 模式时，默认在分析完成后删除下载的 NetCDF-4 临时文件，也可在页面勾选保留缓存。

## 环境准备

1. 安装依赖（Python 3.10+）：

```bash
pip install -r requirements.txt
```

2. 配置 NASA Earthdata 凭据（免费注册：https://urs.earthdata.nasa.gov/）：

复制 `.env.example` 为 `.env` 并填写：

```ini
EARTHDATA_USERNAME=your_earthdata_username
EARTHDATA_PASSWORD=your_earthdata_password
```

也可直接配置系统环境变量或 `~/.netrc`（Windows 下为 `%USERPROFILE%\_netrc`）。

## 启动应用

```bash
python app.py
```

启动后在浏览器访问：

```
http://127.0.0.1:5004
```

## 运行单元测试

单元测试使用合成的 mock `xarray.Dataset` 与 Flask `test_client()`，不依赖网络连接：

```bash
pytest -v
```

## 项目结构

```text
├── app.py                # Flask 应用与 JSON API 路由
├── viirs_core.py         # NASA CMR 查询、配对、NetCDF-4 解析与多轨优选
├── storage.py            # SQLite 查询历史持久化
├── templates/index.html  # 单页前端界面
├── static/style.css      # 界面样式
├── static/app.js         # 前端交互逻辑
├── tests/test_viirs_app.py # 单元测试
├── requirements.txt      # Python 依赖
├── .env.example          # 环境变量示例
└── README.md             # 使用说明
```

## API 接口

- `GET /`：Web 页面
- `GET /api/health`：检查服务与 Earthdata 凭据配置状态（不返回密码）
- `POST /api/query`：提交查询参数 `{ lat, lon, date, mode, satellites, max_zenith, window_radius_km, fetch_mode, keep_files }`（`satellites` 支持 `noaa20` / `noaa21` / `snpp` 多选数组）
- `GET /api/history` / `GET /api/history/<id>` / `DELETE /api/history/<id>`：历史查询记录管理
- `PUT /api/history/<id>`：更新查询历史的名称与备注
