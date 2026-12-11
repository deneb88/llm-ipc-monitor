# llm-ipc-monitor 使用与配置手册

> 适用版本：2026-12-11（598 项测试通过、mypy strict）
> 本文覆盖：安装、配置逐项说明、三种启动方式、界面操作、双模型复核、故障排查。
> 术语见 [CONTEXT.md](../CONTEXT.md)，架构决策见 [docs/adr/](adr/)，架构图见 [docs/architecture/](architecture/)。

---

## 1. 它是什么

用一句自然语言描述要监测什么，系统把它变成 IP 摄像头的监测规则：实时显示画面与检测框，
条件成立时发微信通知。

两类监测：

| 类型 | 回答的问题 | 谁来判断 | 实测耗时 |
|---|---|---|---|
| **具象监测** | 画面里有没有这类东西 | 本机开放词表检测器（YOLO-World） | 约 82 ms / 帧（CPU, 640px） |
| **语义判断** | 当前情形是否满足某个条件 | 支持图片输入的模型 | 约 1.3–1.5 s / 次（`reasoning_effort=low`） |

判据两可的描述（门是否开着、有没有人摔倒）建议选**语义判断**——路由失败时宁可多花钱，不可静默漏报。

---

## 2. 安装

### 2.1 环境要求

| 项 | 要求 |
|---|---|
| 操作系统 | Windows / Linux / macOS |
| Python | 3.12+ |
| 摄像头 | RTSP，H.264 或 H.265 均可（系统解码后重编码为 JPEG，编码差异对浏览器透明） |
| 模型服务 | 任意 OpenAI 兼容接口，需支持图片输入（语义判断分支） |
| 磁盘 | 事件与截图存储按保留期估算，见 `retention_days` |

### 2.2 安装依赖

```bash
uv sync                        # 基础依赖
uv sync --group detector       # 本地检测器（拉 torch，数百 MB）
```

> ⚠️ `uv sync` 不带 `--group detector` **会把检测器依赖卸掉**。每次同步依赖都要带上它。

### 2.3 最小可运行

```bash
cp config.example.toml config.toml   # 然后填下面 3 组必填项
uv run python -m llm_ipc_monitor.serve
```

必填三组：

| 配置 | 说明 |
|---|---|
| `camera_url` | 摄像头 RTSP 地址 |
| `model_base_url` / `model_api_key` / `model_name` | 模型服务地址、凭据、模型名 |
| `notifier_sendkey` | 通知渠道凭据 |

不填检测器权重时，**具象监测分支不可用**，语义判断照常工作。

---

## 3. 配置逐项说明

配置文件为项目根目录的 `config.toml`（已被 `.gitignore` 忽略，**不要提交**）。
完整模板见 [config.example.toml](../config.example.toml)。

配置文件路径可用环境变量 `LLM_IPC_MONITOR_CONFIG` 覆盖。

> **没有默认值的项**：缺失时启动会明确报错并点名字段，不会静默回落。
> **有默认值的项**：不写就用默认值。

