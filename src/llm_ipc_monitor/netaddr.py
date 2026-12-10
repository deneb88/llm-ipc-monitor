"""模型服务地址的内外网判定。

只用于界面显示，**不是闸门**：系统不阻止填写外网地址。
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Literal
from urllib.parse import urlparse

__all__ = ["EndpointClass", "classify_endpoint"]

EndpointClass = Literal["intranet", "extranet", "unknown"]

_INTRANET_V4 = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
)

_INTRANET_V6 = (
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _classify_ip(address: str) -> EndpointClass:
    """只认 RFC1918 / 环回 / 链路本地 / IPv6 ULA，其余一律视为外网。

    不使用 ``ipaddress`` 的 ``is_private``：它会把文档保留段（如 203.0.113.0/24）
    也算作私有，那些地址并不在用户内网里。
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return "unknown"
    networks = _INTRANET_V4 if ip.version == 4 else _INTRANET_V6
    return "intranet" if any(ip in network for network in networks) else "extranet"


def classify_endpoint(url: str, resolve: bool = True) -> EndpointClass:
    """判断模型服务地址指向内网还是外网。

    主机名会做一次 DNS 解析；解析失败或无法判断时返回 ``unknown``。
    """
    if not url.strip():
        return "unknown"
    parsed = urlparse(url if "://" in url else f"http://{url}")
    host = parsed.hostname
    if not host:
        return "unknown"
    if host in {"localhost", "localhost.localdomain"}:
        return "intranet"

    direct = _classify_ip(host)
    if direct != "unknown":
        return direct
    if not resolve:
        return "unknown"
    try:
        resolved = socket.gethostbyname(host)
    except OSError:
        return "unknown"
    return _classify_ip(resolved)
