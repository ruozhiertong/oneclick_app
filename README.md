# 一键出图 · 独立应用

从「小詹AI」TEMU 铺货软件中提取的**一键出图**功能，独立运行，不依赖原项目、不需要授权服务器、不消耗原项目积分。

## 这是什么

一次生成一整套异形抱枕商品图，**两阶段生图**保证同组一致性：

| 阶段 | 产物 | 方式 |
|---|---|---|
| 1 | `standard.png` 白底基准图 | 文生图，全组唯一参考图 |
| 2 | 6 张场景图 | 以 `standard.png` 为参考图生图（人物/场景/近景变化） |
| 本地 | `03_size` 40cm 尺寸图、`06_multiview` 正反面图 | 由 `standard.png` 本地合成，**零漂移、不花积分** |
| 后处理 | 顶部胶囊徽章、尺寸箭头、SIZE NOTE | 本地绘制 |
| 文案 | `标题.txt` / `全部标题.txt` | 中文商品标题 + 规则校验 |
| 归档 | `日期_批次_NN组_NNN.png` | 统一重命名 |

一致性来自三道锁：**唯一参考图** + **提示词锁**（印花/轮廓/比例）+ **本地派生零漂移**。

## 快速开始

```bash
cd oneclick_app

# 1) 离线试跑 —— 不调用任何 API，用占位图跑通全流程
python app.py run --mock --groups 2 --out ./output

# 2) 接入真实图像 API
cp config.example.json config.json     # 填入 base / api_key
python app.py doctor --config config.json    # 先检查配置与连通性（不消耗额度）
python app.py run --config config.json --group pets --groups 3 --out ./output

# 3) 打开网页界面（界面内也有「接口设置」可改 base/key 并测试连接）
python app.py serve --port 8765
```

依赖：`pip install -r requirements.txt`（Python 3.8+）。Web 界面只用标准库 `http.server`，无需额外 web 框架。

## 命令

| 命令 | 作用 |
|---|---|
| `python app.py run` | 生成商品图 |
| `python app.py prompt` | 只打印提示词，不出图（`--json` 可导出） |
| `python app.py groups` | 列出 12 个主题分组 |
| `python app.py title` | 打印标题生成提示词 |
| `python app.py doctor` | **检查 API 配置与连通性（只发 GET，不消耗额度）** |
| `python app.py serve` | 启动本地网页界面 |

### base 地址怎么填

`base` 填 **API 根地址**，例如 `https://your-relay.example.com/v1`。程序会自动归一化，
所以直接粘完整地址也能用：

| 你填的 base | 程序实际请求 |
|---|---|
| `https://host/v1` | `https://host/v1/images/generations` |
| `https://host` | `https://host/v1/images/generations` |
| `https://host/v1/chat/completions` | `https://host/v1/images/generations`（自动去掉后缀） |
| `https://host/v1/images/generations` | `https://host/v1/images/generations`（自动去掉后缀） |

若你的服务端点不在 `/images/generations`，用 `endpoint` 覆盖（支持相对路径或完整 URL）：

```json
"backend": { "endpoint": "/v1/images/generate" }
```

排查 404 时的顺序：

```bash
python app.py doctor --config config.json
```

它会打印「Base 输入 / Base 实际 / 生成端点 / 编辑端点 / 网络」，并对 `/models` 与 API 根各发一次
GET 请求。**这一步不出图、不计费**，能直接区分「地址写错」和「Key 不对」。

### 「下载图片失败 / Connection reset by peer」

生图成功、但把图片从 CDN 拉回来时连接被重置——**图片 CDN 是与 API 不同的另一台机器**，
它才是最容易出问题的环节。按下面的顺序处理，第一招通常就能根治：

**① 用 `b64_json`（默认，推荐）。** 让图片字节直接随 JSON 返回，**根本不连接 CDN**，
从源头上避开握手重置。这是 `config.json` 的默认值：

```json
"backend": { "response_format": "b64_json" }
```

若网关忽略该字段仍只返回 URL，程序会自动改用下载兜底；若网关完全不支持 b64，
可显式改回 `"url"` 再配合下面的代理方案。网页界面对应「图片返回方式」下拉框。

**② 三层 HTTP 传输回退。** 下载模式下程序内置 urllib → requests → curl 三层传输，
使用不同的 TLS 栈与 IPv4/IPv6 路由，任一层通即可。

**③ 代理 / 单独定位：**

```bash
# 单独测这台 CDN 主机是否可达（不消耗额度）
python app.py doctor --config config.json --download-check "https://cdn.example.com/xxx.png"

# 走代理再试（最常见的解法）
python app.py run --config config.json --proxy http://127.0.0.1:7890 --groups 1
```

