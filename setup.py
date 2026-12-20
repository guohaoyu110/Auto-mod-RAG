from setuptools import setup, find_packages

setup(
    name="autmod-rag",
    version="0.1.0",
    description="Automotive Modification RAG Knowledge Q&A System",
    author="Haoyu Guo",
    author_email="haoyuguo@usc.edu",
    url="https://github.com/guohaoyu110/Auto-mod-RAG",
    license="MIT",
    packages=find_packages(where="src"),
    package_dir={"": "src"},
    python_requires=">=3.10",
    install_requires=[
        "fastapi>=0.104.0",
        "uvicorn>=0.24.0",
        "langchain-ollama>=0.1.0",
        "langchain-openai>=0.0.5",
        "pdfplumber>=0.10.0",
        "python-docx>=0.8.11",
        "python-pptx>=0.6.21",
        "openpyxl>=3.1.2",
        "jieba>=0.42.1",
        "rank-bm25>=0.2.2",
        "numpy>=1.24.0",
        "pyyaml>=6.0.0",
        "httpx>=0.25.0",
        "hypothesis>=6.0.0",
        "pytest>=7.4.0",
    ],
    extras_require={
        "dev": [
            "pytest-asyncio>=0.21.0",
            "black>=23.0.0",
            "ruff>=0.1.0",
            "mypy>=1.0.0",
        ],
    },
    entry_points={
        "console_scripts": [
            "autmod=autmod.cli:main",
        ],
    },
)