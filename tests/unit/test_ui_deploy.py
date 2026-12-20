"""Streamlit 部署支持（任务 13.14，需求 11.4、14.4）。

覆盖 src/autmod/ui/deploy.py：Secrets 写入环境变量、缺密钥的判断与提示、配置路径展开，
以及应用从仓库外的工作目录启动时仍能加载索引。

不调用任何模型，不提问。测试中的密钥都是占位字符串，判断时显式传入 environ，不读取开发机上的 .env。
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from streamlit.runtime.secrets import StreamlitSecretNotFoundError
from streamlit.testing.v1 import AppTest

from autmod.config import PROJECT_ROOT, config_hash, load_config
from autmod.ingest.index_build import IndexBuild
from autmod.query.rag import QAEngine, build_engine
from autmod.ui.deploy import (
    SECRET_ENV_NAMES,
    copy_secrets_to_env,
    missing_api_key_names,
    missing_key_message,
    resolve_repo_paths,
)

APP_PATH = PROJECT_ROOT / "src" / "autmod" / "ui" / "app.py"
INDEX_DIR = PROJECT_ROOT / "artifacts" / "index_builds" / "latest"
ENV_EXAMPLE = PROJECT_ROOT / ".env.example"
PLACEHOLDER = "placeholder-not-a-real-key"


class _NoSecretsFile(Mapping):
    """本地没有 secrets.toml 时 st.secrets 的行为：访问任何键都抛出 StreamlitSecretNotFoundError。"""

    @staticmethod
    def _raise() -> None:
        raise StreamlitSecretNotFoundError("No secrets found.")

    def __contains__(self, key: object) -> bool:
        self._raise()
        return False

    def __getitem__(self, key: str) -> str:
        self._raise()
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        self._raise()
        return iter(())

    def __len__(self) -> int:
        self._raise()
        return 0


def test_copy_writes_only_names_present_in_secrets():
    environ: dict[str, str] = {}
    copied = copy_secrets_to_env(
        {"TEST_KEY": PLACEHOLDER, "UNRELATED": "x"},
        names=("TEST_KEY", "MISSING_KEY"),
        environ=environ,
    )
    assert copied == ["TEST_KEY"]
    assert environ == {"TEST_KEY": PLACEHOLDER}


def test_copy_does_not_override_existing_value():
    environ = {"TEST_KEY": "already-set"}
    assert copy_secrets_to_env({"TEST_KEY": PLACEHOLDER}, names=("TEST_KEY",), environ=environ) == []
    assert environ["TEST_KEY"] == "already-set"


def test_copy_fills_empty_existing_value():
    environ = {"TEST_KEY": ""}
    assert copy_secrets_to_env({"TEST_KEY": PLACEHOLDER}, names=("TEST_KEY",), environ=environ) == ["TEST_KEY"]
    assert environ["TEST_KEY"] == PLACEHOLDER


@pytest.mark.parametrize("value", ["", "   ", 12345, None])
def test_copy_skips_blank_or_non_string_values(value):
    environ: dict[str, str] = {}
    assert copy_secrets_to_env({"TEST_KEY": value}, names=("TEST_KEY",), environ=environ) == []
    assert environ == {}


def test_copy_without_secrets_file_is_silent(capsys):
    environ: dict[str, str] = {}
    assert copy_secrets_to_env(_NoSecretsFile(), environ=environ) == []
    assert environ == {}
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_secret_names_are_both_api_keys_and_both_model_names():
    assert set(SECRET_ENV_NAMES) == {
        "DEEPSEEK_API_KEY",
        "ALIBABA_EMBED_API_KEY",
        "DEEPSEEK_CHAT_MODEL",
        "ALIBABA_EMBED_MODEL",
    }


def test_copy_writes_api_keys_and_model_names_to_process_environment(monkeypatch, capsys):
    # 先设为空再删除：monkeypatch 记下“原本没有这个变量”，测试结束后会删掉 copy 写入的值。
    for name in SECRET_ENV_NAMES:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    secrets = {name: "TEST_VALUE" for name in SECRET_ENV_NAMES}

    assert copy_secrets_to_env(secrets) == list(SECRET_ENV_NAMES)
    for name in SECRET_ENV_NAMES:
        assert os.environ[name] == "TEST_VALUE"
    assert "TEST_VALUE" not in capsys.readouterr().out


def test_copy_keeps_existing_model_names_and_fills_missing_keys():
    environ = {"DEEPSEEK_CHAT_MODEL": "already-set", "ALIBABA_EMBED_MODEL": "already-set"}
    secrets = {name: "TEST_VALUE" for name in SECRET_ENV_NAMES}

    copied = copy_secrets_to_env(secrets, environ=environ)

    assert copied == ["DEEPSEEK_API_KEY", "ALIBABA_EMBED_API_KEY"]
    assert environ["DEEPSEEK_CHAT_MODEL"] == "already-set"
    assert environ["ALIBABA_EMBED_MODEL"] == "already-set"


def test_default_secret_names_match_env_example():
    """SECRET_ENV_NAMES 中的密钥与模型名，分别与 .env.example 中以 _API_KEY、_MODEL 结尾的变量名一致。只读取变量名。"""
    names = {
        line.split("=", 1)[0].strip()
        for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    }
    assert {name for name in names if name.endswith("_API_KEY")} == {
        name for name in SECRET_ENV_NAMES if name.endswith("_API_KEY")
    }
    assert {name for name in names if name.endswith("_MODEL")} == {
        name for name in SECRET_ENV_NAMES if name.endswith("_MODEL")
    }


def test_missing_names_for_openai_backend_lists_both_keys():
    config = load_config()
    assert config.models.backend == "openai"
    assert set(missing_api_key_names(config, environ={})) == {"DEEPSEEK_API_KEY", "ALIBABA_EMBED_API_KEY"}
    both = {"DEEPSEEK_API_KEY": PLACEHOLDER, "ALIBABA_EMBED_API_KEY": PLACEHOLDER}
    assert missing_api_key_names(config, environ=both) == []
    assert missing_api_key_names(config, environ={"DEEPSEEK_API_KEY": PLACEHOLDER}) == ["ALIBABA_EMBED_API_KEY"]


def test_missing_names_empty_for_ollama_backend():
    config = load_config()
    ollama_config = dataclasses.replace(config, models=dataclasses.replace(config.models, backend="ollama"))
    assert missing_api_key_names(ollama_config, environ={}) == []


def test_shared_key_is_reported_once():
    config = load_config()
    openai = dataclasses.replace(config.models.openai, chat_api_key_ref=None)
    shared = dataclasses.replace(config, models=dataclasses.replace(config.models, openai=openai))
    assert missing_api_key_names(shared, environ={}) == ["ALIBABA_EMBED_API_KEY"]


def test_missing_key_message_names_variables_and_where_to_set_them():
    message = missing_key_message(["DEEPSEEK_API_KEY", "ALIBABA_EMBED_API_KEY"])
    assert "DEEPSEEK_API_KEY、ALIBABA_EMBED_API_KEY" in message
    assert "Secrets" in message


def test_resolve_repo_paths_points_into_repo_and_keeps_config_hash():
    config = load_config()
    resolved = resolve_repo_paths(config, PROJECT_ROOT)
    md = resolved.pipeline.metadata
    for path in (md.vehicle_alias_file, md.category_rules_file, md.sku_prefixes_file):
        assert Path(path).is_absolute()
        assert Path(path).is_file()
    assert config_hash(resolved) == config_hash(config)


def test_engine_builds_from_other_working_directory(tmp_path, monkeypatch):
    """从仓库外的工作目录也能装配问答引擎。只建检索，不调用模型。"""
    monkeypatch.chdir(tmp_path)
    index_build = IndexBuild.load(INDEX_DIR)
    assert index_build is not None
    engine = build_engine(index_build, resolve_repo_paths(load_config(), PROJECT_ROOT))
    assert isinstance(engine, QAEngine)


def test_app_loads_index_from_other_working_directory(tmp_path, monkeypatch):
    """应用从仓库外的工作目录运行，仍能加载索引。只打开问答页，不提问。"""
    monkeypatch.chdir(tmp_path)
    at = AppTest.from_file(str(APP_PATH), default_timeout=180)
    at.run()
    assert not at.exception
    assert at.session_state["index_build"] is not None
    assert not any("索引未加载" in warning.value for warning in at.warning)
