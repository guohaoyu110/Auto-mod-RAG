"""读取项目根目录的 .env 文件，写入进程环境变量。

Streamlit 和测试不会经过 cli.py，需要自己加载 .env。已存在且非空的环境变量不会被覆盖，
这样命令行里临时设置的值优先于文件。函数只返回变量名，不返回也不记录变量值，避免密钥泄露。
"""

from __future__ import annotations

import os
from pathlib import Path

from autmod.config import PROJECT_ROOT


def load_env_file(path: str | Path | None = None, *, override: bool = False) -> list[str]:
    """加载 .env，返回实际写入环境的变量名。文件不存在时返回空列表。"""
    env_path = Path(path) if path is not None else PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return []

    loaded: list[str] = []
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not key:
            continue
        if override or not os.environ.get(key):
            os.environ[key] = value
            loaded.append(key)
    return loaded
