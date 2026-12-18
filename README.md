# 汽车改装私有化 RAG 知识问答系统

面向汽车改装销售与技术支持场景的私有化知识问答系统，整合 SKU 目录、车型适配、报价规则、安装说明及技术 FAQ 等非结构化资料。

## 项目概述

本系统帮助汽车改装店的销售人员、销售经理和老板快速查找产品信息：
- **车型适配**：某款车能否安装某个改装件
- **SKU 查询**：产品编码对应的价格和规格
- **报价口径**：价格是否含税、含安装
- **安装指导**：详细的安装步骤和注意事项
- **故障排查**：常见问题和解决方案

## 核心特性

- **多格式文档支持**：PDF、DOCX、XLSX、Markdown、TXT、HTML
- **结构化切块**：保持文档结构完整（标题、步骤、表格行）
- **智能检索**：向量检索 + CrossEncoder 重排 + 元数据过滤
- **答案可追溯**：每条回答都标注原文出处
- **模型灵活切换**：支持 Ollama 本地模型和 OpenAI 兼容接口
- **私有化部署**：Docker + Nginx，资料不离本地服务器

## 技术栈

- **后端**：Python + FastAPI
- **向量模型**：BGE-M3
- **重排模型**：BGE-reranker-v2-m3
- **对话模型**：Qwen2.5（默认）或 OpenAI 兼容模型
- **向量检索**：本地 NumPy 矩阵（支持 metadata 过滤）
- **文档解析**：pdfplumber、python-docx、openpyxl
- **部署**：Docker + Docker Compose + Nginx

## 项目结构

```
auto-mod-rag/
├── .kiro/specs/auto-mod-knowledge-qa/  # Kiro 规格文档
├── config/                             # 配置文件
├── corpus/                             # 语料文档
├── src/autmod/                         # 源代码
├── tests/                              # 测试代码
├── deploy/                             # 部署配置
├── artifacts/                          # 生成产物
└── eval/                               # 评测工具
```

## 快速开始

### 1. 环境准备

```bash
# 克隆仓库
git clone <repository-url>
cd auto-mod-rag

# 安装依赖
pip install -r requirements.txt

# 安装 Ollama（可选，用于本地模型）
# 参考：https://ollama.com/
```

### 2. 配置系统

1. 复制环境变量模板：
   ```bash
   cp .env.example .env
   ```

2. 编辑 `.env` 文件，设置模型后端和路径。

### 3. 添加知识文档

将源文档放入 `corpus/raw/` 目录，然后创建语料清单 `corpus/manifest.yaml`。

### 4. 构建索引

```bash
python -m src.autmod.cli ingest --config config/pipeline.yaml
```

### 5. 启动服务

```bash
# 开发模式
python -m src.autmod.cli serve --config config/pipeline.yaml

# 生产部署
docker-compose up -d
```

### 6. 使用系统

访问 API 接口：
- 问答接口：`POST /v1/ask`
- 健康检查：`GET /v1/health`

或使用提供的 Web 界面。

## 设计理念

### 离线链路（入库）
1. **文档解析** → 结构化片段
2. **清洗标准化** → 统一格式
3. **分类提取** → metadata 标注
4. **结构化切块** → 保持文档逻辑完整
5. **向量化索引** → 本地存储

### 在线链路（问答）
1. **问题理解** → 车型/SKU 标准化
2. **检索重排** → 向量 + CrossEncoder
3. **证据选择** → 多路融合
4. **答案生成** → 带引用编号的流式输出

## 评测体系

系统包含完整的离线评测框架：
- **500+ 标注问题**：覆盖 5 类知识
- **黄金证据标注**：不依赖 chunk 编号
- **检索指标**：Hit@K、MRR
- **答案指标**：关键事实覆盖率

## 后续步骤

1. **添加实际文档**：收集约 50 份汽车改装相关文档
2. **标注测试集**：创建 500+ 标注问题
3. **调优参数**：测试不同 chunk 大小和检索策略
4. **部署验证**：在测试服务器上运行完整流程

## 许可证

MIT License

## 联系方式

如有问题或建议，请通过项目 Issues 提交。