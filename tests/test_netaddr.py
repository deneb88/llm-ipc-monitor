"""016 模型服务配置界面、内外网标注与裁剪开关 —— 验收测试。

对应任务验收标准：
1. 界面显示当前模型服务地址，并标出它属于内网地址还是外网地址
2. "只发裁剪小图"开启时只发送裁剪小图，关闭时发送全画面
3. 系统不阻止填写外网地址，不做强制拦截
4. API Key 不回显、不写入日志
"""

from __future__ import annotations

import pytest

from llm_ipc_monitor.netaddr import classify_endpoint


class Test地址分类:
    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1:8091/v1",
            "http://localhost:8091/v1",
            "http://192.168.1.10:8091/v1",
            "http://10.1.2.3:8091/v1",
            "http://172.16.5.5:8091/v1",
            "http://172.31.9.9:8091/v1",
            "http://169.254.1.1/v1",
            "http://[::1]:8091/v1",
        ],
    )
    def test_内网地址(self, url: str) -> None:
        assert classify_endpoint(url, resolve=False) == "intranet"

    @pytest.mark.parametrize(
        "url",
        [
            "http://8.8.8.8/v1",
            "https://1.1.1.1/v1",
            "http://172.32.0.1/v1",
            "http://172.15.0.1/v1",
            "http://203.0.113.10/v1",
        ],
    )
    def test_外网地址(self, url: str) -> None:
        assert classify_endpoint(url, resolve=False) == "extranet"

    def test_无法解析的主机名不瞎猜(self) -> None:
        assert classify_endpoint("http://model.example.invalid/v1", resolve=False) == "unknown"

    def test_空地址返回未知(self) -> None:
        assert classify_endpoint("", resolve=False) == "unknown"

    def test_缺少主机返回未知(self) -> None:
        assert classify_endpoint("not-a-url", resolve=False) == "unknown"

    def test_不带协议也能识别(self) -> None:
        assert classify_endpoint("192.168.1.10:8091", resolve=False) == "intranet"


class Test不拦截:
    def test_外网地址不被拒绝(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        config = MonitorConfig(model_base_url="https://api.example.invalid/v1")
        assert config.model_base_url == "https://api.example.invalid/v1"

    def test_外网地址仍可被要求使用(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        config = MonitorConfig(model_base_url="https://api.example.invalid/v1")
        assert config.require("model_base_url") == "https://api.example.invalid/v1"


class Test密钥不回显:
    def test_密钥在配置_repr_中被遮蔽(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        config = MonitorConfig(model_api_key="super-secret")
        assert "super-secret" not in repr(config)

    def test_密钥在序列化中被遮蔽(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        config = MonitorConfig(model_api_key="super-secret")
        assert "super-secret" not in config.model_dump_json()


class Test裁剪开关:
    def test_默认关闭(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        assert MonitorConfig().crop_before_send is False

    def test_可显式开启(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        assert MonitorConfig(crop_before_send=True).crop_before_send is True
