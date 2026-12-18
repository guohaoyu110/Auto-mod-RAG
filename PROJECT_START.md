# 汽车改装 RAG 项目启动指南

## 已完成的工作

### 1. 规格文档（Kiro Specs）
位于 `.kiro/specs/auto-mod-knowledge-qa/`：

- **[requirements.md](kiro-spec://create?featureName=auto-mod-knowledge-qa&documentType=requirements)**：完整的需求文档，包含13个需求
- **[design.md](kiro-spec://create?featureName=auto-mod-knowledge-qa&documentType=design)**：详细的设计文档，包含20条正确性属性
- **[tasks.md](kiro-spec://create?featureName=auto-mod-knowledge-qa&documentType=tasks)**：实施计划，包含19组具体任务

### 2. 项目结构
创建了完整的项目目录结构：

```
auto-mod-rag/
├── .kiro/specs/auto-mod-knowledge-qa/   # 规格文档
├── config/                             # 配置文件
├── corpus/                             # 语料文档
├── src/autmod/                         # 源代码目录
├── tests/                              # 测试代码
├── deploy/                             # 部署配置
├── artifacts/                          # 生成产物
├── eval/                               # 评测工具
├── README.md                           # 项目说明
├── setup.py                            # Python包配置
└── init_project.sh                     # 初始化脚本
```

### 3. 核心配置文件
- `config/pipeline.yaml`：离线入库配置（切块参数、检索设置）
- `config/models.yaml`：模型配置（Ollama/OpenAI切换）
- `.env.example`：环境变量模板

## 下一步行动

### 1. 初始化项目
```bash
# 在 auto-mod-rag 目录下
chmod +x init_project.sh
./init_project.sh
```

### 2. 配置环境
1. 编辑 `.env` 文件设置你的配置
2. 将实际文档放入 `corpus/raw/` 目录
3. 更新 `corpus/manifest.yaml` 添加文档信息

### 3. 开始开发
按照任务清单顺序实现功能：

1. **Wave 0**：基础模块和测试框架
   - 文档解析器 (1.1-1.5)
   - 清洗标准化 (2.1-2.3)
   - 分类与元数据提取 (3.1-3.5)
   - 属性测试框架 (14.1-14.2)
   - 单元测试 (15.1-15.3)

2. **Wave 1**：在线问答流程
   - 问题理解模块 (6.1-6.3)
   - 检索与重排模块 (7.1-7.5)
   - 答案生成模块 (8.1-8.4)
   - API服务 (9.1-9.4)

3. **Wave 2**：部署和集成测试
   - 部署配置 (11.1-11.4)
   - 语料管理 (12.1-12.3)
   - 评测框架 (13.1-13.4)
   - 集成测试 (16.1-16.3)

### 4. 创建 GitHub 仓库
```bash
# 需要先登录 GitHub CLI
gh auth login

# 创建仓库
gh repo create auto-mod-rag --private --description "汽车改装私有化 RAG 知识问答系统" --source=. --remote=origin --push
```

## 设计亮点

### 中文友好的需求文档
- EARS 关键词已转换为中文（当/如果/对于/则/应）
- 保留英文术语如 metadata、chunk、RAG
- 用户角色简化：销售人员、销售经理、老板

### 离线/在线分离设计
- **离线链路**：文档解析 → 清洗 → 分类 → 切块 → 向量化
- **在线链路**：问题理解 → 检索 → 重排 → 答案生成 → 流式输出

### 可追溯的答案
- 每条回答都标注引用编号 [C1]、[C2]
- 价格信息包含报价口径和生效日期
- 冲突价格明确列出

### 实用的演示级系统
- 支持约50份文档的实际测试
- 完整的离线评测框架
- 本地模型和云端模型可切换
- Docker + Nginx 私有化部署

## 技术要点

1. **向量索引**：本地 NumPy 矩阵，支持 metadata 过滤
2. **结构化切块**：保持标题、步骤、表格的完整性
3. **多路检索**：适配检索 + SKU 检索 + 通用检索
4. **阈值判断**：基于 CrossEncoder 分数的可靠答案过滤
5. **流式输出**：SSE 事件流，实时显示答案

## 后续建议

1. **先收集实际文档**：从厂商网站、内部资料收集约50份文档
2. **创建测试集**：标注500+个问题，覆盖5个知识类别
3. **从简单开始**：先实现PDF解析和基本检索，再逐步添加复杂功能
4. **定期评测**：用评测框架对比不同配置的效果

项目已经准备就绪，可以开始编码实现了！