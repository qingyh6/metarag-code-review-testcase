# PR变更分析工具

## 功能说明

这个工具可以分析PR（Pull Request）的代码变更，并生成三个列表文件：

- **read_list**: 本次代码没有直接修改但是有影响的文件（如上层调用）
- **write_list**: 直接修改的代码文件
- **new_list**: 新增的代码文件，与当前仓库没有依赖

## 使用方法

### 方式1: 从PR URL分析（推荐）

```bash
# 最简单的方式：自动从PR URL解析仓库
python scripts/analyze_pr.py \
    --pr-url https://github.com/owner/repo/pull/123 \
    --output-dir ./pr_analysis_output

# 如果已克隆仓库，可以指定本地路径（更快）
python scripts/analyze_pr.py \
    --pr-url https://github.com/owner/repo/pull/123 \
    --repo-path /path/to/repo \
    --output-dir ./pr_analysis_output
```

### 方式2: 从分支对比分析

```bash
python scripts/analyze_pr.py \
    --base-branch main \
    --feature-branch feature/new-feature \
    --repo-path /path/to/repo \
    --output-dir ./pr_analysis_output
```

### 使用GitHub URL作为仓库路径

```bash
# 如果PR URL无法自动解析，可以手动指定GitHub URL
python scripts/analyze_pr.py \
    --pr-url https://github.com/owner/repo/pull/123 \
    --repo-path https://github.com/owner/repo \
    --output-dir ./pr_analysis_output
```

## 参数说明

- `--pr-url`: PR链接（与`--base-branch`二选一）。如果提供此参数，`--repo-path`可选（会自动从PR URL解析）
- `--base-branch`: 基础分支（与`--feature-branch`一起使用）
- `--feature-branch`: 功能分支（与`--base-branch`一起使用）
- `--repo-path`: 仓库本地路径或GitHub URL（使用`--pr-url`时可选，使用分支对比时必需）
- `--output-dir`: 输出目录（默认: `./pr_analysis_output`）
- `--exclude-dirs`: 排除的目录列表（默认: `.git`, `__pycache__`, `node_modules`, `.venv`, `venv`）
- `--exclude-files`: 排除的文件列表

## 输出文件

工具会在输出目录生成以下文件：

### 基础文件（向后兼容）
1. **read_list.txt**: 被影响但未直接修改的文件列表
2. **write_list.txt**: 直接修改的文件列表
3. **new_list.txt**: 新增的文件列表
4. **pr_change_lists.json**: 包含所有三个列表的JSON文件

### 调用链文件（新增）
5. **read_list_with_chains.txt**: 包含函数调用链的read_list（可读格式）
6. **write_list_with_chains.txt**: 包含函数调用链的write_list（可读格式）
7. **pr_change_lists_with_chains.json**: 包含完整调用链信息的JSON文件

### 调用链格式说明

调用链文件包含以下信息：
- **文件路径**: 受影响的文件
- **函数信息**: 受影响的函数名称和行号
- **调用链**: 从调用者到被修改函数的完整调用路径

示例格式：
```
文件: src/api.py
  受影响的函数:
    - handle_request (行 45)
      调用链:
        main -> api.handle_request -> database.query
        router.route -> api.handle_request
```

## GitHub API支持

为了获取PR信息，工具会优先使用GitHub API。你可以通过以下方式提供认证：

### 使用环境变量

```bash
export GITHUB_TOKEN=your_github_token
python scripts/analyze_pr.py --pr-url https://github.com/owner/repo/pull/123 --repo-path /path/to/repo
```

### 获取GitHub Token

1. 访问 https://github.com/settings/tokens
2. 生成一个新的Personal Access Token
3. 设置环境变量 `GITHUB_TOKEN`

**注意**: 如果没有提供GitHub Token，工具会尝试使用git命令获取PR信息，这需要PR分支已经在本地或可以fetch。

## 工作原理

1. **获取PR变更**: 通过GitHub API或git命令获取PR的变更文件列表
2. **提取函数变更**: 从变更文件中提取被修改的函数（不仅仅是文件级别）
3. **构建调用图**: 
   - 使用AST静态分析构建函数调用关系图
   - 使用动态追踪（sys.settrace）记录运行时调用链
   - 使用字节码分析增强调用关系识别
4. **生成调用链**: 为每个被修改的函数找到所有调用路径（从入口点到被修改函数）
5. **分类文件**:
   - **write_list**: 在PR中被修改或新增的文件，包含被修改的函数和调用链
   - **new_list**: 新增且与当前仓库没有依赖的文件
   - **read_list**: 通过调用链分析，找到调用被修改函数的文件和完整的调用路径

### 调用链分析技术

- **AST静态分析**: 通过解析Python AST树，提取函数定义和调用关系
- **动态追踪**: 使用`sys.settrace()`和`sys.setprofile()`追踪运行时函数调用
- **字节码分析**: 分析Python字节码，识别函数调用指令
- **反向调用图**: 构建从被修改函数到调用者的反向路径，找到所有影响链

## 示例

```bash
# 分析GitHub上的PR
python scripts/analyze_pr.py \
    --pr-url https://github.com/python/cpython/pull/12345 \
    --repo-path https://github.com/python/cpython \
    --output-dir ./output

# 分析本地仓库的分支差异
python scripts/analyze_pr.py \
    --base-branch main \
    --feature-branch feature/add-new-api \
    --repo-path /path/to/local/repo \
    --output-dir ./output
```

## 注意事项

1. 工具主要支持Python代码分析，其他语言的代码文件会被识别但不会进行调用图分析
2. 调用图分析基于AST解析，可能无法完全识别所有动态调用关系
3. 如果PR分支不在本地，需要先fetch或使用GitHub API token
4. 对于大型仓库，构建调用图可能需要一些时间

## 故障排除

### 无法获取PR信息

如果遇到"无法获取PR变更文件"的错误：

1. **使用GitHub API**: 设置`GITHUB_TOKEN`环境变量
2. **手动fetch PR**: 
   ```bash
   git fetch origin pull/123/head:pr-123
   ```
3. **使用分支对比**: 使用`--base-branch`和`--feature-branch`参数

### 调用链分析限制

调用链分析结合了静态分析和动态追踪，但仍可能无法完全识别：
- 动态调用（通过字符串或反射，如`getattr(obj, func_name)()`）
- 装饰器包装的函数（可能被识别为装饰器函数而非原函数）
- 通过`__getattr__`等方法动态生成的调用
- C扩展模块中的函数调用
- 异步函数调用（需要特殊处理）

**改进建议**:
- 对于动态调用，可以结合运行时测试来补充调用链
- 对于装饰器，可以配置装饰器展开规则
- 对于异步代码，可以使用`asyncio`特定的追踪机制

### 调用链深度限制

默认最大调用链深度为5层，可以通过修改代码中的`max_depth`参数调整。过深的调用链可能：
- 包含大量不相关的路径
- 增加分析时间
- 产生循环依赖问题

