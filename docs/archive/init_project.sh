#!/bin/bash
# 项目初始化脚本

set -e

echo "🚗 汽车改装 RAG 系统初始化"
echo "=============================="

# 检查 Python 版本
if ! python3 -c "import sys; assert sys.version_info >= (3, 10), 'Python 3.10+ required'"; then
    echo "❌ 需要 Python 3.10 或更高版本"
    exit 1
fi

# 创建虚拟环境
echo "📦 创建虚拟环境..."
python3 -m venv venv
source venv/bin/activate

# 安装依赖
echo "📦 安装依赖..."
pip install --upgrade pip
pip install -e .[dev]

# 复制配置文件
echo "⚙️  设置配置文件..."
cp .env.example .env
echo "⚠️  请编辑 .env 文件设置你的配置"

# 创建示例配置文件
cat > config/vehicle_aliases.yaml << 'EOF'
# 车型别名表
- alias: "野马"
  canonical: "Ford Mustang"
- alias: "野马GT"
  canonical: "Ford Mustang GT"
- alias: "GTR"
  canonical: "Nissan GT-R"
- alias: "911"
  canonical: "Porsche 911"
- alias: "M3"
  canonical: "BMW M3"
EOF

cat > config/category_rules.yaml << 'EOF'
# 知识类别关键词规则
vehicle_fitment:
  keywords: ["适配", "可安装", "适用车型", "fitment", "compatible"]
  weight: 1.0

sku_lookup:
  keywords: ["SKU", "编码", "货号", "型号", "product code"]
  weight: 1.0

quote_rule:
  keywords: ["价格", "报价", "费用", "price", "cost", "报价口径"]
  weight: 1.0

installation_guide:
  keywords: ["安装", "步骤", "教程", "安装说明", "installation", "install"]
  weight: 1.0

troubleshooting:
  keywords: ["故障", "问题", "排查", "解决", "troubleshooting", "FAQ"]
  weight: 1.0
EOF

cat > config/sku_prefixes.yaml << 'EOF'
# SKU 编码前缀
- BRK  # 刹车系统
- SUS  # 悬挂系统
- EXH  # 排气系统
- ECU  # 电控单元
- WHL  # 轮毂
- TIR  # 轮胎
- INT  # 内饰
- EXT  # 外观
- PER  # 性能件
- SAF  # 安全件
EOF

# 创建语料清单示例
cat > corpus/manifest.yaml << 'EOF'
version: 1.0
documents:
  - id: doc_001
    source_name: "刹车片安装指南.pdf"
    file_type: pdf
    topic: installation_guide
    origin: "厂商文档"
    usage_note: "公开技术文档"
    
  - id: doc_002
    source_name: "2025年报价单.xlsx"
    file_type: xlsx
    topic: quote_rule
    origin: "内部报价系统导出"
    usage_note: "内部使用，包含价格和生效日期"
    
  - id: doc_003
    source_name: "常见故障排查.md"
    file_type: markdown
    topic: troubleshooting
    origin: "技术支持记录整理"
    usage_note: "基于实际客户问题整理"
EOF

echo ""
echo "✅ 初始化完成！"
echo ""
echo "下一步操作："
echo "1. 编辑 .env 文件设置你的配置"
echo "2. 将源文档放入 corpus/raw/ 目录"
echo "3. 更新 corpus/manifest.yaml 添加文档信息"
echo "4. 运行测试：pytest tests/"
echo "5. 构建索引：python -m autmod.cli ingest"
echo ""
echo "虚拟环境已激活，使用 'deactivate' 退出"
echo "项目根目录：$(pwd)"