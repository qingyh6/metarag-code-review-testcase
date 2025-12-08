"""
AST提取器 - 从代码中提取类、函数、属性等结构信息
支持递归提取嵌套结构
"""

import ast
import os
from typing import List, Dict, Any, Optional, Tuple
from pathlib import Path


class ASTExtractor:
    """AST代码结构提取器"""
    
    def __init__(self):
        self.supported_extensions = {'.py', '.js', '.ts', '.jsx', '.tsx', '.cpp', '.c', '.h', '.hpp', '.cc', '.cxx'}
    
    def extract_file_structure(self, file_path: str, code: str) -> Dict[str, Any]:
        """
        提取文件的代码结构
        
        Args:
            file_path: 文件路径
            code: 文件内容
            
        Returns:
            包含文件结构的字典
        """
        file_ext = Path(file_path).suffix
        
        if file_ext == '.py':
            return self._extract_python_structure(file_path, code)
        elif file_ext in {'.js', '.ts', '.jsx', '.tsx'}:
            # 可以扩展支持JavaScript/TypeScript
            return self._extract_javascript_structure(file_path, code)
        elif file_ext in {'.cpp', '.c', '.h', '.hpp', '.cc', '.cxx'}:
            # C++文件：使用简化模式，提取基本函数/类信息
            return self._extract_cpp_structure(file_path, code)
        else:
            return {
                'file_path': file_path,
                'file_name': os.path.basename(file_path),
                'classes': [],
                'functions': [],
                'main_code': code
            }
    
    def _extract_python_structure(self, file_path: str, code: str) -> Dict[str, Any]:
        """提取Python文件结构"""
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            # 如果解析失败，返回基本结构
            return {
                'file_path': file_path,
                'file_name': os.path.basename(file_path),
                'classes': [],
                'functions': [],
                'main_code': code,
                'error': str(e)
            }
        
        extractor = PythonASTExtractor()
        return extractor.extract(tree, file_path, code)
    
    def _extract_javascript_structure(self, file_path: str, code: str) -> Dict[str, Any]:
        """提取JavaScript/TypeScript文件结构（占位符，可扩展）"""
        # TODO: 使用tree-sitter或其他工具解析JS/TS
        return {
            'file_path': file_path,
            'file_name': os.path.basename(file_path),
            'classes': [],
            'functions': [],
            'main_code': code
        }
    
    def _extract_cpp_structure(self, file_path: str, code: str) -> Dict[str, Any]:
        """提取C++文件结构（简化模式：使用正则表达式提取函数和类）"""
        import re
        
        functions = []
        classes = []
        lines = code.splitlines()
        
        # 提取函数（简化：匹配常见的函数定义模式）
        # 匹配: 返回类型 函数名(参数) { 或 返回类型 类名::函数名(参数) {
        func_pattern = r'^\s*(?:(\w+(?:\s*::\s*\w+)*)\s+)?(\w+)\s*\([^)]*\)\s*(?:const)?\s*\{'
        for i, line in enumerate(lines, 1):
            match = re.match(func_pattern, line)
            if match:
                return_type = match.group(1) or 'void'
                func_name = match.group(2)
                # 跳过明显的变量声明（简单启发式）
                if func_name not in ['if', 'for', 'while', 'switch', 'catch']:
                    functions.append({
                        'name': func_name,
                        'signature': line.strip(),
                        'line_start': i,
                        'line_end': i,  # 简化：只记录起始行
                        'code': line,
                        'nested_functions': [],
                        'nested_classes': [],
                        'indent_level': 0
                    })
        
        # 提取类（简化：匹配 class 类名 {）
        class_pattern = r'^\s*class\s+(\w+)\s*(?::\s*.*?)?\s*\{'
        for i, line in enumerate(lines, 1):
            match = re.match(class_pattern, line)
            if match:
                class_name = match.group(1)
                classes.append({
                    'name': class_name,
                    'attributes': [],
                    'bases': [],
                    'line_start': i,
                    'line_end': i,
                    'code': line,
                    'methods': [],
                    'nested_classes': [],
                    'indent_level': 0
                })
        
        # 按行号排序
        all_items = sorted(
            [('class', c) for c in classes] + [('function', f) for f in functions],
            key=lambda x: x[1]['line_start']
        )
        
        return {
            'file_path': file_path,
            'file_name': os.path.basename(file_path),
            'classes': classes,
            'functions': functions,
            'items': all_items,
            'main_code': code  # C++文件保留全部代码作为main_code
        }


