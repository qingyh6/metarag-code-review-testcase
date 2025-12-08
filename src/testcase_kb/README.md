# 测试用例知识库系统

基于AST指纹的测试用例知识库生成和增量更新系统。

## 核心特性

1. **AST指纹为核心标识**：所有代码节点（方法/代码块）的匹配、关联、追溯均基于AST指纹，解决改名失效问题
2. **分层构建**：严格对齐「原子层（方法/代码块）→ 业务场景层 → 异常层 → 跨模块链路层」
3. **增量更新**：支持代码变更后仅更新受影响的节点，无需全量重建
4. **可验证**：每一步输出可校验的中间产物，确保知识库准确性

## 架构

### 核心模块

- **ast_analyzer.py**: AST分析器，提取代码节点和生成AST指纹
- **generator.py**: 知识库生成器，构建完整的测试用例知识库
- **incremental_updater.py**: 增量更新器，基于AST指纹进行增量更新

### 数据模型

- **CodeBlock**: 代码块模型（最小逻辑单元），绑定AST指纹
- **TestCaseEntry**: 原子层信息（方法/类），包含AST指纹和代码块列表
- **TestCaseScenario**: 测试场景，关联代码块ID
- **TestCaseKnowledgeBase**: 知识库根结构，包含全局索引

## 使用示例

### 1. 生成知识库（全量构建）

```python
from src.testcase_kb import generate_test_case_knowledge_base

# 生成知识库
kb_path = generate_test_case_knowledge_base(
    repo_source="https://github.com/owner/repo",
    regenerate_summaries=True,  # 是否重新生成代码摘要
)

print(f"知识库已生成: {kb_path}")
```

### 2. 使用生成器类（更灵活）

```python
from pathlib import Path
from src.testcase_kb import TestCaseKnowledgeBaseGenerator

generator = TestCaseKnowledgeBaseGenerator(
    summary_root="./summaries",
    kb_output_dir="./test_case_kb",
)

kb_path = generator.generate(
    repo_source="./local_repo",
    branch="main",
    regenerate_summaries=True,
)
```

### 3. 增量更新（代码变更后）

```python
from pathlib import Path
from src.testcase_kb import update_knowledge_base_incremental

# 增量更新知识库
updated_kb_path = update_knowledge_base_incremental(
    kb_path=Path("./test_case_kb/repo_test_case_kb_20240101_120000.json"),
    repo_root=Path("./local_repo"),
    base_commit="abc123",  # 基准commit（可选）
    head_commit="def456",  # 目标commit（可选，默认HEAD）
)

print(f"知识库已更新: {updated_kb_path}")
```

### 4. 手动指定变更文件

```python
from pathlib import Path
from src.testcase_kb import IncrementalUpdater

updater = IncrementalUpdater(repo_root=Path("./local_repo"))

# 手动指定变更文件
changed_files = [
    Path("./local_repo/src/module1/file1.py"),
    Path("./local_repo/src/module2/file2.py"),
]

# 加载现有知识库
import json
with open("kb.json", "r") as f:
    kb_data = json.load(f)
    kb = TestCaseKnowledgeBase(**kb_data)

# 执行增量更新
updated_kb = updater.update_knowledge_base(kb, changed_files)

# 保存更新后的知识库
with open("kb_updated.json", "w") as f:
    json.dump(updated_kb.model_dump(), f, indent=2, default=str)
```

## 工作流程

### 步骤1：代码库静态分析

```python
from src.testcase_kb import ASTAnalyzer
from pathlib import Path

analyzer = ASTAnalyzer(repo_root=Path("./repo"))
nodes, blocks = analyzer.analyze_repository(Path("./repo"))

print(f"提取了 {len(nodes)} 个代码节点，{len(blocks)} 个代码块")
```

### 步骤2：构建原子层

原子层由 `TestCaseEntry` 和 `CodeBlock` 组成，每个Entry包含：
- AST指纹（用于匹配）
- 稳定位置标识
- 关联的代码块列表
- 变更统计信息

### 步骤3：构建上层用例

基于原子层聚合生成：
- **业务场景层** (`ScenarioCase`): 聚合多个原子用例
- **异常层** (`ExceptionCase`): 覆盖异常/边界情况
- **跨模块链路层** (`CrossModuleChain`): 描述跨模块协同

### 步骤4：全局信息填充

生成全局索引：
- `ast_fingerprint_index`: AST指纹→节点ID映射
- `risk_summary`: 全局风险摘要
- `tag_dictionary`: 全局标签字典

### 步骤5：增量更新

当代码变更时：
1. 检测变更文件（通过Git或手动指定）
2. 分析变更文件，提取新的AST节点和代码块
3. 匹配变更的AST指纹
4. 仅更新受影响的节点
5. 更新全局索引

## AST指纹机制

### 指纹生成

AST指纹通过以下步骤生成：
1. 将AST节点转换为规范化结构（剔除名称）
2. 计算MD5哈希

### 指纹匹配

- **方法/类匹配**：通过 `file_path:component_name` 定位，然后比较AST指纹
- **代码块匹配**：通过行号范围定位，然后比较AST指纹
- **改名处理**：如果名称变更但指纹匹配，添加到 `alias_names` 列表

### 稳定位置标识

格式：`file_path:start_line-end_line`

例如：`src/stock.py:15-28`

## 注意事项

1. **AST分析限制**：当前仅支持Python代码，其他语言需要扩展
2. **性能考虑**：大型代码库的全量分析可能较慢，建议使用增量更新
3. **Git依赖**：增量更新需要Git仓库，确保代码库已初始化Git
4. **代码摘要**：知识库生成依赖代码摘要，确保摘要已生成或设置 `regenerate_summaries=True`

## 扩展开发

### 添加新的代码块类型

在 `models.py` 中扩展 `LOGIC_TYPES`：

```python
LOGIC_TYPES = {
    "calculation", "validation", "branch", 
    "exception", "call", "assignment",
    "your_new_type"  # 新增类型
}
```

### 自定义AST指纹算法

在 `ast_analyzer.py` 中修改 `_normalize_ast` 方法，调整规范化策略。

### 自定义场景生成规则

在 `config/testcase_rules.yaml` 中添加领域规则，或修改 `generator.py` 中的规则匹配逻辑。





























