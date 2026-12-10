# the-watchman

内网 Web 监测系统：在网页上用一句自然语言说"要监测什么"，系统把它转成监测规则，
实时显示画面、检测框与监测状态，条件成立时发微信通知。

> ⚠️ **默认没有访问控制。** 界面与接口不做登录、不做鉴权，监听地址由 `WATCHMAN_HOST`
> 决定（默认只监听本机 `127.0.0.1`）。画面是家庭影像，部署到局域网或公网前请自行确认
> 暴露范围。这是有意为之的一期取舍，见 [docs/adr/0003](docs/adr/0003-no-web-access-control.md)。

## 它解决什么

- 把"要监测什么"从写死的代码变成一句话
- 让监测过程可见：画面、检测框、命中统计、规则是否失效都在界面上
- 通知克制：边沿触发 + 冷却，同一目标不刷屏；系统自己坏了、监测自己停了也会告警

## 两类监测

| 类型 | 回答的问题 | 谁来判 |
|---|---|---|
| 具象监测 | 画面里有没有这类东西（例：一只黑色的猫） | 本机开放词表检测器 |
| 语义判断 | 当前情形是否满足某个条件（例：婴儿是否有危险姿势） | 模型看多帧时序窗口 |

一期由使用者在界面上用开关显式选择类型，系统不做自动路由。判据两可的描述建议选语义判断——
路由失败时宁可多花钱，不可静默漏报。

## 快速开始

```bash
uv sync
cp config.example.toml config.toml    # 填好后再启动
uv run python -m the_watchman.serve
```

打开 `http://127.0.0.1:8000`。

需要装检测器时（会拉 torch，体积较大）：

```bash
uv sync --group detector
```

## 配置

所有内网特定信息都是配置项，代码与默认值里不出现任何指向特定环境的值。
完整清单见 [config.example.toml](config.example.toml)，要点：

| 配置项 | 说明 |
|---|---|
| `camera_url` | RTSP 地址，H.264 编码 |
| `model_base_url` / `model_api_key` / `model_name` | 模型服务地址、凭据与模型名。走 OpenAI 兼容接口，**系统不区分本地与云** |
| `detector_weights` | 开放词表检测器权重路径（YOLO-World） |
| `image_host_url` / `image_host_token` | 私有图床。**必须是你自己控制的存储，不要用公开图床** |
| `notifier_sendkey` / `notifier_endpoint` | 通知渠道凭据与服务地址 |
| `storage_path` | 事件与截图存放位置，默认系统临时目录（重启即丢） |

### 关于画面去向

系统**没有出网闸门**。画面是否离开你的网络完全取决于你填的 `model_base_url` 与
`image_host_url`。界面上会显示当前模型服务地址属于内网还是外网，但那只是提示，不是拦截。
详见 [docs/adr/0002](docs/adr/0002-single-openai-compatible-endpoint.md)。

## 一期不做

区域划定、时段、多任务并行、多路摄像头、误报/漏报标记、Web 访问控制、自动分支路由、
规则试跑、非 RTSP 输入、视频片段存储。

## 已知风险

- **规则直接启用、不试跑。** 界面的命中统计只能发现"完全不命中"，发现不了"命中但判错"。
- **裁剪只对具象监测生效。** 语义判断分支没有检测框，通知图片是全画面。
- **降本手段可能失效。** 画面一直有变化（树影、宠物走动）时，画面变化检测几乎不触发。
- **默认存储路径是临时目录**，但保留期默认 30 天——要长期保留必须手动改路径。

## 开发

```bash
uv run pytest -q      # 测试
uv run mypy src       # 类型检查（strict）
uv run python -m the_watchman.demo   # 用假实现跑通一次完整链路
```

术语表见 [CONTEXT.md](CONTEXT.md)，规格见 [docs/specs/](docs/specs/)，
架构决策见 [docs/adr/](docs/adr/)。

## 许可证

[MIT](LICENSE)
