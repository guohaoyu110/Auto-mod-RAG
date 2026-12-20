"""模型网关与调用组件。

统一调用对话模型和向量模型，支持 Ollama 和 OpenAI 兼容接口两种后端。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from dataclasses import dataclass
from typing import AsyncIterator, Protocol, runtime_checkable

from langchain_openai import ChatOpenAI
from langchain_ollama import ChatOllama, OllamaEmbeddings
from pydantic import BaseModel
from typing_extensions import TypeAlias

from autmod.config import ConfigError, resolve_env_placeholder

from .alibaba_bailian_embeddings import AlibabaBailianOpenAIEmbeddings

logger = logging.getLogger(__name__)

ChatMessage: TypeAlias = BaseModel


@runtime_checkable
class ModelGateway(Protocol):
    """模型网关协议。

    对外提供统一的对话和向量接口，隐藏具体后端实现。
    """

    name: str
    embedding_model: str
    embedding_dim: int | None

    async def chat(self, messages: list[ChatMessage], *, temperature: float = 0.0) -> str:
        """调用对话模型，返回完整答案。

        参数:
            messages: 对话消息列表
            temperature: 温度参数。评测时应为 0.0
        返回:
            模型生成的完整回答
        """
        ...

    async def chat_stream(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        """调用对话模型，流式返回回答。

        参数:
            messages: 对话消息列表
            temperature: 温度参数。评测时应为 0.0
        返回:
            每次 yield 一个文本片段
        """
        ...

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """调用向量模型，为一批文本生成向量。

        实现需包含重试逻辑（最多 3 次，指数退避）。

        参数:
            texts: 待向量化的文本列表
        返回:
            向量列表，每个向量为 list[float]
        """
        ...


def _mask_sensitive(value: str | None) -> str:
    """脱敏函数：将敏感信息替换为掩码。

    适用于 API 密钥、Base URL 等。保留前 4 个字符和后 4 个字符（如果长度足够），
    中间用 * 代替。例如 "sk-abc123def456" -> "sk-********456"。

    参数:
        value: 待脱敏的值
    返回:
        脱敏后的字符串
    """
    if not value:
        return "[empty]"
    if len(value) <= 8:
        return "[hidden]"
    return value[:4] + "*" * (len(value) - 8) + value[-4:]


def _mask_url(url: str | None) -> str:
    """脱敏 URL：只保留协议和主机部分。

    例如 "https://api.openai.com/v1" -> "https://api.openai***"
    例如 "http://localhost:11434" -> "http://localhost***"
    """
    if not url:
        return "[empty]"
    try:
        # 简单提取协议和主机
        if "://" in url:
            parts = url.split("://", 1)
            protocol = parts[0]
            rest = parts[1]
            # 提取主机名（去除端口）
            host_part = rest.split("/")[0]
            # 检查是否包含端口
            if ":" in host_part:
                host, port = host_part.split(":", 1)
                return f"{protocol}://{host}***"
            else:
                # 只有主机名（没有端口），保留完整主机名
                return f"{protocol}://{host_part}***"
    except Exception:
        pass
    return "[hidden]"


def _mask_api_key(api_key_ref: str | None) -> str:
    """脱敏 API 密钥引用。

    如果是环境变量占位符，只显示变量名；如果是真实密钥，进行完整脱敏。
    """
    if not api_key_ref:
        return "[empty]"
    # 检查是否为环境变量占位符 ${VAR_NAME}
    if re.match(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}$", api_key_ref):
        # 提取变量名
        var_match = re.search(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", api_key_ref)
        if var_match:
            return f"${{{var_match.group(1)}}}"
    return _mask_sensitive(api_key_ref)


@dataclass
class OllamaConfig:
    """Ollama 后端配置。"""

    host: str
    chat_model: str
    embedding_model: str
    embedding_dim: int


@dataclass
class OpenAICompatConfig:
    """OpenAI 兼容接口配置。"""

    base_url: str
    api_key_ref: str  # 例如 "${OPENAI_API_KEY}"
    chat_model: str
    embedding_model: str
    # 对话可以用不同于向量的服务商。不填时对话沿用 base_url 和 api_key_ref。
    chat_base_url: str | None = None
    chat_api_key_ref: str | None = None

    def resolve_api_key(self) -> str | None:
        """展开向量接口的密钥占位符。变量缺失时返回 None。"""
        return _resolve_ref(self.api_key_ref)

    def resolve_chat_api_key(self) -> str | None:
        """展开对话接口的密钥占位符；未单独配置时与向量接口相同。"""
        return _resolve_ref(self.chat_api_key_ref or self.api_key_ref)


def _resolve_ref(ref: str) -> str | None:
    """${VAR} 形式的占位符展开为环境变量；已经是明文时原样返回。"""
    try:
        return resolve_env_placeholder(ref)
    except ConfigError:
        return ref or None


# 密钥缺失时交给客户端的占位值。客户端构造时要求必须有 api_key，真正的报错推迟到调用时，
# 由 _require_key 给出缺哪个环境变量的明确提示。
_MISSING_KEY = "missing-api-key"


def _require_key(key: str | None, ref: str, purpose: str) -> None:
    """密钥缺失时抛出带环境变量名的错误。只报变量名，不涉及密钥值。"""
    if key:
        return
    m = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", ref or "")
    var = m.group(1) if m else "（配置中的密钥）"
    raise RuntimeError(f"{purpose}缺少 API 密钥：环境变量 {var} 未设置或为空。请在 .env 中填写后重新启动。")


def _missing_key_message(key: str | None, ref: str, purpose: str) -> str | None:
    """密钥缺失时返回提示文字，否则返回 None。只含环境变量名，不含密钥值。"""
    try:
        _require_key(key, ref, purpose)
    except RuntimeError as exc:
        return str(exc)
    return None


# 向量调用的重试参数：最多 3 次，初始等待 1 秒，每次翻倍（需求：模型网关接口约定）。
EMBED_MAX_ATTEMPTS = 3
EMBED_BASE_DELAY_S = 1.0
# 这些 HTTP 状态码表示请求本身有问题，重试没有意义，立即抛出。408、409、429 属于暂时性错误，仍然重试。
_RETRYABLE_4XX = frozenset({408, 409, 429})


def _is_retryable(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and 400 <= status < 500 and status not in _RETRYABLE_4XX:
        return False
    return True


async def _embed_with_retry(
    embed_fn,
    texts: list[str],
    *,
    model: str,
    where: str,
) -> list[list[float]]:
    """调用 embed_fn(texts)，失败时指数退避重试。

    embed_fn 可以是同步函数（放进线程执行，不阻塞事件循环）或协程函数。
    认证失败、参数错误等 4xx 不重试。重试用尽后抛出最后一次的异常。
    """
    last_error: BaseException | None = None
    for attempt in range(1, EMBED_MAX_ATTEMPTS + 1):
        try:
            if inspect.iscoroutinefunction(embed_fn):
                result = await embed_fn(texts)
            else:
                result = await asyncio.to_thread(embed_fn, texts)
            logger.debug("Embedding succeeded: model=%s, where=%s, attempt=%d", model, where, attempt)
            return result
        except Exception as e:
            last_error = e
            if not _is_retryable(e) or attempt == EMBED_MAX_ATTEMPTS:
                logger.error(
                    "Embedding failed after %d attempt(s): model=%s, where=%s, error=%s",
                    attempt, model, where, str(e),
                )
                raise
            delay = EMBED_BASE_DELAY_S * (2 ** (attempt - 1))
            logger.warning(
                "Embedding failed (attempt %d/%d), retrying in %.1f seconds: model=%s, where=%s, error=%s",
                attempt, EMBED_MAX_ATTEMPTS, delay, model, where, str(e),
            )
            await asyncio.sleep(delay)
    raise last_error  # type: ignore[misc]  # 循环必然在 return 或 raise 中结束，这里只为类型检查


def create_ollama_gateway(config: OllamaConfig) -> "OllamaGateway":
    """创建 Ollama 网关实例。"""
    return OllamaGateway(config)


def create_openai_gateway(config: OpenAICompatConfig) -> "OpenAICompatGateway":
    """创建 OpenAI 兼容接口网关实例。"""
    return OpenAICompatGateway(config)


class OllamaGateway:
    """Ollama 模型网关。

    使用 langchain-ollama 的 ChatOllama 和 OllamaEmbeddings。
    """

    def __init__(self, config: OllamaConfig) -> None:
        self._config = config
        self._chat_model = config.chat_model
        self._embedding_model = config.embedding_model
        self._embedding_dim = config.embedding_dim
        self._host_masked = _mask_url(config.host)

        # ChatOllama 客户端（用于对话）
        self._chat_client = ChatOllama(
            model=config.chat_model,
            base_url=config.host,
            temperature=0.0,
            # Ollama 支持 seed 参数用于确定性输出
            # 注意：Ollama 本身通过环境变量设置随机种子，这里预留配置
        )

        # OllamaEmbeddings 客户端（用于向量）
        self._embed_client = OllamaEmbeddings(
            model=config.embedding_model,
            base_url=config.host,
        )

    @property
    def name(self) -> str:
        return f"ollama:{self._chat_model}"

    @property
    def embedding_model(self) -> str:
        return self._embedding_model

    @property
    def embedding_dim(self) -> int | None:
        return self._embedding_dim

    async def chat(self, messages: list[ChatMessage], *, temperature: float = 0.0) -> str:
        """调用 Ollama 对话模型。

        日志脱敏：只记录模型名和地址前缀，不记录完整 URL。
        """
        logger.debug(
            "Calling Ollama chat model: model=%s, host=%s, temperature=%s",
            self._chat_model,
            self._host_masked,
            temperature,
        )
        try:
            result = await self._chat_client.ainvoke(messages)
            return str(result.content)
        except Exception as e:
            logger.error(
                "Ollama chat failed: model=%s, host=%s, error=%s",
                self._chat_model,
                self._host_masked,
                str(e),
            )
            raise

    async def chat_stream(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        """流式调用 Ollama 对话模型。"""
        logger.debug(
            "Calling Ollama chat stream: model=%s, host=%s, temperature=%s",
            self._chat_model,
            self._host_masked,
            temperature,
        )
        try:
            async for chunk in self._chat_client.astream(messages):
                if chunk.content:
                    yield str(chunk.content)
        except Exception as e:
            logger.error(
                "Ollama chat stream failed: model=%s, host=%s, error=%s",
                self._chat_model,
                self._host_masked,
                str(e),
            )
            raise

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """调用 Ollama 向量模型，带重试和指数退避。

        最多重试 3 次，初始等待 1 秒，每次翻倍。
        """
        logger.debug(
            "Calling Ollama embedding model: model=%s, host=%s, text_count=%d",
            self._embedding_model,
            self._host_masked,
            len(texts),
        )
        return await _embed_with_retry(
            self._embed_client.embed_documents,
            texts,
            model=self._embedding_model,
            where=self._host_masked,
        )


class OpenAICompatGateway:
    """OpenAI 兼容接口模型网关。

    使用 langchain-openai 的 ChatOpenAI 和 AlibabaBailianOpenAIEmbeddings。
    支持阿里百炼等 OpenAI 兼容 API。
    """

    def __init__(self, config: OpenAICompatConfig) -> None:
        self._config = config
        self._chat_model = config.chat_model
        self._embedding_model = config.embedding_model
        self._base_url_masked = _mask_url(config.base_url)
        self._api_key_ref = config.api_key_ref  # 保存占位符，用于日志脱敏

        # 解析 API Key（向量与对话可以是不同的服务商）
        self._api_key = self._resolve_api_key()
        self._chat_api_key = config.resolve_chat_api_key()
        self._chat_base_url = config.chat_base_url or config.base_url
        self._api_key_masked = _mask_api_key(config.api_key_ref)
        # 对话地址可能与向量地址不同，对话日志用 _chat_base_url_masked，向量日志用 _base_url_masked
        self._chat_base_url_masked = _mask_url(self._chat_base_url)

        # ChatOpenAI 客户端（用于对话）
        self._chat_client = ChatOpenAI(
            model=config.chat_model,
            base_url=self._chat_base_url,
            api_key=self._chat_api_key or _MISSING_KEY,
            temperature=0.0,
            # OpenAI 兼容接口支持 seed 参数用于确定性输出
        )

        # Alibaba Bailian Embeddings 客户端（用于向量）
        # 使用自定义的 AlibabaBailianOpenAIEmbeddings 以处理 Bailian 的 API 格式
        self._embed_client = AlibabaBailianOpenAIEmbeddings(
            api_key=self._api_key or _MISSING_KEY,
            api_base=config.base_url,
            model=config.embedding_model,
        )

    def _resolve_api_key(self) -> str | None:
        """从环境变量解析 API Key。"""
        return self._config.resolve_api_key()

    async def aclose(self) -> None:
        """关闭异步 HTTP 客户端。

        必须在创建这些客户端的事件循环里调用。否则循环关闭后客户端才被垃圾回收，
        终端会刷出 "Event loop is closed" 的回溯。关闭失败只记日志，不影响调用方。
        """
        for client in (
            getattr(self._chat_client, "root_async_client", None),
            getattr(self._embed_client, "async_client", None),
        ):
            close = getattr(client, "close", None)
            if close is None:
                continue
            try:
                await close()
            except Exception as exc:  # 关闭是尽力而为
                logger.debug("关闭异步客户端失败：%s", exc)

    def missing_credentials(self) -> list[str]:
        """返回缺失密钥的提示列表，全部齐全时为空。提示里只有环境变量名。"""
        problems = [
            _missing_key_message(self._chat_api_key, self._config.chat_api_key_ref or self._config.api_key_ref, "对话模型"),
            _missing_key_message(self._api_key, self._config.api_key_ref, "向量模型"),
        ]
        return list(dict.fromkeys(m for m in problems if m))  # 去重并保持顺序

    @property
    def name(self) -> str:
        return f"openai:{self._chat_model}"

    @property
    def embedding_model(self) -> str:
        return self._embedding_model

    @property
    def embedding_dim(self) -> int | None:
        """返回向量维度。"""
        try:
            dims = {
                "text-embedding-3-large": 3072,
                "text-embedding-3-medium": 1024,
                "text-embedding-3-small": 1536,
                "text-embedding-ada-002": 1536,
                "text-embedding-v3": 1024,  # 阿里百炼 text-embedding-v3 维度为 1024
            }
            return dims.get(self._embedding_model)
        except Exception:
            return None

    async def chat(self, messages: list[ChatMessage], *, temperature: float = 0.0) -> str:
        """调用 OpenAI 兼容接口对话模型。

        日志脱敏：只记录模型名和 base_url 前缀，不记录完整 URL 或 API key。
        """
        logger.debug(
            "Calling OpenAI chat model: model=%s, base_url=%s, api_key=%s, temperature=%s",
            self._chat_model,
            self._chat_base_url_masked,
            self._api_key_masked,
            temperature,
        )
        try:
            result = await self._chat_client.ainvoke(messages)
            return str(result.content)
        except Exception as e:
            logger.error(
                "OpenAI chat failed: model=%s, base_url=%s, error=%s",
                self._chat_model,
                self._chat_base_url_masked,
                str(e),
            )
            raise

    async def chat_stream(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        """流式调用 OpenAI 兼容接口对话模型。"""
        logger.debug(
            "Calling OpenAI chat stream: model=%s, base_url=%s, temperature=%s",
            self._chat_model,
            self._chat_base_url_masked,
            temperature,
        )
        try:
            async for chunk in self._chat_client.astream(messages):
                if chunk.content:
                    yield str(chunk.content)
        except Exception as e:
            logger.error(
                "OpenAI chat stream failed: model=%s, base_url=%s, error=%s",
                self._chat_model,
                self._chat_base_url_masked,
                str(e),
            )
            raise

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """调用 OpenAI 兼容接口向量模型，带重试和指数退避。

        最多重试 3 次，初始等待 1 秒，每次翻倍。
        """
        logger.debug(
            "Calling OpenAI embedding model: model=%s, base_url=%s, text_count=%d",
            self._embedding_model,
            self._base_url_masked,
            len(texts),
        )
        # 每次调用 embed() 时才读取 self._embed_client，所以替换客户端后立即生效
        return await _embed_with_retry(
            self._embed_client.embed_documents,
            texts,
            model=self._embedding_model,
            where=self._base_url_masked,
        )
