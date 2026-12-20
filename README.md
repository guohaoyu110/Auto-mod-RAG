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
- **智能检索**：向量检索 + BM25 关键词检索（RRF 融合），支持车型、SKU、年款、配置过滤。演示版未做 CrossEncoder 重排
- **答案可追溯**：每条回答都标注原文出处
- **模型可切换**：默认使用云端接口（对话 DeepSeek，向量阿里云百炼，均为 OpenAI 兼容接口）。本地 Ollama 可切换，未验证
- **部署**：Docker Compose + Nginx，仅限内网演示（API 无鉴权）。容器部署未做冒烟测试。问题和资料片段会发送给云端模型服务商

## 技术栈

- **后端**：Python + FastAPI
- **对话模型**：DeepSeek（默认，OpenAI 兼容接口）
- **向量模型**：阿里云百炼 text-embedding-v3（默认，OpenAI 兼容接口）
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
├── eval/                               # 黄金数据集（questions.jsonl）
└── scripts/                            # 评测、校验与入库检查脚本
```

## 快速开始

### 1. 环境准备

```bash
# 克隆仓库
git clone <repository-url>
cd auto-mod-rag

# 安装依赖（需要 Python 3.10 或更高版本）
pip install -r requirements.txt
pip install -e .        # 必须执行，否则 autmod 包无法被导入

# 本地模型 Ollama 可选，未验证。参考：https://ollama.com/
```

### 2. 配置系统

1. 复制环境变量模板：
   ```bash
   cp .env.example .env
   ```

2. 编辑 `.env`，填入两个必填密钥。变量名以 `.env.example` 为准：
   - `DEEPSEEK_API_KEY`：对话模型，问答必需
   - `ALIBABA_EMBED_API_KEY`：阿里云百炼向量模型，入库与问答都需要

   其余变量（模型名、目录路径）有默认值。`.env` 已被 `.gitignore` 忽略，不要提交。

### 3. 添加知识文档

将源文档放入 `corpus/raw/`，并在 `corpus/manifest.yaml` 中登记。仓库已附带示例登记。

### 4. 构建索引

在项目根目录执行：

```bash
python -m src.autmod.cli ingest
```

入库会调用向量模型接口。

### 5. 启动服务

Web 界面：

```bash
./run_streamlit.sh
```

`run_streamlit.sh` 固定读取仓库内的 `.venv`（`source .venv/bin/activate`）。没有 `.venv` 时，直接运行：

```bash
PYTHONPATH=. streamlit run src/autmod/ui/app.py
```

容器部署（API 与 Nginx，未做容器冒烟测试）：

```bash
docker compose -f deploy/docker-compose.yml up -d --build
```

### 6. 使用系统

容器部署后可访问的 API 接口：
- 问答接口：`POST /v1/ask`
- 健康检查：`GET /v1/health`

或使用第 5 步的 Web 界面。

## 设计理念

### 离线链路（入库）
1. **文档解析** → 结构化片段
2. **清洗标准化** → 统一格式
3. **分类提取** → metadata 标注
4. **结构化切块** → 保持文档逻辑完整
5. **向量化索引** → 本地存储

### 在线链路（问答）
1. **问题理解** → 车型/SKU 标准化
2. **检索** → 向量与关键词混合检索（RRF 融合），演示版无重排
3. **证据选择** → 多路融合
4. **答案生成** → 带引用编号的答案（非流式）

## 评测体系

系统包含离线评测框架：
- **45 道标注问题**（正例 30、负例 15）：覆盖 5 类知识，开发集 16 题、测试集 29 题
- **黄金证据标注**：不依赖 chunk 编号
- **检索指标**：Hit@K、MRR
- **答案指标**：关键事实覆盖率

运行评测（会调用云端模型，每题约 3 次调用，产生少量费用）：

```bash
python scripts/run_eval.py --split dev     # 开发集，用于选参数
python scripts/run_eval.py --split test    # 测试集，只报告最终数字
```

## 后续步骤

1. **添加实际文档**：当前语料 54 份，其中 19 份为合成演示数据
2. **扩充标注问题**：当前 45 题，样本少于需求要求的 150 题
3. **调优参数**：测试不同 chunk 大小和检索策略
4. **部署验证**：在测试服务器上运行完整流程

## 语料授权

- **第三方资料**：`corpus/` 中的第三方资料（厂商手册、零件表、网页与论坛内容）由作者在已获授权的前提下用于本项目的使用与公开发布。这些资料不适用本仓库的 MIT 许可证。每份资料的来源网址记录在 `corpus/manifest.yaml`。
- **维基百科条目**：`fj_072_txt_zh_wiki_landcruiser.txt` 的内容来自中文维基百科，采用 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) 许可。使用时需要署名，并以相同方式共享。
- **合成演示数据**：`demo_088` 至 `demo_091`，以及清单中来源网址为 example.com 占位地址的 `fj_073` 至 `fj_087`，为项目组原创。其中的价格、适配结论与日期均为虚构，不得当作真实报价或真实适配结论使用。

## 许可证

代码：MIT（见 LICENSE）；语料：见上节

## 联系方式

如有问题或建议，请通过项目 Issues 提交。
