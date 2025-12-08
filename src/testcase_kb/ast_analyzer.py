"""
AST分析器：提取代码节点和生成AST指纹（核心模块）

核心功能：
1. 解析Python代码生成AST
2. 提取函数/类/代码块节点
3. 生成AST指纹（剔除名称后的结构哈希）
4. 识别代码块逻辑类型
"""

from __future__ import annotations

import ast
import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass
class CodeNode:
    """代码节点基础信息"""
    node_type: str  # "function", "class", "method", "decorator"
    name: str  # 节点名称
    start_line: int
    end_line: int
    file_path: str
    signature: Optional[str] = None
    ast_fingerprint: str = ""  # AST指纹
    stable_location: str = ""  # 稳定位置标识


@dataclass
class CodeBlockInfo:
    """代码块信息"""
    block_id: str
    start_line: int
    end_line: int
    logic_type: str  # "calculation", "validation", "branch", "exception", "call", "assignment"
    description: str
    ast_fingerprint: str
    stable_location: str
    parent_node: Optional[str] = None  # 所属的父节点名称


class ASTAnalyzer:
    """AST分析器：提取代码节点和生成AST指纹"""

    def __init__(self, repo_root: Optional[Path] = None):
        self.repo_root = repo_root
        self._node_counter = 0
        self._block_counter = 0

    def analyze_file(self, file_path: Path) -> Tuple[List[CodeNode], List[CodeBlockInfo]]:
        """
        分析单个Python文件，提取所有代码节点和代码块
        
        Returns:
            (nodes, blocks): 代码节点列表和代码块列表
        """
        try:
            code = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            logger.warning("无法读取文件 %s: %s", file_path, e)
            return [], []

        try:
            tree = ast.parse(code, filename=str(file_path))
        except SyntaxError as e:
            logger.warning("文件 %s 语法错误，跳过: %s", file_path, e)
            return [], []

        nodes: List[CodeNode] = []
        blocks: List[CodeBlockInfo] = []
        relative_path = self._get_relative_path(file_path)

        # 提取函数和类节点
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                code_node = self._extract_function_node(node, relative_path, code)
                if code_node:
                    nodes.append(code_node)
                    # 提取函数内的代码块
                    func_blocks = self._extract_code_blocks(
                        node, relative_path, code_node.name, code
                    )
                    blocks.extend(func_blocks)
            elif isinstance(node, ast.ClassDef):
                code_node = self._extract_class_node(node, relative_path)
                if code_node:
                    nodes.append(code_node)
                    # 提取类内方法的代码块
                    for item in node.body:
                        if isinstance(item, ast.FunctionDef):
                            method_blocks = self._extract_code_blocks(
                                item, relative_path, f"{code_node.name}.{item.name}", code
                            )
                            blocks.extend(method_blocks)

        return nodes, blocks

    def _extract_function_node(
        self, node: ast.FunctionDef, file_path: str, source_code: str
    ) -> Optional[CodeNode]:
        """提取函数节点信息"""
        try:
            signature = self._get_function_signature(node, source_code)
            ast_fp = self._generate_ast_fingerprint(node)
            stable_loc = self._build_stable_location(file_path, node.lineno, node.end_lineno or node.lineno)

            return CodeNode(
                node_type="function" if not self._is_method(node) else "method",
                name=node.name,
                start_line=node.lineno,
                end_line=node.end_lineno or node.lineno,
                file_path=file_path,
                signature=signature,
                ast_fingerprint=ast_fp,
                stable_location=stable_loc,
            )
        except Exception as e:
            logger.warning("提取函数节点失败 %s: %s", node.name, e)
            return None

    def _extract_class_node(self, node: ast.ClassDef, file_path: str) -> Optional[CodeNode]:
        """提取类节点信息"""
        try:
            ast_fp = self._generate_ast_fingerprint(node)
            stable_loc = self._build_stable_location(file_path, node.lineno, node.end_lineno or node.lineno)

            return CodeNode(
                node_type="class",
                name=node.name,
                start_line=node.lineno,
                end_line=node.end_lineno or node.lineno,
                file_path=file_path,
                signature=None,
                ast_fingerprint=ast_fp,
                stable_location=stable_loc,
            )
        except Exception as e:
            logger.warning("提取类节点失败 %s: %s", node.name, e)
            return None

    def _extract_code_blocks(
        self, node: ast.FunctionDef, file_path: str, parent_name: str, source_code: str
    ) -> List[CodeBlockInfo]:
        """提取函数内的代码块（if/for/while/try等）"""
        blocks: List[CodeBlockInfo] = []

        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.For, ast.While, ast.Try, ast.With)):
                block_info = self._extract_single_block(child, file_path, parent_name, source_code)
                if block_info:
                    blocks.append(block_info)

        return blocks

    def _extract_single_block(
        self, node: ast.AST, file_path: str, parent_name: str, source_code: str
    ) -> Optional[CodeBlockInfo]:
        """提取单个代码块信息"""
        try:
            start_line = node.lineno
            end_line = node.end_lineno or start_line

            # 识别代码块类型
            logic_type = self._identify_logic_type(node)
            description = self._generate_block_description(node, source_code)
            ast_fp = self._generate_ast_fingerprint(node)
            stable_loc = self._build_stable_location(file_path, start_line, end_line)

            self._block_counter += 1
            block_id = f"C{self._block_counter:03d}"

            return CodeBlockInfo(
                block_id=block_id,
                start_line=start_line,
                end_line=end_line,
                logic_type=logic_type,
                description=description,
                ast_fingerprint=ast_fp,
                stable_location=stable_loc,
                parent_node=parent_name,
            )
        except Exception as e:
            logger.warning("提取代码块失败: %s", e)
            return None

    def _identify_logic_type(self, node: ast.AST) -> str:
        """识别代码块的逻辑类型"""
        if isinstance(node, ast.If):
            return "validation"  # if通常用于校验
        elif isinstance(node, (ast.For, ast.While)):
            return "calculation"  # 循环通常用于计算
        elif isinstance(node, ast.Try):
            return "exception"  # try用于异常处理
        elif isinstance(node, ast.With):
            return "call"  # with通常用于资源调用
        else:
            return "branch"  # 默认分支类型

    def _generate_block_description(self, node: ast.AST, source_code: str) -> str:
        """生成代码块的描述"""
        lines = source_code.split("\n")
        start_line = node.lineno - 1
        end_line = min(node.end_lineno or start_line + 1, len(lines)) - 1

        # 提取代码块的第一行作为描述
        if start_line < len(lines):
            first_line = lines[start_line].strip()
            if len(first_line) > 100:
                first_line = first_line[:100] + "..."
            return first_line

        return "代码块"

    def _generate_ast_fingerprint(self, node: ast.AST) -> str:
        """
        生成AST指纹：剔除名称后的结构哈希
        
        核心算法：
        1. 将AST节点转换为规范化结构（剔除名称）
        2. 计算MD5哈希
        """
        normalized = self._normalize_ast(node)
        hash_obj = hashlib.md5(normalized.encode("utf-8"))
        return hash_obj.hexdigest()

    def _normalize_ast(self, node: ast.AST) -> str:
        """
        规范化AST：剔除名称，保留结构
        
        策略：
        - 函数名、变量名 -> "NAME"
        - 保留操作符、关键字、结构
        """
        if isinstance(node, ast.FunctionDef):
            # 函数：保留参数结构，但参数名改为占位符
            args_str = self._normalize_args(node.args)
            body_str = self._normalize_body(node.body)
            return f"FunctionDef({args_str}){body_str}"
        elif isinstance(node, ast.ClassDef):
            # 类：保留继承结构，但类名改为占位符
            bases_str = ",".join("Base" for _ in node.bases)
            body_str = self._normalize_body(node.body)
            return f"ClassDef({bases_str}){body_str}"
        elif isinstance(node, ast.If):
            # if语句：保留条件结构
            test_str = self._normalize_expr(node.test)
            body_str = self._normalize_body(node.body)
            orelse_str = self._normalize_body(node.orelse) if node.orelse else ""
            return f"If({test_str}){body_str}{orelse_str}"
        elif isinstance(node, ast.For):
            # for循环：保留迭代结构
            target_str = "TARGET"
            iter_str = self._normalize_expr(node.iter)
            body_str = self._normalize_body(node.body)
            return f"For({target_str}in{iter_str}){body_str}"
        elif isinstance(node, ast.While):
            # while循环
            test_str = self._normalize_expr(node.test)
            body_str = self._normalize_body(node.body)
            return f"While({test_str}){body_str}"
        elif isinstance(node, ast.Try):
            # try语句：保留异常处理结构
            body_str = self._normalize_body(node.body)
            handlers_str = "".join(f"Except({self._normalize_body(h.body)})" for h in node.handlers)
            return f"Try({body_str}){handlers_str}"
        else:
            # 其他节点：使用类型名
            return type(node).__name__

    def _normalize_args(self, args: ast.arguments) -> str:
        """规范化函数参数"""
        arg_names = ["arg" for _ in args.args]
        defaults = ["default" for _ in args.defaults]
        return f"args={len(arg_names)},defaults={len(defaults)}"

    def _normalize_body(self, body: List[ast.AST]) -> str:
        """规范化函数体"""
        if not body:
            return "[]"
        # 只保留语句类型，不保留具体内容
        stmt_types = [type(stmt).__name__ for stmt in body]
        return "".join(stmt_types)

    def _normalize_expr(self, node: ast.AST) -> str:
        """规范化表达式"""
        if isinstance(node, ast.Compare):
            return "Compare"
        elif isinstance(node, ast.Call):
            return "Call"
        elif isinstance(node, ast.Name):
            return "Name"
        elif isinstance(node, ast.Constant):
            return "Constant"
        else:
            return type(node).__name__

    def _get_function_signature(self, node: ast.FunctionDef, source_code: str) -> Optional[str]:
        """从源码中提取函数签名"""
        try:
            lines = source_code.split("\n")
            if node.lineno <= len(lines):
                # 提取函数定义行
                def_line = lines[node.lineno - 1]
                # 如果签名跨多行，需要合并
                if ":" not in def_line and node.lineno < len(lines):
                    # 尝试合并下一行
                    next_line = lines[node.lineno]
                    def_line = def_line + next_line
                return def_line.strip()
        except Exception:
            pass
        return None

    def _is_method(self, node: ast.FunctionDef) -> bool:
        """判断是否为方法（类内函数）"""
        # 通过遍历AST树来判断，如果函数的父节点是ClassDef，则为方法
        # 注意：标准ast模块不提供parent属性，需要在调用时传入上下文
        # 这里简化处理，通过文件名和名称模式判断
        return False  # 简化实现，实际使用中可以通过AST遍历确定

    def _build_stable_location(self, file_path: str, start_line: int, end_line: int) -> str:
        """构建稳定位置标识"""
        return f"{file_path}:{start_line}-{end_line}"

    def _get_relative_path(self, file_path: Path) -> str:
        """获取相对于repo_root的路径"""
        if self.repo_root:
            try:
                return str(file_path.relative_to(self.repo_root))
            except ValueError:
                pass
        return str(file_path)

    def analyze_repository(self, repo_root: Path) -> Tuple[List[CodeNode], List[CodeBlockInfo]]:
        """
        分析整个代码库，提取所有代码节点和代码块
        
        Returns:
            (nodes, blocks): 所有代码节点和代码块
        """
        all_nodes: List[CodeNode] = []
        all_blocks: List[CodeBlockInfo] = []

        # 重置计数器
        self._node_counter = 0
        self._block_counter = 0

        for py_file in repo_root.rglob("*.py"):
            # 跳过常见的排除目录
            if any(part in py_file.parts for part in ("__pycache__", ".git", "venv", "env")):
                continue

            nodes, blocks = self.analyze_file(py_file)
            all_nodes.extend(nodes)
            all_blocks.extend(blocks)

        logger.info("分析完成：提取了 %d 个代码节点，%d 个代码块", len(all_nodes), len(all_blocks))
        return all_nodes, all_blocks

