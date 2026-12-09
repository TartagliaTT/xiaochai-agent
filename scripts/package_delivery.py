"""生成桌面交付包「小柴XIAOCHAI-智能体代码.zip」（顶层目录 xiaochai/）。

用法：
    python scripts/package_delivery.py

白名单集中维护，避免再次出现「漏打 prompt/ 人设目录」这类交付缺陷。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT = Path.home() / "Desktop" / "小柴XIAOCHAI-智能体代码.zip"
TOP_DIR = "xiaochai"

# 顶层白名单：新目录必须显式登记才会进包
INCLUDE_FILES = {
    ".env.example",
    "README.md",
    "README-AnyClaw基座.md",
    "pyproject.toml",
    "requirements.txt",
}
INCLUDE_DIRS = {
    "cli",
    "config",
    "core",
    "docs",
    "evals",
    "model",
    "prompt",
    "scripts",
    "server",
    "skills",
    "tests",
    "tools",
    "utils",
    "web",
}

# 通用排除：运行时数据、缓存、备份、密钥、临时调试文件
EXCLUDE_PARTS = {
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "memory",
    ".pytest_cache",
    ".workbuddy",
}
EXCLUDE_SUFFIXES = (".bak", ".pyc", ".sqlite", ".log", ".tsbuildinfo")
EXCLUDE_NAMES = {
    ".env",
    "_start_servers.py",
    "_servers_result.txt",
    "_test_sim.py",
    "package_delivery.py",  # 打包工具本身不随源码交付
    # 历史自曝短板文档，改名时已约定不对外交付
    "小财项目现状分析报告.md",
}


def should_exclude(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    if any(part in EXCLUDE_PARTS or part.startswith("backup-pre-") for part in parts):
        return True
    name = parts[-1]
    return (
        name in EXCLUDE_NAMES
        or name.endswith(EXCLUDE_SUFFIXES)
        or name.startswith("._")
    )


def collect() -> list[Path]:
    files: list[Path] = []
    for name in sorted(INCLUDE_FILES):
        path = PROJECT_ROOT / name
        if path.is_file() and not should_exclude(name):
            files.append(path)
    for name in sorted(INCLUDE_DIRS):
        folder = PROJECT_ROOT / name
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(PROJECT_ROOT).as_posix()
            if not should_exclude(rel):
                files.append(path)
    return files


def main() -> None:
    files = collect()
    with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in files:
            rel = path.relative_to(PROJECT_ROOT).as_posix()
            zf.write(path, f"{TOP_DIR}/{rel}")

    names = set(zipfile.ZipFile(OUTPUT).namelist())
    required = [
        "README.md",
        "prompt/system_prompt.txt",
        "config/permissions.yaml",
        "server/routes_finance.py",
        "utils/finance_store.py",
        "tools/finance.py",
        "web/src/components/SimulatorView.tsx",
        "web/src/components/ShibaLogo.tsx",
        "docs/logo图/小柴logo.svg",
        "tests/test_simulation.py",
    ]
    missing = [f"{TOP_DIR}/{r}" for r in required if f"{TOP_DIR}/{r}" not in names]
    leaked = [n for n in names if "/node_modules/" in n or n.endswith((".sqlite", ".env"))]

    print(f"交付包: {OUTPUT}")
    print(f"文件数: {len(files)}  大小: {OUTPUT.stat().st_size:,} bytes")
    print(f"关键文件缺失: {missing or '无'}")
    print(f"敏感文件残留: {leaked or '无'}")
    if missing or leaked:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
