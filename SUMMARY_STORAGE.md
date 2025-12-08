# 代码库摘要存储和使用说明

## 📍 摘要存储位置

### 默认存储路径

**目录**: `./summaries/` (项目根目录下的 `summaries` 文件夹)

**文件命名规则**: 
- 原始文件: `src/main.py`
- 摘要文件: `summaries/src/main.py.summary.json`

**目录结构示例**:
```
metarag-code-review/
├── summaries/                    ← 摘要存储目录
│   ├── src/
│   │   ├── main.py.summary.json
│   │   └── utils/
│   │       └── helper.py.summary.json
│   └── tests/
│       └── test_main.py.summary.json
└── ...
```

### 配置存储位置

可以通过以下方式修改存储位置：

**方式1: 环境变量**
```bash
export SUMMARY_OUTPUT_DIR="./my_summaries"
```

**方式2: .env文件**
```bash
SUMMARY_OUTPUT_DIR=./my_summaries
```

**方式3: 命令行参数**
```bash
python scripts/generate_summaries.py /path/to/repo --output-dir ./my_summaries
```

**方式4: Python代码**
```python
processor = BatchProcessor(output_dir="./my_summaries")
```

## 🚀 如何开始

### 第一步：环境准备

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 设置API Key
export OPENAI_API_KEY="your-openai-api-key"

# 或创建.env文件
echo "OPENAI_API_KEY=your-api-key" > .env
```

### 第二步：验证功能完整性

运行验证脚本，确保所有功能正常：

```bash
python scripts/verify_summaries.py
```

这会检查：
- ✅ AST提取是否正确
- ✅ 摘要生成是否完整（需要API调用）
- ✅ 存储和加载是否正常
- ✅ 递归嵌套处理是否正确

### 第三步：生成代码库摘要

**命令行方式（推荐）**:
```bash
# 基本用法
python scripts/generate_summaries.py /path/to/your/repo

# 查看进度和结果
# 摘要会自动保存到 ./summaries/ 目录
```

**Python API方式**:
```python
from src.preprocessor import BatchProcessor

processor = BatchProcessor()
processor.process_repository("/path/to/your/repo")
```

### 第四步：查看生成的摘要

```bash
# 列出所有摘要文件
find summaries -name "*.summary.json"

# 查看某个文件的摘要
cat summaries/src/main.py.summary.json | jq .

# 统计摘要数量
find summaries -name "*.summary.json" | wc -l
```

## ✅ 功能完整性检查

根据图示要求，已完整实现以下功能：

### 1. AST解析 ✅
- [x] 解析文件结构（imports、functions、classes、main）
- [x] 识别顶层函数（如 `function f1`）
- [x] 识别类定义（如 `Class C1`）
- [x] 识别Main代码（非类/函数部分）

### 2. 递归嵌套处理 ✅
- [x] 类内方法提取（如 `function C1-f1`）
- [x] 嵌套类支持
- [x] 嵌套函数支持
- [x] 递归摘要生成

### 3. 摘要生成 ✅
- [x] 文件摘要（File Summary）
- [x] 类摘要（Class Summary，包含属性）
- [x] 函数摘要（Function Summary，包含签名）
- [x] Main代码摘要（__MAIN__ Summary）

### 4. 信息完整性 ✅
- [x] 文件路径和名称
- [x] 类名和属性列表
- [x] 函数名和完整签名
- [x] 行号范围（line_start, line_end）

### 5. 过滤功能 ✅
- [x] Import语句过滤（Main代码中不包含imports）
- [x] 目录排除
- [x] 文件排除

### 6. 存储和检索 ✅
- [x] JSON格式存储
- [x] 路径映射保持
- [x] 加载和查询功能

## 📊 摘要文件格式

每个 `.summary.json` 文件包含完整的结构化信息：

```json
{
  "file_path": "src/sample.py",
  "file_name": "sample.py",
  "file_summary": "文件功能摘要...",
  "main_code_summary": "__MAIN__代码摘要（如果有）",
  "items": [
    {
      "item_type": "function",
      "function_summary": {
        "name": "f1",
        "signature": "() -> None",
        "summary": "函数f1的功能摘要",
        "line_start": 5,
        "line_end": 7,
        "nested_items": []
      }
    },
    {
      "item_type": "class",
      "class_summary": {
        "name": "C1",
        "attributes": ["attr1", "attr2"],
        "summary": "类C1的功能摘要",
        "line_start": 9,
        "line_end": 20,
        "nested_items": [
          {
            "item_type": "function",
            "function_summary": {
              "name": "function_C1_f1",
              "signature": "(self) -> None",
              "summary": "方法C1-f1的功能摘要",
              "line_start": 12,
              "line_end": 14,
              "nested_items": []
            }
          },
          {
            "item_type": "function",
            "function_summary": {
              "name": "function_C1_f2",
              "signature": "(self) -> None",
              "summary": "方法C1-f2（新函数）的功能摘要",
              "line_start": 16,
              "line_end": 18,
              "nested_items": []
            }
          }
        ]
      }
    }
  ]
}
```

## 🔍 使用摘要

### 加载摘要

```python
from src.preprocessor import BatchProcessor

processor = BatchProcessor()

# 方式1: 通过文件路径获取
summary = processor.get_summary_for_file(
    file_path="/path/to/repo/src/main.py",
    repo_root="/path/to/repo"
)

# 方式2: 直接加载摘要文件
summary = processor.load_summary("summaries/src/main.py.summary.json")

# 使用摘要信息
if summary:
    print(f"文件: {summary.file_name}")
    print(f"摘要: {summary.file_summary}")
    print(f"类和函数数: {len(summary.items)}")
    
    # 遍历类和函数
    for item in summary.items:
        if item.item_type == 'class':
            print(f"类: {item.class_summary.name}")
            print(f"  属性: {item.class_summary.attributes}")
            # 遍历嵌套方法
            for nested in item.class_summary.nested_items:
                if nested.item_type == 'function':
                    print(f"  方法: {nested.function_summary.name}")
```

## 📝 总结

### 存储位置
- **默认**: `./summaries/` 目录
- **格式**: 每个代码文件对应一个 `.summary.json` 文件
- **路径**: 保持与源代码相同的相对路径结构

### 如何开始
1. 设置 `OPENAI_API_KEY` 环境变量
2. 运行 `python scripts/verify_summaries.py` 验证功能
3. 运行 `python scripts/generate_summaries.py /path/to/repo` 生成摘要
4. 查看 `summaries/` 目录中的 `.summary.json` 文件

### 功能完整性
✅ **所有图示要求的功能已完整实现！**

- AST解析完整
- 递归嵌套处理完整
- 摘要生成完整
- 存储和检索完整
- 过滤功能完整

**可以开始使用了！** 🎉


