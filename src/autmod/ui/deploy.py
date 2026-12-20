"""Streamlit 部署支持：把 Secrets 写入环境变量，以及缺少接口密钥时的提示。

供 src/autmod/ui/app.py 调用，不含问答逻辑。函数不打印、不记录密钥的值，只处理变量名。
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from autmod.config import AppConfig

# 接口密钥与模型名的环境变量名。config/models.yaml 通过 ${VAR} 占位符读取它们。
# 两个密钥与 .env.example 中以 _API_KEY 结尾的变量一致。两个模型名与 .env.example 中的 _MODEL 变量对应。
SECRET_ENV_NAMES: tuple[str, ...] = (
    "DEEPSEEK_API_KEY",
    "ALIBABA_EMBED_API_KEY",
    "DEEPSEEK_CHAT_MODEL",
    "ALIBABA_EMBED_MODEL",
)

_PLACEHOLDER_NAME = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def resolve_repo_paths(config: AppConfig, repo_root: Path) -> AppConfig:
    """把配置里的词表与规则文件路径（如 config/vehicle_aliases.yaml）展开为 repo_root 下的绝对路径。

    只改这三个路径字段，不影响检索参数与配置哈希。这样问答引擎不依赖启动时的工作目录。
    """
    md = config.pipeline.metadata
    metadata = replace(
        md,
        vehicle_alias_file=str(repo_root / md.vehicle_alias_file),
        category_rules_file=str(repo_root / md.category_rules_file),
        sku_prefixes_file=str(repo_root / md.sku_prefixes_file),
    )
    return replace(config, pipeline=replace(config.pipeline, metadata=metadata))


def copy_secrets_to_env(
    secrets: Any,
    names: Sequence[str] = SECRET_ENV_NAMES,
    environ: MutableMapping[str, str] | None = None,
) -> list[str]:
    """把 secrets 中列出的键写入环境变量，返回实际写入的变量名（不含值）。

    模型名也通过 Secrets 提供，因为配置文件用占位符引用它们（如 ${DEEPSEEK_CHAT_MODEL}），
    与密钥走同一渠道，所以用同一个函数写入。

    环境变量已有非空值时不覆盖。本地没有 secrets.toml 时，Streamlit 访问 st.secrets 会抛异常，
    这里视为没有密钥，返回空列表。
    """
    target: MutableMapping[str, str] = os.environ if environ is None else environ
    try:
        found = {name: secrets[name] for name in names if name in secrets}
    except Exception:  # 没有 secrets.toml 时 Streamlit 抛出 StreamlitSecretNotFoundError
        return []
    copied: list[str] = []
    for name, value in found.items():
        if not isinstance(value, str) or not value.strip():
            continue
        if target.get(name):
            continue
        target[name] = value
        copied.append(name)
    return copied


def missing_api_key_names(config: AppConfig, environ: Mapping[str, str] | None = None) -> list[str]:
    """配置引用了、但环境变量中没有值的接口密钥变量名，返回名字列表（不含值）。

    只有 OpenAI 兼容后端需要密钥；ollama 后端返回空列表。
    对话与向量共用一个密钥时，只报告一次。
    """
    if config.models.backend != "openai":
        return []
    env: Mapping[str, str] = os.environ if environ is None else environ
    openai_cfg = config.models.openai
    refs = (openai_cfg.api_key_ref, openai_cfg.chat_api_key_ref or openai_cfg.api_key_ref)
    missing: list[str] = []
    for ref in refs:
        match = _PLACEHOLDER_NAME.fullmatch(ref or "")
        if match is None:
            continue
        name = match.group(1)
        if not env.get(name) and name not in missing:
            missing.append(name)
    return missing


def missing_key_message(names: Sequence[str]) -> str:
    """给页面显示的提示，只包含变量名。"""
    return f"未配置 {'、'.join(names)}，请在 Secrets 中设置（本地运行请写入 .env）。"
