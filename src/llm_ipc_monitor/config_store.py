"""配置的读取与覆盖层。

基准配置是使用者手写的 ``config.toml``；Web 高级设置写入同级的
``config.overrides.toml``，只记录与基准不同的项。加载时叠加，
删掉覆盖文件即回到基准配置。

这样 Web 上的修改永远不会冲掉手写配置里的注释与顺序。
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from llm_ipc_monitor.config import ConfigError, MonitorConfig, load_config

__all__ = [
    "delete_overrides",
    "load_effective",
    "overlay_path_for",
    "read_overrides",
    "values_equal",
    "write_overrides",
]

OVERRIDE_NAME = "config.overrides.toml"


def overlay_path_for(base: Path) -> Path:
    return base.parent / OVERRIDE_NAME


def read_overrides(base: Path) -> dict[str, Any]:
    path = overlay_path_for(base)
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"覆盖配置 {path.name} 语法错误：{exc}") from exc


def load_effective(base: Path) -> MonitorConfig:
    """基准 + 覆盖层，覆盖层优先。"""
    merged = load_config(base).model_dump()
    overlay = read_overrides(base)
    if not overlay:
        return MonitorConfig(**merged)
    known = set(MonitorConfig.model_fields)
    unknown = set(overlay) - known
    if unknown:
        raise ConfigError(
            f"覆盖配置 {OVERRIDE_NAME} 含未知配置项：{sorted(unknown)}"
        )
    merged.update(overlay)
    return MonitorConfig(**merged)


def write_overrides(base: Path, changes: dict[str, Any]) -> Path:
    """把 changes 合并进覆盖层并落盘。

    ``changes`` 里的值如果与基准配置相同，就从覆盖层里移除——
    这样界面上把一个值改回基准值，等于撤销这次覆盖。
    """
    known = set(MonitorConfig.model_fields)
    unknown = set(changes) - known
    if unknown:
        raise ConfigError(f"提交了未知配置项：{sorted(unknown)}")

    base_values = load_config(base).model_dump()
    current = read_overrides(base)

    for name, value in changes.items():
        if values_equal(value, base_values.get(name)):
            current.pop(name, None)
        else:
            current[name] = value

    path = overlay_path_for(base)
    if not current:
        path.unlink(missing_ok=True)
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# llm-ipc-monitor 覆盖配置（由 Web 高级设置写入）",
        "# 只记录与 config.toml 不同的项；删掉本文件即恢复 config.toml 的取值。",
        "",
    ]
    for name in sorted(current):
        lines.append(f"{name} = {_toml_value(current[name])}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def delete_overrides(base: Path) -> bool:
    path = overlay_path_for(base)
    if path.exists():
        path.unlink()
        return True
    return False


def values_equal(left: Any, right: Any) -> bool:
    """比较两个配置值；SecretStr 比明文，Path 比字符串。"""
    left_value = left.get_secret_value() if isinstance(left, SecretStr) else left
    right_value = right.get_secret_value() if isinstance(right, SecretStr) else right
    if isinstance(left_value, Path) or isinstance(right_value, Path):
        return str(left_value) == str(right_value)
    return left_value == right_value


def _toml_value(value: Any) -> str:
    if isinstance(value, SecretStr):
        return _toml_value(value.get_secret_value())
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, Path):
        return _toml_value(str(value))
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    text = str(value)
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return f'"{escaped}"'