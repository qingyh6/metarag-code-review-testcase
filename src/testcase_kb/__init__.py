"""
测试用例知识库生成模块

核心模块：
- ast_analyzer: AST分析器，提取代码节点和生成AST指纹
- generator: 知识库生成器，构建完整的测试用例知识库
- incremental_updater: 增量更新器，基于AST指纹进行增量更新
"""

from .ast_analyzer import ASTAnalyzer
from .generator import TestCaseKnowledgeBaseGenerator, generate_test_case_knowledge_base
from .incremental_updater import IncrementalUpdater, update_knowledge_base_incremental

__all__ = [
    "ASTAnalyzer",
    "TestCaseKnowledgeBaseGenerator",
    "generate_test_case_knowledge_base",
    "IncrementalUpdater",
    "update_knowledge_base_incremental",
]