class PythonASTExtractor:
    """Python AST提取器"""
    
    def extract(self, tree: ast.AST, file_path: str, code: str) -> Dict[str, Any]:
        """提取AST结构"""
        classes = []
        functions = []
        main_code_lines = set(range(1, len(code.splitlines()) + 1))
        
        # 提取顶层类和函数
        for node in ast.walk(tree):
            if isinstance(node, ast.Module):
                for item in node.body:
                    if isinstance(item, ast.ClassDef):
                        class_info = self._extract_class(item, code, 0)
                        classes.append(class_info)
                        # 移除类所在行
                        main_code_lines -= set(range(item.lineno, item.end_lineno + 1))
                    elif isinstance(item, ast.FunctionDef):
                        func_info = self._extract_function(item, code, 0)
                        functions.append(func_info)
                        # 移除函数所在行
                        main_code_lines -= set(range(item.lineno, item.end_lineno + 1))
        
        # 提取main代码（非类/函数的代码）
        main_code = self._extract_main_code(code, sorted(main_code_lines))
        
        # 按行号排序
        all_items = sorted(
            [('class', c) for c in classes] + [('function', f) for f in functions],
            key=lambda x: x[1]['line_start']
        )
        
        return {
            'file_path': file_path,
            'file_name': os.path.basename(file_path),
            'classes': classes,
            'functions': functions,
            'items': all_items,  # 按顺序的类和函数
            'main_code': main_code
        }
    
    def _extract_class(self, node: ast.ClassDef, code: str, indent_level: int) -> Dict[str, Any]:
        """提取类信息（递归处理嵌套类和方法）"""
        # 提取类属性
        attributes = []
        for item in node.body:
            if isinstance(item, ast.Assign):
                for target in item.targets:
                    if isinstance(target, ast.Name):
                        attributes.append(target.id)
            elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                attributes.append(item.target.id)
        
        # 提取方法
        methods = []
        nested_classes = []
        
        for item in node.body:
            if isinstance(item, ast.FunctionDef):
                method_info = self._extract_function(item, code, indent_level + 1)
                methods.append(method_info)
            elif isinstance(item, ast.ClassDef):
                nested_class_info = self._extract_class(item, code, indent_level + 1)
                nested_classes.append(nested_class_info)
        
        # 获取类签名（基类）
        bases = [ast.unparse(base) if hasattr(ast, 'unparse') else self._node_to_string(base) 
                 for base in node.bases]
        
        return {
            'name': node.name,
            'attributes': attributes,
            'bases': bases,
            'line_start': node.lineno,
            'line_end': node.end_lineno,
            'code': ast.get_source_segment(code, node) or '',
            'methods': methods,
            'nested_classes': nested_classes,
            'indent_level': indent_level
        }
    
    def _extract_function(self, node: ast.FunctionDef, code: str, indent_level: int) -> Dict[str, Any]:
        """提取函数信息（递归处理嵌套函数）"""
        # 提取函数签名
        args = []
        for arg in node.args.args:
            arg_str = arg.arg
            if arg.annotation:
                annotation = ast.unparse(arg.annotation) if hasattr(ast, 'unparse') else self._node_to_string(arg.annotation)
                arg_str += f": {annotation}"
            args.append(arg_str)
        
        signature = f"({', '.join(args)})"
        if node.returns:
            return_annotation = ast.unparse(node.returns) if hasattr(ast, 'unparse') else self._node_to_string(node.returns)
            signature += f" -> {return_annotation}"
        
        # 提取嵌套函数
        nested_functions = []
        nested_classes = []
        
        for item in node.body:
            if isinstance(item, ast.FunctionDef):
                nested_func_info = self._extract_function(item, code, indent_level + 1)
                nested_functions.append(nested_func_info)
            elif isinstance(item, ast.ClassDef):
                nested_class_info = self._extract_class(item, code, indent_level + 1)
                nested_classes.append(nested_class_info)
        
        return {
            'name': node.name,
            'signature': signature,
            'line_start': node.lineno,
            'line_end': node.end_lineno,
            'code': ast.get_source_segment(code, node) or '',
            'nested_functions': nested_functions,
            'nested_classes': nested_classes,
            'indent_level': indent_level
        }
    
    def _extract_main_code(self, code: str, main_lines: List[int]) -> Optional[str]:
        """提取非类/函数的代码（__MAIN__）"""
        if not main_lines:
            return None
        
        lines = code.splitlines()
        main_code_lines = []
        
        # 过滤掉import语句
        for line_num in main_lines:
            if line_num <= len(lines):
                line = lines[line_num - 1].strip()
                # 跳过import语句和空行
                if line and not (line.startswith('import ') or line.startswith('from ')):
                    main_code_lines.append(lines[line_num - 1])
        
        return '\n'.join(main_code_lines) if main_code_lines else None
    
    def _node_to_string(self, node: ast.AST) -> str:
        """将AST节点转换为字符串（兼容旧版本Python）"""
        try:
            return ast.unparse(node)
        except AttributeError:
            # Python < 3.9 没有unparse，使用简单转换
            if isinstance(node, ast.Name):
                return node.id
            elif isinstance(node, ast.Constant):
                return repr(node.value)
            else:
                return str(node)