除直接编辑 `config.toml` 外，也可以在 Web 的「高级设置」页（`/settings`）里改全部项：
页面写入同级的 `config.overrides.toml`，只记录与基准不同的项，加载时覆盖层优先。
详见 [5.5 高级设置页](#55-高级设置页)。

### 3.1 监测行为

| 配置 | 默认 | 说明 |
|---|---|---|
| `poll_interval_seconds` | `10.0` | 语义判断分支的轮询间隔。**这是成本主开关**：10 秒 ≈ 8640 次/天 |
| `cooldown_seconds` | `300.0` | 同一目标在冷却期内不重复产生事件；模型在规则里给了冷却时以规则为准，此项兜底 |
| `reappear_seconds` | `10.0` | 目标消失多久后再出现才算「新事件」 |
| `monitor_duration_seconds` | `3600.0` | 单次监测默认时长；界面上有滑块可临时调整 |
| `retention_days` | `30` | 事件与截图保留天数，超期自动删除 |

### 3.2 视频

| 配置 | 默认 | 说明 |
|---|---|---|
| `camera_url` | **必填** | RTSP 地址。界面里也可维护多摄像头清单并切换 |
| `video_target_fps` | `10.0` | 产出帧率。**调高更跟手，代价是解码与 JPEG 编码 CPU** |
| `detector_device` | `"cpu"` | 检测器设备。有独立显卡可填 `cuda:0` |
| `detector_weights` | **必填**（仅具象监测） | YOLO-World 权重路径 |

> **延迟说明**：取帧按源帧率排空解码缓冲，实测端到端约 1 秒（用摄像头 OSD 时钟对照）。
> 若把 `video_target_fps` 提到 25，延迟可再降，但编码 CPU 上升约 2.5 倍。

### 3.3 模型

| 配置 | 默认 | 说明 |
|---|---|---|
| `model_base_url` | **必填** | OpenAI 兼容地址。**填 `…/v4` 或 `…/v4/chat/completions` 都行**，结尾的 `/chat/completions` 会被自动剥掉 |
| `model_api_key` | **必填** | 凭据。不区分本地/云——系统只认地址，不判断内外网 |
| `model_name` | **必填** | 模型服务里实际加载的模型名 |
| `model_reasoning_effort` | `"low"` | 推理强度：`none` / `low` / `medium` / `high`；空字符串表示不发送该参数 |
| `model_max_tokens` | `2560` | 画面判定单次生成上限；`0` 表示不限制 |
| `model_draft_max_tokens` | `10240` | **自然语言转规则**单独的上限，要比判定宽松——规则 JSON 很长 |
| `model_timeout_seconds` | `60.0` | 单次调用超时；超时会重试一次 |

> **为什么推理强度默认 `low`**：推理模型开着推理链会慢好几倍。实测同一画面
> `reasoning=407 token` 时 5713 ms，`low` 时 23–38 token、约 1.3–1.5 秒。
> 二分类判定不需要长推理。

### 3.4 二次复核

第一个模型判定成立、且边沿/冷却规则产生**事件候选**后，再把这一帧交给第二个模型独立判断；
两个都成立才落盘并通知。

| 配置 | 默认 | 说明 |
|---|---|---|
| `review_enabled` | `false` | 总开关。打开后必须配下面三项 |
| `review_model_base_url` | 无 | 复核模型的 OpenAI 兼容地址 |
| `review_model_api_key` | 无 | 复核模型凭据 |
| `review_model_name` | 无 | 复核模型名 |
| `review_min_confidence` | `0.0` | 复核模型自报置信度低于此值算否决 |
| `review_on_failure` | `"reject"` | 复核模型故障时：`reject` 否决 / `accept` 放行 |

**三条设计约束**：

1. **只在事件候选成立时复核**，不每帧都调。边沿 + 冷却已把频率压到「每个目标每个冷却窗口最多一次」。
2. **复核否决会消耗掉这次冷却窗口**。否则目标一直在场时，每帧都会触发一次复核调用。
3. **`reject` 策略下，复核模型挂了会挡掉所有事件**。日志会刷 `[review] 复核模型调用失败`。
   头几天建议盯着；不放心就改 `accept`。

复核模型建议用**不同厂商**，判断才真正独立。参考组合：主模型本地 + 复核云端，或反过来。
推理强度、生成上限、超时都复用主模型那一组。

### 3.5 通知

| 配置 | 默认 | 说明 |
|---|---|---|
| `notifier_kind` | `"serverchan"` | 渠道类型。一期只实现 `serverchan`，未知值启动时报错 |
| `notifier_sendkey` | **必填** | Server酱 SendKey |
| `notifier_endpoint` | `"https://sctapi.ftqq.com"` | 服务地址。Server酱³ 填 `https://sctapi.ft07.com` |
| `notifier_timeout_seconds` | `10.0` | 通知请求超时 |
| `fault_notify_kinds` | `["video_offline"]` | **哪些故障推微信**，其余只落日志 |

**Server酱接口事实**（依据 2026-07 官方文档）：`POST {端点}/{SendKey}.send`，
参数 `title`（必填、不能含换行）与 `desp`（可选、支持 Markdown），返回 JSON 的 `code` 为 0 即成功。
SendKey 以 `sctp` 开头时端点不同，为 `https://{uid}.push.ft07.com/send/{SendKey}.send`。

#### 文案模板

六个模板全部可改，用 `str.format` 的命名占位符；模板里要写字面花括号请写 `{{` `}}`。

| 配置 | 默认 | 可用占位符 |
|---|---|---|
| `notify_event_title` | `监测触发：{rule_name}` | `{rule_name}` |
| `notify_event_body` | 四行中文（时间/任务/置信度/描述） | `{time}`（可读格式）、`{timestamp}`（原始值）、`{rule_name}`、`{confidence}`、`{description}` |
| `notify_image_label` | `画面` | — |
| `notify_fault_title` | `监测故障：{kind}` | `{kind}` |
| `notify_stop_title` | `监测已停止：{rule_name}` | `{rule_name}` |
| `notify_stop_body` | 监测时长用尽提示 | `{duration}` |

### 3.6 图床

通知里带截图需要公网可访问的图片地址。图床**必须是你自己控制的私有存储**。

| 配置 | 默认 | 说明 |
|---|---|---|
| `image_host_kind` | `"http_put"` | `http_put` 或 `aliyun_oss` |
| `image_host_url` / `image_host_token` | 无 | `http_put` 时的上传地址与 Bearer 凭据 |
| `oss_access_key_id` / `oss_access_key_secret` | 无 | `aliyun_oss` 时填写 |
| `oss_region` / `oss_bucket` | 无 | 例：`cn-shanghai` / 你的桶名 |
| `oss_prefix` | `""` | 对象前缀 |
| `oss_presign_expires` | `86400` | 预签名链接有效期（秒） |
| `crop_before_send` | `false` | 送模型前是否只发裁剪小图 |

> **裁剪只对具象监测生效**：语义判断没有检测框，裁剪无从谈起。
> 但**通知截图**走另一条路：默认推送整幅画面 + 检测框。

### 3.7 存储

| 配置 | 默认 | 说明 |
|---|---|---|
| `storage_path` | 系统临时目录 | 事件、截图、任务、摄像头清单都在这里 |
| `retention_days` | `30` | 超期自动删除 |

> **默认临时目录重启即丢**，但保留期是 30 天——两者矛盾。要长期保留必须手动改路径。

目录结构：

```
<storage_path>/
├── tasks.json              任务状态
├── cameras.toml            摄像头清单（含凭据）
└── events/
    └── <时间戳>-<任务名>-<随机>/
        ├── event.json      事件记录
        └── frame.bin       截图（JPEG）
```

### 3.8 页面行为

| 配置 | 默认 | 说明 |
|---|---|---|
| `stop_when_no_viewer` | `true` | 所有页面关闭后自动停止监测 |
| `viewer_grace_seconds` | `15.0` | 宽限期。刷新页面不会误停；多标签页关一个也不会停 |

---

## 4. 启动方式

### 4.1 前台（推荐日常使用）

```powershell
cd <项目根>
$env:LLM_IPC_MONITOR_HOST = '0.0.0.0'
uv run python -m llm_ipc_monitor.serve
```

- 窗口不能关，关=停服务
- `Ctrl+C` 停止
- 日志直接打在窗口里
- 默认只监听 `127.0.0.1`；要给局域网用必须设 `LLM_IPC_MONITOR_HOST=0.0.0.0`

环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `LLM_IPC_MONITOR_HOST` | `127.0.0.1` | 监听地址 |
| `LLM_IPC_MONITOR_PORT` | `8000` | 监听端口 |
| `LLM_IPC_MONITOR_CONFIG` | `config.toml` | 配置文件路径 |

### 4.2 分离进程（不占终端，无守护）

```powershell
$env:LLM_IPC_MONITOR_HOST = '0.0.0.0'
Start-Process -FilePath 'uv' -ArgumentList 'run','python','-m','llm_ipc_monitor.serve' `
  -WorkingDirectory '<项目根>' -WindowStyle Hidden `
  -RedirectStandardOutput '<项目根>\data\service.out.log' `
  -RedirectStandardError  '<项目根>\data\service.err.log'
```

- 不占终端，关 Qoder/关终端都不影响
- **崩溃后没人重启**，只能从页面或日志发现
- 停止：`Stop-Process -Id <PID> -Force`

### 4.3 计划任务（真正可靠，需自行创建）

能做到前两种做不到的三件事：开机自启、崩溃后自动重启、不依赖任何会话。

> 本项目不自动创建计划任务。需要时请自行配置，并注意任务身份使用 S4U + 隐藏窗口。

### 4.4 只验证链路、不接真实设备

```bash
uv run python -m llm_ipc_monitor.demo
```

用全假实现跑通「视频源 → 判定 → 事件 → 通知」一次。

---

## 5. 界面

访问 `http://<主机>:8000`。

| 区域 | 内容 |
|---|---|
| **左上** | 实时画面 + 检测框；任务运行时加蓝框与「运行中 · 任务名 · 类型」横幅 |
| **右上** | 监测状态 / 任务列表 / 新建监测 / 摄像头清单 / 模型服务配置 |
| **左下** | 运行日志（逐帧检测、模型调用与耗时、复核、事件、通知），可下载 txt |
| **右下** | 事件记录流，每条带截图缩略图 |

### 5.1 新建监测

1. 写一句话，例如「监测木椅旁边是否出现鞋子」
2. 选类型：**具象监测**（检测器找目标）或**语义判断**（模型看情形）
3. 拉监测时长滑块（默认 1 小时，可到无限长）
4. 点「开始监测」

模型解析后直接启用，不试跑。**如果需求表达不了，会明确拒绝并给出最接近的方案**，且不会创建任何规则。

### 5.2 任务管理

- 运行中：**停止**
- 已停止 / 未恢复：**恢复**（按原规则原时长重跑）
- 任意状态：**删除**（两步确认；删除运行中任务会同时停监测）

同一时刻只允许一个任务。

### 5.3 摄像头

- 下拉选择即切换；切换会停掉正在跑的任务（监测目标变了）
- 批量添加：每行一条 `名称|rtsp地址`
- 地址一律脱敏显示

### 5.4 日志与事件

- 日志按来源着色：`[session]` `[model]` `[review]`（黄=通过/红=否决）`[notifier]` `[fault]` `[video]` `[detector]`
- 「下载」导出后端保留的全量日志（最近 500 条）
- 事件流每 5 秒刷新，缩略图来自本地事件目录

### 5.5 高级设置页

右上角「高级设置 →」进入 `/settings`，覆盖 `config.toml` 里的全部配置项，按八组排列：
监测行为、主模型、二次复核、通知、通知文案、图床、检测器与视频、存储与页面。

写回规则：

- 修改写入与 `config.toml` 同级的 **`config.overrides.toml`**，只记录与基准不同的项；
  手写的 `config.toml`（含注释与顺序）永远不被改动。
- 把某项改回 `config.toml` 里的值 = 撤销该项覆盖；某文件为空时自动删除覆盖文件。
- 「撤销所有覆盖」直接删除 `config.overrides.toml`，全部回落到基准配置。
- `config.overrides.toml` 已被 `.gitignore` 忽略，里面可能有你通过页面改写的新密钥，**不要提交**。

密钥显示规则：`model_api_key`、`review_model_api_key`、`notifier_sendkey`、`oss_access_key_id`、
`oss_access_key_secret`、`image_host_token`、`camera_url` 从不回显，页面只显示「已设置」；
输入框留空表示不修改，填了新值才替换。

生效时机：**所有配置项都需要重启服务后生效**（适配器在启动时构建）。页面上保存后只做落盘，
不会热重载。重启方式见第 4 节。

页面之外仍可直接编辑 `config.toml` 或 `config.overrides.toml`；两者同时存在时覆盖层优先。

---

## 6. 日志怎么读

一次正常的事件，日志顺序大致是：

```
[detector] 检测 'a potted plant' → 2 个目标，86 ms
[session]  命中但被边沿/冷却规则抑制，不产生事件      ← 目标一直在场
[model]    送 1 帧给模型判定：判断画面中是否有……
[model]    模型回复 matched=True 置信度 0.90（1496 ms，tokens(prompt=463,out=72,推理=38)）：……
[review]   通过：置信度 0.87，画面中有一把木质椅子……    ← 二次复核（黄）
[notifier] 截图已上传（整幅画面 + 2 个检测框，N 字节）
[notifier] 通知已投递：监测触发：木椅旁鞋子
[session]  事件成立并已通知：木椅旁鞋子 置信度 0.90
```

常见非错误信息：

| 日志 | 含义 |
|---|---|
| `命中但被边沿/冷却规则抑制` | 目标一直在场，还没到下一次冷却窗口，属正常 |
| `未命中（判定 N ms）` | 每秒最多一条，避免刷屏 |
| `复核模型调用失败` | **红色**，会导致事件被挡（`reject` 策略下） |
| `模型调用第 N 次失败，重试` | 瞬时问题，重试通常能成功 |
| `判定输出不可用，重试一次（finish=…）` | 模型返回空或半截 JSON，正在重试 |

---

## 7. 故障排查

### 7.1 启动类

| 现象 | 原因与处理 |
|---|---|
| `配置项 xxx 未设置` | 该配置无默认值，必须填。报错会点名 |
| `不支持的通知渠道 notifier_kind='xxx'` | 一期只实现 `serverchan` |
| `地址已被占用 (WinError 10048)` | 换端口：`$env:LLM_IPC_MONITOR_PORT='8011'` |
| `未安装 ultralytics` | `uv sync --group detector`（`uv sync` 会卸掉可选组） |
| `检测器权重加载失败` | 检查 `detector_weights` 路径 |

### 7.2 画面类

| 现象 | 原因与处理 |
|---|---|
| 画面离线跳变 | 先看 ping 丢包；其次看摄像头编码器是否被其他服务抢占（如定时全分辨率抓图） |
| 画面延迟大 | 解码缓冲积压。系统已按源帧率排空，若仍高，可把 `video_target_fps` 调高 |
| 切换摄像头后画面不更新 | 已修（分离连接 + 自动重连）。若仍出现，刷新页面 |
| 检测框错位 | 已修（按 `object-fit: contain` 的真实画面区域换算）。摄像头比例变化后若复现请报 |

### 7.3 模型类

| 现象 | 原因与处理 |
|---|---|
| 判定很慢（数秒到数十秒） | 推理链太长。调低 `model_reasoning_effort` |
| `模型返回的内容无法解析为 JSON` | 看诊断字段：`finish=length` → 调大 `model_max_tokens`；`content_len=0` + 推理很少 → 模型服务侧问题 |
| 创建任务 502 | 模型没有给出可用规则，`detail` 里带原因 |
| 复核一直否决 | 复核模型判断标准与主模型不一致；先看 `[review]` 的描述内容 |

### 7.4 通知类

| 现象 | 原因与处理 |
|---|---|
| 收不到微信 | 看 `[notifier]` 日志；确认 SendKey 与 `notifier_endpoint` 匹配 |
| 通知没图 | 图床未配置或上传失败，已降级为纯文字；日志有 `图床上传失败` |
| 被错误识别轰炸 | 打开二次复核；或提高置信度滑块；或拉长冷却 |

### 7.5 故障告警策略

默认**只有摄像头离线推微信**，模型不可用等只落日志。

理由：模型故障多为瞬时问题，重试后大多自愈；摄像头离线意味着监测已经失效，值得打扰。

要改：`fault_notify_kinds = ["video_offline", "model_unavailable", ...]`

---

## 8. API 一览

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/` | 单页界面 |
| GET | `/settings` | 高级设置页 |
| GET | `/video.mjpg` | MJPEG 实时画面 |
| GET | `/api/status` | 摄像头在线、运行任务、命中统计、默认时长 |
| GET/POST | `/api/config` | 读取/更新模型服务与裁剪开关（密钥不回显，写回覆盖层） |
| GET | `/api/settings` | 全部配置项（元数据 + 生效值；密钥只报是否已设置） |
| POST | `/api/settings` | 整表保存，写 `config.overrides.toml`，重启生效 |
| DELETE | `/api/settings/overrides` | 删除覆盖层，回落到 `config.toml` |
| GET | `/api/tasks` | 任务列表（含状态、类型标签） |
| POST | `/api/tasks` | 自然语言创建任务 |
| POST | `/api/tasks/{id}/stop` | 停止 |
| POST | `/api/tasks/{id}/restore` | 恢复 |
| DELETE | `/api/tasks/{id}` | 删除（运行中的会一并停监测） |
| GET/POST | `/api/cameras` | 摄像头清单 |
| POST | `/api/cameras/batch` | 批量添加 |
| POST | `/api/cameras/select` | 切换 |
| DELETE | `/api/cameras/{name}` | 删除 |
| GET | `/api/events` | 最近事件列表 |
| GET | `/api/events/{id}/thumb` | 事件截图 |
| GET | `/api/logs` | 日志（支持 `since` 增量） |
| GET | `/api/logs/download` | 下载日志 txt |
| WS | `/ws/boxes` | 当前帧检测框快照 |
| WS | `/ws/logs` | 日志流 |
| WS | `/ws/presence` | 页面存在心跳（用于关页自动停） |

---

## 9. 安全与隐私

**一期没有访问控制。** 界面与接口不做登录鉴权，监听地址由 `LLM_IPC_MONITOR_HOST` 决定。
局域网任何设备扫到端口即可查看画面与事件。这是有意为之的取舍，见 [ADR-0003](adr/0003-no-web-access-control.md)。

**画面会去哪里**：系统没有出网闸门。图片是否离开内网，完全取决于你填的
`model_base_url` 与图床地址。界面上会标注地址属于内网还是外网，但那只是提示，不是拦截。
见 [ADR-0002](adr/0002-single-openai-compatible-endpoint.md)。

**凭据**：全部在 `config.toml`（已 gitignore）与 `cameras.toml`（已 gitignore）。
日志与接口都不回显密钥。

**用免费模型做复核前务必确认**：部分平台的免费变体要求允许用输入训练模型。
送的是家庭/婴儿画面时，这一点必须先确认。

---

## 10. 性能参考（本机实测）

测试机：AMD 5700G + Tesla V100 16GB（被模型服务占用 15.6GB）+ 海康 640×360 子码流。

| 指标 | 实测 |
|---|---|
| YOLO-World 检测 | 82 ms / 帧（CPU, imgsz=640） |
| 本地模型判定 | 1.3–1.5 s（1 帧, `reasoning_effort=low`） |
| OpenRouter 免费模型 | 文本 1.3 s，图片 2.6 s（经代理） |
| 画面端到端延迟 | 约 1 秒（摄像头 OSD 时钟对照） |
| 解码缓冲积压 | 6 帧（原 87 帧） |
| 服务内存占用 | 约 90 MB |
| CPU（取帧 + 编码 10fps） | 约 3% 单核 |

---

## 11. 已知限制

- **规则直接启用、不试跑**。命中统计只能发现「完全不命中」，发现不了「命中但判错」。
- **单路单任务**。同一时刻只有一个监测任务。
- **不支持区域划定、时段、多路摄像头**（一期范围，见 [规格](specs/2026-12-10-llm-ipc-monitor-mvp.md)）。
- **语义判断没有原生检测框**。规则带 `box_query` 时会在事件成立时补画一次。
- **裁剪只对具象监测生效**。
- **降本手段可能失效**：画面一直有变化（树影、宠物走动）时，画面变化检测几乎不触发。
- **默认存储是临时目录**，重启即丢。

---

## 12. 开发

```bash
uv run pytest -q     # 598 项测试，不连任何真实设备
uv run mypy src      # 类型检查（strict）
```

测试全部使用 `adapters/fakes.py` 的替身，换摄像头、模型、通知渠道、图床都不需要改核心逻辑。