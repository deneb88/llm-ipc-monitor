# llm-ipc-monitor 架构视图

- 生成日期：2026-12-10
- 状态：**当前实现**（不是目标态）
- 路由：`system-modeler`（结构）+ `flow-visualizer`（数据流）+ `deployment-topology-analyzer`（部署）
- 格式：Mermaid（遵循项目既定的图表偏好）

三张图各回答一个问题，不合并：

| 文件 | 回答的问题 | 视图层级 |
|---|---|---|
| `01-layers.mmd` | 代码怎么分层、谁依赖谁 | L3 组件 |
| `02-runtime-flow.mmd` | 一帧画面从进来到变成微信通知经过什么 | 运行时序列 |
| `03-deployment.mmd` | 东西跑在哪、跨哪些网络边界 | 运行时拓扑 |

## 证据来源

| 结论 | 证据 | 置信度 |
|---|---|---|
| 模块清单与依赖 | `src/llm_ipc_monitor/**/*.py` 的 import（31 个模块，2935 行） | 高 |
| 5 个适配器协议 | `adapters/protocols.py` | 高 |
| 核心逻辑可脱离外部依赖 | `adapters/fakes.py` + `tests/` 里 462 项测试均不连真实设备 | 高 |
| 帧分发与源切换 | `hub.py` 的 `subscribe()` / `set_source()` | 高 |
| 事件语义 | `events.py` 的边沿/冷却/重现三条规则 | 高 |
| 服务端口与监听 | `serve.py` 的 `LLM_IPC_MONITOR_HOST` / `LLM_IPC_MONITOR_PORT` | 高 |
| 防火墙放行范围 | `llm-ipc-monitor 8000 (LAN)`，限定内网网段 | 高 |
| 模型服务能力 | `/health` 返回 `images: true`、`max_context: 153600` | 高 |
| GPU 占用 | `nvidia-smi`：V100 16GB，Strata 占 15590 MiB | 高 |
| 摄像头编码与分辨率 | ISAPI `/Streaming/channels/102` + OpenCV 实测 | 高 |
| 编码器竞争 | `hikvision_event_service.py` 每 1s 抓 channel 101；解码错误类型为参考帧丢失 + 码流损坏 | **中**（强相关，未做停服务对照实验） |

## 假设与未验证项

- **编码器竞争是摄像头离线的根因**——证据强烈（TCP + 0% 丢包下出现码流损坏），但**尚未做"停掉 WSL 抓图服务再对比离线率"的判别实验**。图上用虚线注记标为约束而非结论。
- 语义判断分支用多帧时序窗口，但当前 `session.py` 每帧只送 1 帧；多帧窗口在规格里已定，实现尚未接上。
- `.70` 摄像头已在清单外，图上标为"可切换"。

## 维护

- 代码结构变了 → 改 `01-layers.mmd`
- 判定/事件语义变了 → 改 `02-runtime-flow.mmd`
- 部署位置、端口、外部依赖变了 → 改 `03-deployment.mmd`
- 不要手动改导出的图片；`.mmd` 是唯一真值
