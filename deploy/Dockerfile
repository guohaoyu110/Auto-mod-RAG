# Auto-Mod Knowledge QA API 镜像
# 构建上下文为项目根目录（见 docker-compose.yml），忽略规则见 Dockerfile.dockerignore。
FROM python:3.11-slim

# 系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# 非 root 用户
RUN useradd --create-home --shell /bin/bash autmod

# 工作目录必须是 /app：config/pipeline.yaml 与代码里的元数据路径（config/...）是相对路径
WORKDIR /app

# 先装依赖，便于缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 运行所需的代码与配置。不复制 .env，密钥只通过 compose 的 env_file 在运行时注入。
COPY src/ ./src/
COPY config/ ./config/
# 启动时 load_config 会调用 load_manifest，它检查清单中每个 file_path 对应的文件是否存在，
# 因此原始语料（corpus/raw，约 18MB）也必须在镜像中。
COPY corpus/manifest.yaml ./corpus/manifest.yaml
COPY corpus/raw/ ./corpus/raw/

# 索引与追踪目录由 compose 以只读方式挂载到 /app/artifacts；这里只保留挂载点
RUN mkdir -p /app/artifacts

USER autmod

# 包位于 /app/src/autmod，所以 PYTHONPATH 指向 /app/src
ENV PYTHONPATH=/app/src
ENV HF_HUB_OFFLINE=1

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8000/v1/health', timeout=5)" || exit 1

CMD ["uvicorn", "autmod.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
