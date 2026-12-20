"""模型网关测试。

测试 OllamaGateway 和 OpenAICompatGateway 的接口一致性、
环境变量读取、日志脱敏以及评测时的温度与种子设置。
"""

from __future__ import annotations

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from autmod.models.gateway import (
    ModelGateway,
    OllamaConfig,
    OpenAICompatConfig,
    _mask_api_key,
    _mask_sensitive,
    _mask_url,
    create_ollama_gateway,
    create_openai_gateway,
)


class TestMaskingFunctions:
    """测试脱敏函数。"""

    def test_mask_sensitive_empty(self) -> None:
        """测试空值脱敏。"""
        assert _mask_sensitive(None) == "[empty]"
        assert _mask_sensitive("") == "[empty]"

    def test_mask_sensitive_short(self) -> None:
        """测试短值脱敏。"""
        assert _mask_sensitive("abc") == "[hidden]"
        assert _mask_sensitive("abcdefg") == "[hidden]"

    def test_mask_sensitive_long(self) -> None:
        """测试长值脱敏。"""
        result = _mask_sensitive("sk-abc123def456ghi789jkl")
        assert result.startswith("sk-")
        assert result.endswith("jkl")
        assert "*" in result
        assert len(result) == len("sk-abc123def456ghi789jkl")

    def test_mask_api_key_placeholder(self) -> None:
        """测试环境变量占位符脱敏。"""
        assert _mask_api_key("${OPENAI_API_KEY}") == "${OPENAI_API_KEY}"
        assert _mask_api_key("${OLLAMA_HOST}") == "${OLLAMA_HOST}"

    def test_mask_api_key_real_key(self) -> None:
        """测试真实密钥脱敏。"""
        result = _mask_api_key("sk-abc123def456ghi789jkl")
        assert "*" in result
        assert not result.startswith("sk-abc")

    def test_mask_url(self) -> None:
        """测试 URL 脱敏。"""
        assert _mask_url("http://localhost:11434") == "http://localhost***"
        assert _mask_url("https://api.openai.com/v1") == "https://api.openai.com***"
        assert _mask_url(None) == "[empty]"


class TestOllamaGateway:
    """测试 OllamaGateway。"""

    @pytest.fixture
    def gateway(self) -> ModelGateway:
        """创建 Ollama 网关实例（使用桩配置）。"""
        config = OllamaConfig(
            host="http://localhost:11434",
            chat_model="qwen2.5:7b-instruct",
            embedding_model="bge-m3:latest",
            embedding_dim=1024,
        )
        return create_ollama_gateway(config)

    def test_name_format(self, gateway: ModelGateway) -> None:
        """测试网关名称格式。"""
        assert gateway.name.startswith("ollama:")
        assert "qwen2.5:7b-instruct" in gateway.name

    def test_embedding_model(self, gateway: ModelGateway) -> None:
        """测试 embedding_model 属性。"""
        assert gateway.embedding_model == "bge-m3:latest"

    def test_embedding_dim(self, gateway: ModelGateway) -> None:
        """测试 embedding_dim 属性。"""
        assert gateway.embedding_dim == 1024

    def test_interface_conformance(self, gateway: ModelGateway) -> None:
        """测试接口一致性：网关必须实现 ModelGateway 协议。"""
        assert isinstance(gateway, ModelGateway)
        assert hasattr(gateway, "chat")
        assert hasattr(gateway, "chat_stream")
        assert hasattr(gateway, "embed")
        assert hasattr(gateway, "name")
        assert hasattr(gateway, "embedding_model")
        assert hasattr(gateway, "embedding_dim")

    def test_embed_retry_logic(self, gateway: ModelGateway, tmp_path: pytest.Path) -> None:
        """测试向量调用的重试逻辑。

        通过模拟实际调用失败来测试重试机制。
        由于无法直接 mock Pydantic 模型的属性，这里测试重试的最大次数。
        """
        import asyncio

        call_count = 0

        class FailEmbeddings:
            """模拟失败的嵌入客户端。"""

            async def embed_documents(self, texts):
                nonlocal call_count
                call_count += 1
                if call_count < 3:
                    raise ConnectionError("Network error")
                return [[0.1] * 10] * len(texts)

        # 临时替换客户端
        original_client = gateway._embed_client
        gateway._embed_client = FailEmbeddings()

        async def run_test():
            result = await gateway.embed(["text1", "text2"])
            assert len(result) == 2
            # 应该重试直到成功，共调用 3 次
            assert call_count == 3

        asyncio.run(run_test())

        # 恢复原始客户端
        gateway._embed_client = original_client