网页界面里对应「接口设置 → HTTP 代理」和「测试图片地址」两个入口。
如果连 API 主机本身也不通，多半是本机 IPv6 半通导致的，可临时关闭 IPv6 或改用代理。

| 现象 | 原因 | 处理 |
|---|---|---|
| `Connection reset by peer` | CDN 主机被重置 | 用 `b64_json` 免下载；或填 `proxy`；或用 `--download-check` 定位 |
| `下载图片失败: 返回的不是图片` | CDN 返回了 HTML 错误页 | 代理/鉴权问题，检查 `api_key` 是否对 CDN 生效 |
| `下载图片失败: HTTP 403` | CDN 拒绝访问 | 同上 |
| `图像 API 返回 HTTP 404` | base 地址写错 | 跑 `doctor` 看「Base 实际」 |

### 独立上传地址 / 异步任务 / 幂等

对接 magic·art 这类网关时，下面几项按文档语义做了适配：

- **公开上传**：`upload_base` 配置独立上传主机（如 `https://uploads.example.com`）。
  参考图会先免 Key POST 到 `/v1/images/uploads` 拿到公开 URL，再放进
  `/v1/images/edits` 的 `images[].image_url`；该端点不可用时自动回退到 multipart 直传。
- **异步任务**：若生图返回 `request_id` 而没有图片，程序按 `status_url` 轮询
  `/v1/images/tasks/{id}`，识别 `queued/running/completed/failed/cancelled` 状态，
  同步与异步返回都能处理。
- **幂等键**：每次请求带 `Idempotency-Key`，网络重试不会重复计费。
- **分辨率 / 比例**：`resolution`（1k/2k/4k）与 `aspect_ratio`（如 3:4）为可选字段，
  配置后才发送，适配 Banana 等模型。

```json
"backend": {
  "response_format": "b64_json",
  "upload_base": "https://uploads.example.com",
  "resolution": "1k",
  "aspect_ratio": "3:4"
}
```

`run` 常用参数：

```bash
--group pets          # 主题分组（pets/fantasy/ocean/festive/nature_cosmos/retro_trend/shaped_objects/fruits_food/flowers_plants/dinosaurs/insects/music_instruments）
--groups 3            # 生成几组
--count 9             # 每组张数 7-10
--seed 42             # 随机种子，相同种子结果完全可复现
--size-cm 40          # 尺寸图标注的最长边厘米数
--category pillow-shape   # pillow-shape / backdrop-gen / socks
--upgrade full_bleed,subject_is_pillow,smooth_contour   # 提示词增强开关
--mock                # 离线占位图试跑
--no-rename           # 保留槽位文件名（standard.png / 01_scene.png ...）
--base https://host/v1    # 图像 API 根地址（覆盖 config.json）
--api-key sk-xxx         # 图像 API Key
--model gpt-image-1      # 图像模型名
--endpoint /v1/images/generations   # 自定义生图端点
--proxy http://127.0.0.1:7890       # HTTP 代理（图片 CDN 连不上时用）
--response-format b64_json          # 图片返回方式，默认 b64_json（免下载）
--upload-base https://uploads.example.com  # 独立公开上传地址（免 Key 上传参考图）
--resolution 1k --aspect-ratio 3:4  # 可选：分辨率档位与画面比例
```

## 输出结构

```
output/20261209_001/
├── 全部标题.txt
├── 第01组_柯基幼犬·圆润幼年款/
│   ├── 20261209_001_01组_001.png   场景
│   ├── 20261209_001_01组_002.png   场景
│   ├── 20261209_001_01组_003.png   40cm 尺寸图
│   ├── 20261209_001_01组_004.png   人物
│   ├── 20261209_001_01组_005.png   人物
│   ├── 20261209_001_01组_006.png   正反面图
│   ├── 20261209_001_01组_007.png   近景
│   ├── 20261209_001_01组_008.png   俯视
│   ├── 20261209_001_01组_009.png   标准图（基准）
│   ├── standard_prompt.txt         该组完整标准图提示词
│   └── 标题.txt
└── 第02组_.../
```

任务**可断点续做**：完成的槽位记录在 `.completed.json`，重跑时跳过已完成的图。

## 图像后端

配置里的 `backend.kind` 决定用什么出图：

| kind | 说明 |
|---|---|
| `openai-compat` | 任何 OpenAI 兼容图像接口。`POST /v1/images/generations`（文生图）、`POST /v1/images/edits`（图生图，multipart），支持同步返回或异步 `request_id` 轮询 `/v1/images/tasks/{id}` |
| `hunyuan` | 调用本地 WorkBuddy 技能 `hunyuan-image-nowm`（腾讯混元，无水印）。需传入 `tempToken`（文生图）或 JWT（图生图） |
| `command` | 外部命令，提示词写入 stdin/文件、图片输出到 `ONECLICK_OUTPUT` |
| `mock` | 离线占位图，不联网、不花钱，用于验证流水线 |

