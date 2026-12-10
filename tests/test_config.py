"""001 配置骨架与配置化约束 —— 验收测试。

对应任务验收标准：
1. 服务能仅凭配置文件启动
2. 缺少必填配置项时给出明确错误提示，不静默回落到默认值
3. 代码与默认配置中搜索不到任何真实内网 IP、设备名、路径
4. 仓库提供配置模板，真实配置文件被忽略
"""

from __future__ import annotations

import getpass
import re
import tempfile
from pathlib import Path

import pytest

from the_watchman.config import ConfigError, WatchmanConfig, load_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# 通用项：允许有默认值
GENERIC_FIELDS = (
    "poll_interval_seconds",
    "cooldown_seconds",
    "reappear_seconds",
    "retention_days",
    "monitor_duration_seconds",
    "storage_path",
    "crop_before_send",
    "notifier_endpoint",
    "detector_device",
    "image_host_kind",
    "oss_prefix",
    "oss_presign_expires",
    "stop_when_no_viewer",
    "viewer_grace_seconds",
)

# 内网特定项：不允许有默认值
INTRANET_FIELDS = (
    "camera_url",
    "model_base_url",
    "model_api_key",
    "model_name",
    "detector_weights",
    "image_host_url",
    "image_host_token",
    "oss_access_key_id",
    "oss_access_key_secret",
    "oss_region",
    "oss_bucket",
    "notifier_sendkey",
)

PRIVATE_IP = re.compile(
    r"\b(?:"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r")\b(?!/\d)"
)

LEAK_PATTERNS = (
    re.compile(r"[A-Za-z]:\\Users\\"),
    re.compile(r"/home/[A-Za-z0-9_.-]+/"),
    re.compile(r"\b" + re.escape(getpass.getuser()) + r"\b"),
)

TEMPLATE = PROJECT_ROOT / "config.example.toml"
REAL_CONFIG = "config.toml"


def scanned_files() -> list[Path]:
    return [*sorted((PROJECT_ROOT / "src").rglob("*.py")), TEMPLATE]


class Test默认值:
    def test_通用项都有默认值(self) -> None:
        config = WatchmanConfig()
        for field in GENERIC_FIELDS:
            assert getattr(config, field) is not None, f"{field} 缺少默认值"

    def test_通用项默认值符合规格(self) -> None:
        config = WatchmanConfig()
        assert config.poll_interval_seconds == 10.0
        assert config.cooldown_seconds == 300.0
        assert config.reappear_seconds == 10.0
        assert config.retention_days == 30
        assert config.monitor_duration_seconds == 3600.0

    def test_内网特定项没有默认值(self) -> None:
        config = WatchmanConfig()
        for field in INTRANET_FIELDS:
            assert getattr(config, field) is None, f"{field} 不应有默认值"

    def test_存储路径默认值落在临时目录(self) -> None:
        config = WatchmanConfig()
        temp_root = Path(tempfile.gettempdir()).resolve()
        assert config.storage_path.resolve().is_relative_to(temp_root)


class Test必填项报错:
    @pytest.mark.parametrize("field", INTRANET_FIELDS)
    def test_缺失时点名报错且说明无默认值(self, field: str) -> None:
        config = WatchmanConfig()
        with pytest.raises(ConfigError) as excinfo:
            config.require(field)
        message = str(excinfo.value)
        assert field in message
        assert "默认值" in message


class Test类型校验:
    def test_类型错误给出明确提示(self) -> None:
        with pytest.raises(Exception) as excinfo:
            WatchmanConfig(poll_interval_seconds="不是数字")  # type: ignore[arg-type]
        assert "poll_interval_seconds" in str(excinfo.value)

    def test_负数间隔被拒绝(self) -> None:
        with pytest.raises(Exception) as excinfo:
            WatchmanConfig(poll_interval_seconds=-1)
        assert "poll_interval_seconds" in str(excinfo.value)


class Test凭据不外泄:
    def test_密钥不出现在_repr_中(self) -> None:
        config = WatchmanConfig(
            model_api_key="secret-value",
            image_host_token="host-secret",
            notifier_sendkey="send-secret",
        )
        rendered = repr(config)
        for secret in ("secret-value", "host-secret", "send-secret"):
            assert secret not in rendered


class Test从配置文件加载:
    def test_能加载完整配置(self, tmp_path: Path) -> None:
        path = tmp_path / REAL_CONFIG
        path.write_text(
            'camera_url = "rtsp://example.invalid:554/stream"\n'
            'model_base_url = "http://example.invalid/v1"\n'
            'model_api_key = "k"\n'
            "poll_interval_seconds = 5.0\n",
            encoding="utf-8",
        )
        config = load_config(path)
        assert config.camera_url == "rtsp://example.invalid:554/stream"
        assert config.poll_interval_seconds == 5.0
        assert config.cooldown_seconds == 300.0

    def test_配置文件不存在时明确报错(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError) as excinfo:
            load_config(tmp_path / "不存在.toml")
        assert "不存在" in str(excinfo.value)

    def test_配置文件语法错误时明确报错(self, tmp_path: Path) -> None:
        path = tmp_path / REAL_CONFIG
        path.write_text("这不是合法的 toml = = =\n", encoding="utf-8")
        with pytest.raises(ConfigError) as excinfo:
            load_config(path)
        assert str(path.name) in str(excinfo.value)


class Test无内网特定值:
    def test_源码与模板中没有内网_IP(self) -> None:
        offenders = [
            f"{path.relative_to(PROJECT_ROOT)}: {match.group()}"
            for path in scanned_files()
            for match in PRIVATE_IP.finditer(path.read_text(encoding="utf-8"))
        ]
        assert offenders == [], f"发现内网 IP：{offenders}"

    def test_源码与模板中没有本机路径与用户名(self) -> None:
        offenders = [
            f"{path.relative_to(PROJECT_ROOT)}: {pattern.pattern}"
            for path in scanned_files()
            for pattern in LEAK_PATTERNS
            if pattern.search(path.read_text(encoding="utf-8"))
        ]
        assert offenders == [], f"发现本机信息：{offenders}"


class Test模板与忽略规则:
    def test_存在配置模板(self) -> None:
        assert TEMPLATE.exists(), "缺少 config.example.toml"

    def test_模板覆盖全部配置项(self) -> None:
        content = TEMPLATE.read_text(encoding="utf-8")
        for field in (*GENERIC_FIELDS, *INTRANET_FIELDS):
            assert field in content, f"模板缺少配置项 {field}"

    def test_模板不包含真实凭据(self) -> None:
        content = TEMPLATE.read_text(encoding="utf-8")
        assert PRIVATE_IP.search(content) is None

    def test_真实配置被忽略(self) -> None:
        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        assert REAL_CONFIG in gitignore
