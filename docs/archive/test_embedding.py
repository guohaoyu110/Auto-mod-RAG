"""Test embedding configuration."""
import asyncio
import os
from pathlib import Path

# 加载 .env
env_path = Path('.') / '.env'
with open(env_path) as f:
    for line in f:
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            key, value = line.split('=', 1)
            os.environ[key] = value

from autmod.models.gateway import create_ollama_gateway, create_openai_gateway
from autmod.config import load_config

config = load_config()
print(f'Backend: {config.models.backend}')
print(f'Chat Model: {config.models.openai.chat_model}')
print(f'Embedding Model: {config.models.openai.embedding_model}')

# 创建 gateway
if config.models.backend == 'openai':
    gateway = create_openai_gateway(config.models.openai)
else:
    gateway = create_ollama_gateway(config.models.ollama)

print(f'Gateway: {gateway.name}')
print(f'Embedding Model: {gateway.embedding_model}')

# 测试向量化
async def test():
    texts = ['测试句子1', '测试句子2']
    try:
        vectors = await gateway.embed(texts)
        print(f'✅ 向量化成功，向量维度: {len(vectors[0])}')
    except Exception as e:
        print(f'❌ 向量化失败: {e}')

asyncio.run(test())
