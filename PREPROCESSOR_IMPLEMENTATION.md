# 预处理模块实现总结

## 已完成功能

已实现完整的离线代码库摘要生成系统，符合以下需求：

### ✅ 核心功能

1. **文件级摘要生成**
   - 为每个代码文件生成一个摘要文件（`.summary.json`）
   - 包含文件路径、文件名、文件功能摘要

2. **类和函数摘要**
   - 按出现顺序和缩进提取类、函数
   - 递归处理嵌套的类和函数
   - 每个摘要包含：
     - **类**：类名、属性列表、功能摘要
     - **函数**：函数名、函数签名、功能摘要

3. **Main代码处理**
   - 识别非类/函数的代码
   - 汇总到 `__MAIN__` 并生成摘要
   - 自动过滤import语句

4. **批量处理**
   - 遍历整个代码库
   - 支持排除目录和文件
   - 进度显示和错误处理

## 实现细节

### 1. 数据模型 (`models/schemas.py`)

定义了完整的数据结构：
- `FileSummary`: 文件摘要
- `ClassSummary`: 类摘要（包含嵌套项）
- `FunctionSummary`: 函数摘要（包含嵌套项）
- `CodeItemSummary`: 统一的代码项抽象

### 2. AST提取器 (`src/preprocessor/ast_extractor.py`)

- 使用Python `ast` 模块解析代码
- 提取类、函数、属性、签名等信息
- 递归处理嵌套结构
- 识别Main代码（非类/函数部分）
- 过滤import语句

### 3. 摘要生成器 (`src/preprocessor/summarizer.py`)

- 使用LangChain + LLM生成摘要
- 分别为文件、类、函数设计提示词
- 递归生成嵌套结构的摘要
- 支持自定义LLM模型

### 4. 批量处理器 (`src/preprocessor/batch_processor.py`)

- 遍历代码库文件
- 批量生成摘要
- 保存为JSON格式
- 支持加载和查询摘要

### 5. 命令行工具 (`scripts/generate_summaries.py`)

- 完整的命令行接口
- 支持配置参数
- 错误处理和进度显示

## 文件结构

```
metarag-code-review/
├── models/
│   └── schemas.py                    # 数据模型
├── src/preprocessor/
│   ├── __init__.py
│   ├── ast_extractor.py              # AST解析
│   ├── summarizer.py                 # 摘要生成
│   ├── batch_processor.py            # 批量处理
│   └── README.md                     # 模块文档
├── config/
│   └── settings.py                   # 配置管理
├── scripts/
│   └── generate_summaries.py         # 命令行工具
└── examples/
    └── generate_summaries_example.py # 使用示例
```

## 使用方法

### 快速开始

1. **配置环境变量**
   ```bash
   export OPENAI_API_KEY="your-api-key"
   ```

2. **运行批量处理**
   ```bash
   python scripts/generate_summaries.py /path/to/repo
   ```

3. **查看生成的摘要**
   - 摘要文件保存在 `./summaries/` 目录
   - 每个代码文件对应一个 `.summary.json` 文件

### 输出示例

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
              "line_end": 30,
              "nested_items": []
            }
          }
        ]
      }
    }
  ]
}
```

## 技术特点

1. **递归处理**：完整支持嵌套类和函数的摘要生成
2. **结构化输出**：使用Pydantic确保数据格式一致
3. **LangChain集成**：使用LangChain的LLMChain和PromptTemplate
4. **错误处理**：优雅处理解析错误和API错误
5. **可扩展性**：易于扩展支持其他编程语言

## 下一步

预处理模块已完成，可以：

1. **集成到向量库**：将摘要向量化并存储到向量库
2. **增量更新**：只处理变更的文件
3. **多语言支持**：扩展支持JavaScript/TypeScript等
4. **性能优化**：批量API调用、缓存机制

## 注意事项

- 需要有效的OpenAI API Key
- 生成摘要会消耗API调用，注意成本控制
- 大型代码库处理时间较长，建议分批处理
- 某些语法错误的文件可能无法解析


