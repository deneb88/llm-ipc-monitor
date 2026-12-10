"""``python -m llm_ipc_monitor``：加载配置并报告就绪。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from llm_ipc_monitor.config import ConfigError, load_config

CONFIG_ENV = "LLM_IPC_MONITOR_CONFIG"
DEFAULT_CONFIG_NAME = "config.toml"


def main() -> int:
    path = Path(os.environ.get(CONFIG_ENV, DEFAULT_CONFIG_NAME))
    try:
        config = load_config(path)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 1
    print(f"配置已加载：{path}")
    print(f"存储路径：{config.storage_path}")
    print("就绪。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
