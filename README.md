# Meta-RAG代码审查系统

基于LangChain实现的智能代码审查系统，通过Meta-RAG技术提供开发者视角和测试者视角的代码分析。

## 系统架构

```
交互层 → 输入解析 → 代码变更解析 → Meta-RAG检索 → LLM推理 → 结果输出
                                    ↑
                              向量库（函数摘要）
                                    ↑
                              预处理模块
```

## 核心特性

1. **函数级变更检测**: 使用AST解析识别新增/修改的函数
2. **调用链分析**: 自动分析函数调用关系，找出相关函数
3. **Meta-RAG检索**: 从向量库检索相关函数摘要和上下文
4. **双视角分析**: 
   - 开发者视角：代码质量、潜在bug、最佳实践
   - 测试者视角：功能影响、测试建议、边界情况
5. **多输出渠道**: 支持飞书机器人、多维表格、前端页面

## 技术栈

- **LangChain**: 核心框架，提供RAG、链式调用、向量存储集成
- **Chroma/FAISS**: 向量数据库
- **OpenAI/Anthropic**: LLM推理
- **Tree-sitter**: 多语言AST解析
- **NetworkX**: 调用链图分析

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置环境变量

```bash
# 豆包（Doubao）API配置
export ARK_API_KEY="your-ark-api-key"
export ARK_BASE_URL="https://ark.cn-beijing.volces.com/api/v3"  # 可选，默认值
export DEFAULT_MODEL="doubao-seed-1-6-lite-251015"  # 可选，默认值

# 或创建.env文件（推荐）
cat > .env << EOF
ARK_API_KEY=your-ark-api-key
ARK_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
DEFAULT_MODEL=doubao-seed-1-6-lite-251015
EOF
```

**注意**: 系统已配置为使用豆包（Doubao）大模型，详细配置说明请参考 [DOUBAO_SETUP.md](./DOUBAO_SETUP.md)

### 3. 预处理代码库（生成函数摘要）⭐ **重要：离线一次性操作**

这是**离线一次性操作**，为代码库生成摘要文件。

#### 📍 摘要存储位置

- **默认目录**: `./summaries/` (可通过环境变量 `SUMMARY_OUTPUT_DIR` 配置)
- **文件格式**: 每个代码文件对应一个 `.summary.json` 文件
- **路径映射**: 
  - `src/main.py` → `summaries/src/main.py.summary.json`
  - `utils/helper.py` → `summaries/utils/helper.py.summary.json`

#### 🚀 快速开始

**步骤1: 验证功能**
```bash
# 运行验证脚本，确保所有功能正常
python scripts/verify_summaries.py
```

**步骤2: 生成摘要（命令行）**
```bash
# 本地仓库
python scripts/generate_summaries.py /path/to/repo

# GitHub仓库（推荐！）
python scripts/generate_summaries.py https://github.com/owner/repo

# 指定分支
python scripts/generate_summaries.py https://github.com/owner/repo --branch main

# 完整参数
python scripts/generate_summaries.py https://github.com/owner/repo \
    --output-dir ./summaries \
    --model doubao-seed-1-6-lite-251015 \
    --exclude-dirs .git __pycache__ node_modules \
    --keep-clone  # 保留克隆的仓库
```

**支持的格式**:
- 本地路径: `/path/to/repo`
- GitHub HTTPS: `https://github.com/owner/repo`
- GitHub SSH: `git@github.com:owner/repo.git`

详细说明请参考 [GITHUB_SUPPORT.md](./GITHUB_SUPPORT.md)

**步骤3: 查看生成的摘要**
```bash
# 列出所有摘要文件
find summaries -name "*.summary.json"

# 查看某个文件的摘要
cat summaries/src/main.py.summary.json | jq .
```

#### Python API方式：

```python
from src.preprocessor import BatchProcessor

processor = BatchProcessor(
    output_dir="./summaries",
    model_name="gpt-3.5-turbo"
)

# 处理整个代码库
failed_files = processor.process_repository("path/to/repo")

# 处理单个文件
summary = processor.process_file("path/to/file.py")

# 加载已生成的摘要
summary = processor.get_summary_for_file(
    file_path="path/to/repo/src/main.py",
    repo_root="path/to/repo"
)
```

#### 📋 摘要文件内容

每个 `.summary.json` 包含：
- ✅ 文件路径、文件名
- ✅ 文件功能摘要
- ✅ `__MAIN__`代码摘要（非类/函数的代码）
- ✅ 类和函数列表（按出现顺序）：
  - 类：名称、属性、摘要、嵌套方法
  - 函数：名称、签名、摘要、嵌套项
- ✅ 递归处理所有嵌套结构

#### 📚 详细文档

- [快速开始指南](./QUICK_START.md) - 完整的使用说明
- [功能检查清单](./FEATURE_CHECKLIST.md) - 功能完整性验证
- [预处理模块文档](./src/preprocessor/README.md) - 模块详细说明

### 4. 审查PR

```python
from src.example_implementation import CodeReviewSystem

system = CodeReviewSystem()
result = system.review_pr("owner/repo", pr_number=123)

print(result['developer_comment'])
print(result['test_suggestion'])
```

## 项目结构

```
metarag-code-review/
├── src/
│   ├── input_parser/       # PR/MR输入解析
│   ├── code_analyzer/      # AST解析和调用链分析
│   ├── vector_store/       # 向量库管理
│   ├── retrieval/          # Meta-RAG检索
│   ├── llm_chains/         # LLM推理链
│   ├── output/             # 结果输出
│   └── preprocessor/       # 批量预处理
├── config/                 # 配置文件
├── models/                 # 数据模型
└── tests/                  # 测试用例
```

## 为什么选择LangChain？

1. **模块化设计**: 每个组件都可以独立替换和测试
2. **丰富的集成**: 支持多种LLM、向量库、文档加载器
3. **RAG优化**: 内置多种RAG策略和优化技术
4. **结构化输出**: 支持Pydantic模型，确保输出格式一致
5. **易于扩展**: 可以轻松添加新的分析链和输出渠道

## 技术评估

详细的技术可行性分析请参考 [tech_assessment.md](./tech_assessment.md)

## 实现计划

详细的实现步骤请参考 [implementation_plan.md](./implementation_plan.md)

## 示例代码

核心实现示例请参考 [src/example_implementation.py](./src/example_implementation.py)

## 测试用例知识库生成

现在可以基于任意代码仓库快速构建“测试用例知识库”，用于定位受影响功能与精准测试范围。

```python
from src.testcase_kb import generate_test_case_knowledge_base

# 在此处替换为你的仓库链接或本地路径
kb_path = generate_test_case_knowledge_base(
    "https://github.com/owner/repo",
    branch="main",
    keep_clone=False,          # 需要保留临时克隆时设为True
    regenerate_summaries=True  # 已生成摘要时可设为False以复用
)

print("知识库已生成:", kb_path)
```

生成的JSON文件包含每个函数/类的摘要、风险标签以及建议测试场景，可直接作为后续精准测试的参考知识库。

## 贡献

欢迎提交Issue和Pull Request！

## 许可证

MIT License

# metarag-code-review-testcase
