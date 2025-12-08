# 预处理模块 - 代码库摘要生成

## 功能说明

这个模块用于离线生成代码库的摘要。它会：

1. **遍历代码库**：扫描所有支持的代码文件
2. **AST解析**：提取每个文件中的类、函数、属性等结构信息
3. **生成摘要**：使用LLM为文件、类、函数生成功能摘要
4. **保存摘要**：将摘要保存为JSON文件，每个代码文件对应一个摘要文件

## 摘要文件格式

每个摘要文件（`.summary.json`）包含：

- **文件信息**：文件路径、文件名
- **文件摘要**：文件整体功能描述
- **Main代码摘要**：非类/函数的代码摘要（如果有）
- **类和函数列表**：按出现顺序排列，每个包含：
  - 名称和签名
  - 功能摘要
  - 行号范围
  - 嵌套的类/函数（递归）

## 使用方法

### 1. 配置环境变量

创建 `.env` 文件（参考 `.env.example`）：

```bash
OPENAI_API_KEY=your-api-key
DEFAULT_MODEL=gpt-3.5-turbo
SUMMARY_OUTPUT_DIR=./summaries
```

### 2. 命令行使用

```bash
# 基本用法
python scripts/generate_summaries.py /path/to/repo

# 指定输出目录和模型
python scripts/generate_summaries.py /path/to/repo \
    --output-dir ./my_summaries \
    --model gpt-4

# 排除特定目录和文件
python scripts/generate_summaries.py /path/to/repo \
    --exclude-dirs node_modules .git __pycache__ \
    --exclude-files __init__.py
```

### 3. Python API使用

```python
from src.preprocessor import BatchProcessor

# 创建处理器
processor = BatchProcessor(
    output_dir="./summaries",
    model_name="gpt-3.5-turbo"
)

# 处理整个代码库
failed_files = processor.process_repository(
    repo_path="/path/to/repo",
    exclude_dirs=['.git', '__pycache__', 'node_modules']
)

# 处理单个文件
summary = processor.process_file("/path/to/file.py")

# 加载已生成的摘要
summary = processor.get_summary_for_file(
    file_path="/path/to/file.py",
    repo_root="/path/to/repo"
)
```

## 模块结构

- **`ast_extractor.py`**: AST解析器，提取代码结构
- **`summarizer.py`**: 摘要生成器，使用LangChain和LLM生成摘要
- **`batch_processor.py`**: 批量处理器，遍历代码库并生成摘要

## 输出示例

生成的摘要文件示例：

```json
{
  "file_path": "src/main.py",
  "file_name": "main.py",
  "file_summary": "主程序入口文件，负责初始化和启动应用",
  "main_code_summary": "包含应用启动逻辑和配置加载",
  "items": [
    {
      "item_type": "class",
      "class_summary": {
        "name": "Application",
        "attributes": ["config", "logger"],
        "summary": "应用程序主类，管理应用生命周期",
        "line_start": 10,
        "line_end": 50,
        "nested_items": [
          {
            "item_type": "function",
            "function_summary": {
              "name": "run",
              "signature": "() -> None",
              "summary": "启动应用程序",
              "line_start": 20,
              "line_end": 30
            }
          }
        ]
      }
    }
  ]
}
```

## 注意事项

1. **成本控制**：生成摘要会调用LLM API，注意控制成本
2. **处理时间**：大型代码库可能需要较长时间
3. **错误处理**：某些文件可能解析失败（语法错误等），会记录在失败列表中
4. **增量更新**：可以只处理变更的文件，避免重复生成

## 扩展支持

当前主要支持Python，可以扩展支持：
- JavaScript/TypeScript（使用tree-sitter）
- Java（使用tree-sitter-java）
- 其他语言