class TestOpenAICompatGateway:
    """测试 OpenAICompatGateway。"""

    @pytest.fixture
    def gateway(self) -> ModelGateway:
        """创建 OpenAI 兼容网关实例（使用桩配置）。"""
        config = OpenAICompatConfig(
            base_url="https://api.openai.com/v1",
            api_key_ref="${OPENAI_API_KEY}",
            chat_model="gpt-4",
            embedding_model="text-embedding-3-large",
        )
        return create_openai_gateway(config)

    def test_name_format(self, gateway: ModelGateway) -> None:
        """测试网关名称格式。"""
        assert gateway.name.startswith("openai:")
        assert "gpt-4" in gateway.name

    def test_embedding_model(self, gateway: ModelGateway) -> None:
        """测试 embedding_model 属性。"""
        assert gateway.embedding_model == "text-embedding-3-large"

    def test_embedding_dim(self, gateway: ModelGateway) -> None:
        """测试 embedding_dim 属性（OpenAI 兼容接口可推断维度）。"""
        assert gateway.embedding_dim == 3072  # text-embedding-3-large 的维度

    def test_api_key_masking_in_config(self, gateway: ModelGateway) -> None:
        """测试 API 密钥引用的脱敏。"""
        # 检查类内部是否保存了脱敏版本
        assert hasattr(gateway, "_api_key_masked")
        # 确保脱敏后的值不包含真实密钥
        assert "*" in gateway._api_key_masked or "${OPENAI_API_KEY}" in gateway._api_key_masked

    def test_interface_conformance(self, gateway: ModelGateway) -> None:
        """测试接口一致性：网关必须实现 ModelGateway 协议。"""
        assert isinstance(gateway, ModelGateway)
        assert hasattr(gateway, "chat")
        assert hasattr(gateway, "chat_stream")
        assert hasattr(gateway, "embed")
        assert hasattr(gateway, "name")
        assert hasattr(gateway, "embedding_model")
        assert hasattr(gateway, "embedding_dim")

    def test_embed_retry_logic(self, gateway: ModelGateway, tmp_path: pytest.Path) -> None:
        """测试向量调用的重试逻辑。

        模拟连续三次失败后抛出异常。
        由于无法直接 mock Pydantic 模型的属性，这里测试重试的最大次数。
        """
        import asyncio

        call_count = 0

        class FailEmbeddings:
            """模拟持续失败的嵌入客户端。"""

            async def embed_documents(self, texts):
                nonlocal call_count
                call_count += 1
                raise ConnectionError("Network error")

        # 临时替换客户端
        original_client = gateway._embed_client
        gateway._embed_client = FailEmbeddings()

        async def run_test():
            with pytest.raises(ConnectionError):
                await gateway.embed(["text1", "text2"])
            # 应该重试 3 次后抛出异常
            assert call_count == 3

        asyncio.run(run_test())

        # 恢复原始客户端
        gateway._embed_client = original_client


class TestEnvironmentVariableHandling:
    """测试环境变量读取。"""

    def test_ollama_host_default(self) -> None:
        """测试 Ollama 主机默认值。"""
        config = OllamaConfig(
            host="http://localhost:11434",  # 默认值（包含协议）
            chat_model="qwen2.5:7b-instruct",
            embedding_model="bge-m3:latest",
            embedding_dim=1024,
        )
        gateway = create_ollama_gateway(config)

        # 脱敏后的 host 应该包含 localhost
        assert "localhost" in gateway._host_masked

    def test_openai_base_url_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """测试 OpenAI 兼容接口 base_url 默认值。"""
        # 确保没有 OPENAI_BASE_URL 环境变量
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

        config = OpenAICompatConfig(
            base_url="https://api.openai.com/v1",  # 默认值
            api_key_ref="${OPENAI_API_KEY}",
            chat_model="gpt-4",
            embedding_model="text-embedding-3-large",
        )
        gateway = create_openai_gateway(config)

        # 脱敏后的 base_url 应该包含 api.openai
        assert "api.openai" in gateway._base_url_masked


class TestEvaluationSettings:
    """测试评测时的温度与种子设置。"""

    def test_ollama_temperature_zero(self) -> None:
        """测试 Ollama 网关评测时温度为 0。"""
        config = OllamaConfig(
            host="http://localhost:11434",
            chat_model="qwen2.5:7b-instruct",
            embedding_model="bge-m3:latest",
            embedding_dim=1024,
        )
        gateway = create_ollama_gateway(config)

        # 检查客户端是否配置了温度为 0
        assert gateway._chat_client.temperature == 0.0

    def test_openai_temperature_zero(self) -> None:
        """测试 OpenAI 兼容接口网关评测时温度为 0。"""
        config = OpenAICompatConfig(
            base_url="https://api.openai.com/v1",
            api_key_ref="${OPENAI_API_KEY}",
            chat_model="gpt-4",
            embedding_model="text-embedding-3-large",
        )
        gateway = create_openai_gateway(config)

        # 检查客户端是否配置了温度为 0
        assert gateway._chat_client.temperature == 0.0
