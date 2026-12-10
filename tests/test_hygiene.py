"""017 开源卫生收尾 —— 验收测试。

对应任务验收标准：
1. 仓库中搜索不到真实内网 IP、设备名、路径、真实截图与事件样本
2. API Key、SendKey、图床凭据只出现在被忽略的真实配置文件中，仓库只提供模板
3. 文档与示例全部使用占位值
4. README 显著标注"默认无访问控制"
5. 许可证已选定并放置
"""

from __future__ import annotations

import getpass
import re
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# 被 .gitignore 忽略的目录不参与扫描：它们不会入库，扫描它们会误报运行产物
SKIP_DIRS = {
    ".venv",
    ".git",
    ".scratch",
    "data",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
}
SKIP_FILES = {"config.toml", "cameras.toml", "uv.lock"}
TEXT_SUFFIXES = {".md", ".py", ".toml", ".html", ".json", ".txt", ".cfg", ".yml", ".yaml", ".mmd"}

PRIVATE_HOST = re.compile(
    r"\b(?:"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r")\b(?!/\d)"
)
LOCAL_PATH = re.compile(r"[A-Za-z]:\\Users\\|/home/[A-Za-z0-9_.-]+/")
USERNAME = re.compile(r"\b" + re.escape(getpass.getuser()) + r"\b")
SECRET = re.compile(r"(?:SCT[A-Za-z0-9]{10,}|sk-[A-Za-z0-9]{16,})")

# 测试夹具里允许出现的内网地址：仅用于验证分类逻辑，不是真实部署地址
ALLOWED_FIXTURE_HOSTS = {
    "192.168.1.10",
    "192.168.1.11",
    "10.1.2.3",
    "172.16.5.5",
    "172.31.9.9",
    "203.0.113.10",
}

# 测试夹具里使用的假凭据：一眼能看出不是真的
ALLOWED_FIXTURE_SECRETS = {
    "SCTplainkey123",
    "SCTsupersecretkey",
    "sctp12345tABCDEF",
    "sctp_no_uid_here",
}


def repo_files() -> list[Path]:
    files: list[Path] = []
    for path in PROJECT_ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name in SKIP_FILES:
            continue
        if path.suffix not in TEXT_SUFFIXES:
            continue
        files.append(path)
    return files


def offenders(pattern: re.Pattern[str], *, allow: set[str] | None = None) -> list[str]:
    allowed = allow or set()
    found: list[str] = []
    for path in repo_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in pattern.finditer(text):
            if match.group() in allowed:
                continue
            found.append(f"{path.relative_to(PROJECT_ROOT)}: {match.group()}")
    return found


class Test无内网信息:
    def test_没有真实内网地址(self) -> None:
        assert offenders(PRIVATE_HOST, allow=ALLOWED_FIXTURE_HOSTS) == []

    def test_没有本机绝对路径(self) -> None:
        assert offenders(LOCAL_PATH) == []

    def test_没有本机用户名(self) -> None:
        assert offenders(USERNAME) == []

    def test_没有真实截图或事件样本(self) -> None:
        media = [
            path.relative_to(PROJECT_ROOT)
            for path in PROJECT_ROOT.rglob("*")
            if path.is_file()
            and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".mp4", ".bin"}
            and not any(part in SKIP_DIRS for part in path.parts)
        ]
        assert media == [], f"仓库中不应有图片或视频样本：{media}"


class Test无凭据:
    def test_没有硬编码密钥(self) -> None:
        assert offenders(SECRET, allow=ALLOWED_FIXTURE_SECRETS) == []

    def test_真实配置被忽略(self) -> None:
        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        assert "config.toml" in gitignore

    def test_只提供模板(self) -> None:
        assert (PROJECT_ROOT / "config.example.toml").exists()

    def test_真实配置不入库(self) -> None:
        """config.toml 允许存在于本地（承载凭据），但必须被忽略。"""
        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        assert "config.toml" in gitignore
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "config.toml"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
        )
        assert tracked.returncode != 0, "config.toml 被 git 跟踪了，凭据会泄露"

    def test_模板里的凭据是空占位(self) -> None:
        content = (PROJECT_ROOT / "config.example.toml").read_text(encoding="utf-8")
        for field in ("model_api_key", "image_host_token", "notifier_sendkey"):
            assert f'{field} = ""' in content


class Test文档:
    def test_存在_readme(self) -> None:
        assert (PROJECT_ROOT / "README.md").exists()

    def test_readme_显著标注无访问控制(self) -> None:
        content = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
        assert "无访问控制" in content or "没有访问控制" in content

    def test_readme_说明配置方式(self) -> None:
        content = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
        assert "config.example.toml" in content


class Test许可证:
    def test_存在许可证文件(self) -> None:
        assert (PROJECT_ROOT / "LICENSE").exists()

    def test_许可证为_mit(self) -> None:
        content = (PROJECT_ROOT / "LICENSE").read_text(encoding="utf-8")
        assert "MIT License" in content
        assert "Permission is hereby granted, free of charge" in content


@pytest.mark.parametrize("name", ["CONTEXT.md", "README.md", "config.example.toml"])
def test_文档与模板不含真实地址(name: str) -> None:
    path = PROJECT_ROOT / name
    if not path.exists():
        pytest.skip(f"{name} 不存在")
    assert PRIVATE_HOST.search(path.read_text(encoding="utf-8")) is None