配置示例见 `config.example.json`。也可用环境变量 `ONECLICK_IMAGE_BASE` / `ONECLICK_IMAGE_API_KEY`。

## 跨平台说明

Windows / macOS / Linux 均可运行，无需改动代码：

- **字体**：原项目硬编码了 `C:\Windows\Fonts\arialbd.ttf`，在 macOS/Linux 上会导致徽章与
  `SIZE NOTE` 退化成极小的点阵字体。本应用改为按顺序探测系统字体
  （Windows Arial → macOS `/System/Library/Fonts/Supplemental/Arial Bold.ttf` →
  Linux DejaVu / Liberation），全部缺失时才用 Pillow 内置字体兜底。
  Windows 上仍优先使用原路径，因此输出与源码**逐像素一致**。
- **Pillow 版本**：兼容 9.0 及以上。`Image.Transpose` / `Image.Resampling` 在 9.1 才引入，
  代码里做了兼容取值。
- **中文路径**：所有图片读写走 `np.fromfile` / `imdecode`，不会因中文目录而失败。

## 提示词增强开关

默认输出**与原项目源码逐字一致**的提示词。需要修掉「白边」「锯齿轮廓」时打开对应开关：

| 开关 | 作用 |
|---|---|
| `full_bleed` | 全幅印花：禁止米白布边、法兰、滚边，印花即产品 |
| `subject_is_pillow` | 动物即抱枕：剪裁边=动物轮廓，毛色到缝线 100% 周长，零白边 |
| `smooth_contour` | 平滑轮廓：禁 scalloped/sawtooth/zigzag 等锯齿边，只有长弧与圆角过渡 |

```bash
python app.py run --upgrade full_bleed,subject_is_pillow,smooth_contour
```

## 目录结构

```
oneclick_app/
├── app.py                    命令行入口
├── webui.py                  本地 Web 服务（标准库）
├── web/index.html            网页界面
├── config.example.json       配置模板
├── oneclick_pillow/
│   ├── prompt_data.py        从源码 AST 提取的提示词常量（自动生成，勿手改）
│   ├── theme_data.json       主题库数据（12 分组 × 主体 × 10 风格）
│   ├── prompts.py            提示词拼装（复刻 pillow_gen.py）
│   ├── themes.py             主题选择与轮廓分配
│   ├── backends.py           图像后端（4 种）
│   ├── transport.py          HTTP 传输层（urllib/requests/curl 三栈回退）
│   ├── imaging.py            本地合成：抠图/尺寸图/正反面/徽章
│   ├── titles.py             标题生成、清洗、校验
│   └── pipeline.py           两阶段编排与断点续做
└── tools/
    ├── extract_prompt_data.py   从源码重新提取提示词常量
    └── extract_theme_data.py    从源码重新提取主题数据
```

## 与原项目的差异

**保留**：两阶段生图、轮廓蓝图（11,520 种组合）、提示词原文、本地合成、尺寸标注、标题规则、断点续做。

**剥离**（原项目特有，与出图无关）：

- 授权校验 `license_gate` / 积分校验 `credits_gate`
- 预扣-结算-退款计费链 `_precharge` / `_settle` / `_refund`
- 上架发布 `_publish_pillow` 与 Temu 平台对接
- 账号级主题预留账本（SQLite），改为种子随机，同种子可复现
- 标题改由本地规则生成（原项目调用授权的视觉模型接口）

**新���**：可插拔图像后端、网页界面、离线 mock 模式、提示词增强开关。

## 从源码重新提取

常量与主题数据都是从原项目源码用 AST 解析提取的，不是手抄。原项目更新后可重新生成：

```bash
python tools/extract_prompt_data.py    # -> oneclick_pillow/prompt_data.py
python tools/extract_theme_data.py     # -> oneclick_pillow/theme_data.json
```

> 注意：`tools/` 下的脚本依赖原项目源码目录（`../../`），独立部署后无需再跑；生成的文件已随应用打包。

## 标题生成

默认用主题信息按规则拼装一条合规标题（保证 `标题.txt` 永远有内容）。

若接入了视觉模型，可用 `python app.py title --category pillow-shape` 取出与原项目**逐字一致**的标题提示词（`listing_api.py:5762-5773` 原文），看图生成后用 `--title` 传入即可：

```python
from oneclick_pillow import titles
ok, msg = titles.validate("1PC 2D FLAT ...，2D平面款", "pillow-shape")
```

规则：ASCII 算 1 字符、中文算 2 字符，上限 125；抱枕以 `1PC 2D FLAT ` 开头、必含「抱枕」「2D平面款」；禁用词含仿真/环保/LED/货号/SKU/材质/填充/毛绒等。
