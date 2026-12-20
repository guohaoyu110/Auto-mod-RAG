# DeepSeek 配置指南

## 快速开始

本项目的对话模型使用 DeepSeek。向量模型不是 DeepSeek，使用阿里云百炼（见下文）。按照以下步骤配置即可使用：

### 1. 创建 .env 文件

从 `.env.example` 复制创建 `.env` 文件：

```bash
cp .env.example .env
```

### 2. 填写 DeepSeek API Key

1. 访问 [DeepSeek 平台](https://platform.deepseek.com/api_keys) 获取 API Key
2. 编辑 `.env` 文件，找到 `DEEPSEEK_API_KEY` 行
3. 将占位符替换为你的实际 API Key

```env
DEEPSEEK_API_KEY=<你的实际 API Key>
```

### 3. 选择模型

`.env` 文件中可以配置对话模型（`.env.example` 中的默认值即可）：

```env
# 对话模型
DEEPSEEK_CHAT_MODEL=deepseek-chat
```

可用模型：
- **deepseek-chat**: 标准对话模型（默认）
- **deepseek-reasoner**: 推理模型（适合复杂问题）

向量模型使用阿里云百炼，需要同时配置 `ALIBABA_EMBED_API_KEY`，模型名默认为 `text-embedding-v3`。

### 4. 确认模型配置

`config/models.yaml` 当前的 `backend` 为 `openai`（OpenAI 兼容接口）。对话地址指向 DeepSeek，向量地址指向阿里云百炼。一般不需要修改：

```yaml
backend: "openai"

openai:
  base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1"   # 向量：阿里云百炼
  api_key: "${ALIBABA_EMBED_API_KEY}"
  chat_base_url: "https://api.deepseek.com"                        # 对话：DeepSeek
  chat_api_key: "${DEEPSEEK_API_KEY}"
  chat_model: "${DEEPSEEK_CHAT_MODEL}"
  embedding_model: "${ALIBABA_EMBED_MODEL}"
```

### 5. 运行应用

```bash
# 启动 Streamlit UI（完整步骤见 README 第 5 步）
PYTHONPATH=. streamlit run src/autmod/ui/app.py
```

## 配置说明

### .env 文件字段

| 字段 | 说明 | 默认值 |
|------|------|--------|
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥（对话，必填） | 无 |
| `DEEPSEEK_CHAT_MODEL` | 对话模型名称 | `deepseek-chat` |
| `ALIBABA_EMBED_API_KEY` | 阿里云百炼 API 密钥（向量，必填） | 无 |
| `ALIBABA_EMBED_MODEL` | 向量模型名称 | `text-embedding-v3` |

## 安全提示

1. **不要提交 API Key 到 Git**
   - `.env` 文件已在 `.gitignore` 中，不会被提交
   - 确保 `DEEPSEEK_API_KEY` 与 `ALIBABA_EMBED_API_KEY` 只在 `.env` 中填写

2. **API Key 权限**
   - DeepSeek API Key 具有读写权限
   - 建议在 DeepSeek 平台限制 API Key 的 IP 白名单

3. **环境变量**
   - 配置系统使用环境变量安全地传递密钥
   - 密钥不会写入日志或配置哈希

## 故障排查

### 1. "API Key 未加载" 错误

检查 `.env` 文件。下面的命令只输出匹配行的数量，不输出密钥内容：

```bash
# 确认文件存在
ls -la .env

# 确认 API Key 行存在且非空
grep -c "^DEEPSEEK_API_KEY=." .env
```

### 2. "Connection refused" 错误

确认 `config/models.yaml` 中的地址：对话为 `https://api.deepseek.com`，向量为阿里云百炼地址。网络需要能访问这两个地址。

### 3. "Model not found" 错误

检查模型名称是否正确：
```env
DEEPSEEK_CHAT_MODEL=deepseek-chat
```

可用模型：`deepseek-chat`、`deepseek-reasoner`。向量模型 `ALIBABA_EMBED_MODEL` 应与建索引时的模型一致（默认 `text-embedding-v3`），否则 `/v1/health` 会报告向量模型不一致，问答会拒绝回答。

### 4. 模型响应慢

- DeepSeek API 响应时间通常在 2-5 秒
- 如果长时间无响应，检查网络连接

## 切换到本地 Ollama（未验证）

本地 Ollama 后端可以切换，但没有用它完成过验证。切换后向量模型会变化，需要重新入库，否则问答会因向量模型不一致而拒绝回答。

1. 编辑 `config/models.yaml`，将 `backend` 改为 `ollama`。`ollama` 段的值以该文件为准，当前为：

```yaml
backend: "ollama"

ollama:
  host: "http://localhost:11434"
  chat_model: "deepseek-r1:8b"
  embedding_model: "qwen3-embedding:0.6b"
  embedding_dim: 768
```

2. 重新入库（`python -m src.autmod.cli ingest`），然后重启应用。
