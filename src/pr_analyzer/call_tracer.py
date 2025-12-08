"""
函数调用链追踪器 - 使用动态追踪和字节码分析
"""

from __future__ import annotations

import ast
import dis
import inspect
import logging
import sys
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


class CallChainTracer:
    """
    使用动态追踪和字节码分析来追踪函数调用链
    """

    def __init__(self, repo_path: Path):
        """
        初始化调用链追踪器

        Args:
            repo_path: 仓库根路径
        """
        self.repo_path = Path(repo_path).resolve()
        self.call_chains: List[List[Tuple[str, str, int]]] = []  # 调用链列表
        self.function_calls: Dict[str, Set[str]] = defaultdict(set)  # function -> {called_functions}
        self.function_callers: Dict[str, Set[str]] = defaultdict(set)  # function -> {callers}
        self.current_chain: List[Tuple[str, str, int]] = []  # 当前调用链
        self.trace_active = False
        self._lock = threading.Lock()

    def trace_function_calls(self, entry_point: Callable, *args, **kwargs) -> Any:
        """
        追踪函数调用链

        Args:
            entry_point: 入口函数
            *args: 函数参数
            **kwargs: 函数关键字参数

        Returns:
            函数返回值
        """
        self.trace_active = True
        self.current_chain = []

        # 设置追踪
        old_trace = sys.gettrace()
        old_profile = sys.getprofile()

        try:
            sys.settrace(self._trace_calls)
            sys.setprofile(self._trace_calls)

            # 执行函数
            result = entry_point(*args, **kwargs)

            return result
        finally:
            sys.settrace(old_trace)
            sys.setprofile(old_profile)
            self.trace_active = False

            # 保存调用链
            if self.current_chain:
                with self._lock:
                    self.call_chains.append(self.current_chain.copy())

    def _trace_calls(self, frame, event, arg):
        """
        追踪函数调用事件

        Args:
            frame: 当前帧
            event: 事件类型 ('call', 'return', 'exception', 'c_call', 'c_return', 'c_exception')
            arg: 事件参数
        """
        if not self.trace_active:
            return None

        if event == "call":
            # 获取函数信息
            func_name = frame.f_code.co_name
            filename = frame.f_code.co_filename
            lineno = frame.f_lineno

            # 只追踪仓库内的文件
            try:
                rel_path = Path(filename).relative_to(self.repo_path)
                if str(rel_path).startswith(".."):
                    # 不在仓库内，跳过
                    return self._trace_calls
            except (ValueError, OSError):
                # 不在仓库内，跳过
                return self._trace_calls

            # 构建函数标识符
            func_id = f"{rel_path}:{func_name}"

            # 添加到调用链
            self.current_chain.append((str(rel_path), func_name, lineno))

            # 记录调用关系
            if len(self.current_chain) > 1:
                caller = self.current_chain[-2]
                caller_id = f"{caller[0]}:{caller[1]}"
                self.function_callers[func_id].add(caller_id)
                self.function_calls[caller_id].add(func_id)

        return self._trace_calls

    def analyze_bytecode(self, code_object: Any) -> List[str]:
        """
        分析字节码，提取函数调用

        Args:
            code_object: 代码对象（函数或模块）

        Returns:
            被调用的函数名列表
        """
        calls = []
        try:
            for instruction in dis.get_instructions(code_object):
                if instruction.opname == "CALL_FUNCTION" or instruction.opname.startswith("CALL_"):
                    # 尝试获取被调用的函数名
                    # 这需要分析字节码的上下文
                    pass
        except Exception as e:
            logger.debug("字节码分析失败: %s", e)

        return calls

    def build_call_chains_from_ast(self, modified_functions: Set[str]) -> Dict[str, List[List[str]]]:
        """
        从AST构建调用链（静态分析）

        Args:
            modified_functions: 被修改的函数集合（格式: "file_path:function_name"）

        Returns:
            每个被修改函数到调用者的调用链
        """
        call_chains: Dict[str, List[List[str]]] = defaultdict(list)

        # 首先构建文件到函数的映射和import关系
        file_to_functions: Dict[str, Set[str]] = defaultdict(set)  # file -> {function_names}
        module_to_file: Dict[str, str] = {}  # module_path -> file_path
        file_imports: Dict[str, Dict[str, str]] = defaultdict(dict)  # file -> {imported_name -> source_file}

        # 第一遍扫描：收集所有函数定义和import关系
        for py_file in self.repo_path.rglob("*.py"):
            try:
                rel_path = str(py_file.relative_to(self.repo_path))
                code = py_file.read_text(encoding="utf-8")
                tree = ast.parse(code)

                # 提取模块路径
                module_path = rel_path.replace("/", ".").replace(".py", "")
                module_to_file[module_path] = rel_path

                # 提取函数定义
                for node in ast.walk(tree):
                    if isinstance(node, ast.FunctionDef):
                        file_to_functions[rel_path].add(node.name)

                # 提取import关系
                imports = self._extract_imports(tree, rel_path, module_to_file)
                file_imports[rel_path].update(imports)

            except Exception as e:
                logger.debug("分析文件失败 %s: %s", py_file, e)

        # 构建完整的调用图（考虑跨文件调用）
        call_graph: Dict[str, Set[str]] = defaultdict(set)
        reverse_graph: Dict[str, Set[str]] = defaultdict(set)

        # 第二遍扫描：构建调用图
        for py_file in self.repo_path.rglob("*.py"):
            try:
                rel_path = str(py_file.relative_to(self.repo_path))
                code = py_file.read_text(encoding="utf-8")
                tree = ast.parse(code)

                # 提取函数定义和调用
                for node in ast.walk(tree):
                    if isinstance(node, ast.FunctionDef):
                        func_id = f"{rel_path}:{node.name}"
                        called_funcs = self._extract_calls_from_ast_with_imports(
                            node, rel_path, file_imports[rel_path], file_to_functions, module_to_file
                        )
                        call_graph[func_id] = called_funcs
                        for called in called_funcs:
                            reverse_graph[called].add(func_id)

            except Exception as e:
                logger.debug("分析文件失败 %s: %s", py_file, e)

        # 为每个被修改的函数找到调用链
        logger.info("构建调用图完成: %d 个函数节点", len(call_graph))
        logger.info("开始查找 %d 个被修改函数的调用链", len(modified_functions))
        
        for mod_func in modified_functions:
            chains = self._find_call_chains(mod_func, reverse_graph, call_graph, max_depth=10)
            call_chains[mod_func] = chains
            if chains:
                logger.debug("函数 %s 找到 %d 条调用链", mod_func, len(chains))
            else:
                logger.debug("函数 %s 未找到调用链（可能是入口函数或未被调用）", mod_func)

        return dict(call_chains)

    def _extract_imports(
        self, tree: ast.AST, file_path: str, module_to_file: Dict[str, str]
    ) -> Dict[str, str]:
        """
        提取文件的import关系

        Args:
            tree: AST树
            file_path: 文件路径
            module_to_file: 模块路径到文件路径的映射

        Returns:
            {imported_name -> source_file} 映射
        """
        imports = {}

        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                # from module import name
                if node.module:
                    module_path = node.module
                    # 尝试找到对应的文件
                    source_file = None
                    for mod_path, mod_file in module_to_file.items():
                        if module_path.startswith(mod_path) or mod_path.startswith(module_path):
                            source_file = mod_file
                            break

                    if source_file:
                        for alias in node.names:
                            imported_name = alias.asname if alias.asname else alias.name
                            imports[imported_name] = source_file

            elif isinstance(node, ast.Import):
                # import module
                for alias in node.names:
                    module_name = alias.asname if alias.asname else alias.name
                    # 尝试找到对应的文件
                    for mod_path, mod_file in module_to_file.items():
                        if mod_path.endswith(module_name) or module_name in mod_path:
                            imports[module_name] = mod_file
                            break

        return imports

    def _extract_calls_from_ast(
        self, func_node: ast.FunctionDef, file_path: str
    ) -> Set[str]:
        """
        从AST节点提取函数调用（旧版本，保持向后兼容）

        Args:
            func_node: 函数定义节点
            file_path: 文件路径

        Returns:
            被调用的函数标识符集合（格式: "file_path:function_name"）
        """
        calls = set()

        for node in ast.walk(func_node):
            if isinstance(node, ast.Call):
                # 处理直接函数调用
                if isinstance(node.func, ast.Name):
                    # 本地函数调用，假设在当前文件
                    calls.add(f"{file_path}:{node.func.id}")
                elif isinstance(node.func, ast.Attribute):
                    # 方法调用，如 obj.method()
                    if isinstance(node.func.value, ast.Name):
                        # 可能是类方法调用，简化处理
                        calls.add(f"{file_path}:{node.func.attr}")
                    elif isinstance(node.func.value, ast.Attribute):
                        # 嵌套属性调用，如 module.Class.method()
                        calls.add(f"{file_path}:{node.func.attr}")

        return calls

    def _extract_calls_from_ast_with_imports(
        self,
        func_node: ast.FunctionDef,
        file_path: str,
        imports: Dict[str, str],
        file_to_functions: Dict[str, Set[str]],
        module_to_file: Dict[str, str],
    ) -> Set[str]:
        """
        从AST节点提取函数调用（考虑跨文件调用）

        Args:
            func_node: 函数定义节点
            file_path: 文件路径
            imports: 当前文件的import映射 {name -> source_file}
            file_to_functions: 文件到函数集合的映射
            module_to_file: 模块路径到文件路径的映射

        Returns:
            被调用的函数标识符集合（格式: "file_path:function_name"）
        """
        calls = set()

        for node in ast.walk(func_node):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    # 直接函数调用，如 func()
                    func_name = node.func.id
                    
                    # 首先检查是否是import的函数
                    if func_name in imports:
                        source_file = imports[func_name]
                        # 检查源文件中是否有这个函数
                        if func_name in file_to_functions.get(source_file, set()):
                            calls.add(f"{source_file}:{func_name}")
                        else:
                            # 可能是模块级别的调用，尝试添加
                            calls.add(f"{source_file}:{func_name}")
                    else:
                        # 本地函数调用
                        calls.add(f"{file_path}:{func_name}")

                elif isinstance(node.func, ast.Attribute):
                    # 属性调用，如 obj.method() 或 module.function()
                    if isinstance(node.func.value, ast.Name):
                        # obj.method() 或 module.function()
                        obj_name = node.func.value.id
                        method_name = node.func.attr

                        # 检查obj是否是import的模块
                        if obj_name in imports:
                            source_file = imports[obj_name]
                            # 检查源文件中是否有这个函数/方法
                            if method_name in file_to_functions.get(source_file, set()):
                                calls.add(f"{source_file}:{method_name}")
                            else:
                                # 尝试添加
                                calls.add(f"{source_file}:{method_name}")
                        else:
                            # 可能是本地对象的方法调用，但也要检查是否在其他文件中定义
                            # 在所有文件中搜索这个函数名（可能是跨文件调用）
                            for other_file, funcs in file_to_functions.items():
                                if method_name in funcs:
                                    calls.add(f"{other_file}:{method_name}")
                            # 也添加本地调用（可能是类方法）
                            calls.add(f"{file_path}:{method_name}")

                    elif isinstance(node.func.value, ast.Attribute):
                        # 嵌套属性调用，如 module.Class.method()
                        # 尝试解析模块路径
                        attr_chain = []
                        current = node.func.value
                        while isinstance(current, ast.Attribute):
                            attr_chain.insert(0, current.attr)
                            current = current.value
                        if isinstance(current, ast.Name):
                            module_name = current.id
                            method_name = node.func.attr
                            
                            # 检查模块是否被import
                            if module_name in imports:
                                source_file = imports[module_name]
                                if method_name in file_to_functions.get(source_file, set()):
                                    calls.add(f"{source_file}:{method_name}")
                            else:
                                # 在所有文件中搜索该函数名
                                for other_file, funcs in file_to_functions.items():
                                    if method_name in funcs:
                                        calls.add(f"{other_file}:{method_name}")
                        else:
                            # 简化处理：提取最后一个属性名，并在所有文件中搜索
                            method_name = node.func.attr
                            for other_file, funcs in file_to_functions.items():
                                if method_name in funcs:
                                    calls.add(f"{other_file}:{method_name}")
                            calls.add(f"{file_path}:{method_name}")

        return calls

    def _find_call_chains(
        self,
        target_func: str,
        reverse_graph: Dict[str, Set[str]],
        call_graph: Dict[str, Set[str]],
        max_depth: int = 10,
    ) -> List[List[str]]:
        """
        找到到达目标函数的所有调用链

        Args:
            target_func: 目标函数标识符
            reverse_graph: 反向调用图
            call_graph: 正向调用图
            max_depth: 最大深度

        Returns:
            调用链列表（从调用者到目标函数的路径）
        """
        chains = []
        visited = set()

        def dfs(current: str, path: List[str], depth: int):
            if depth > max_depth:
                return

            # 找到调用者
            callers = reverse_graph.get(current, set())
            if not callers:
                # 到达入口点，保存路径
                if len(path) > 1:  # 至少包含目标函数和一个调用者
                    # 反转路径，从调用者到目标
                    reversed_path = path[::-1]
                    path_key = "->".join(reversed_path)
                    if path_key not in visited:
                        visited.add(path_key)
                        chains.append(reversed_path)
                return

            for caller in callers:
                if caller in path:
                    # 检测到循环，跳过
                    continue
                dfs(caller, path + [caller], depth + 1)

        dfs(target_func, [target_func], 0)

        return chains

    def get_function_call_chains(
        self, modified_functions: Set[str], affected_files: Set[str]
    ) -> Dict[str, Dict[str, Any]]:
        """
        获取函数调用链信息

        Args:
            modified_functions: 被修改的函数集合
            affected_files: 受影响的文件集合

        Returns:
            调用链信息字典
        """
        # 从AST构建调用链
        call_chains = self.build_call_chains_from_ast(modified_functions)

        result = {}
        for func_id, chains in call_chains.items():
            file_path, func_name = func_id.split(":", 1)
            result[func_id] = {
                "file": file_path,
                "function": func_name,
                "call_chains": chains,
                "direct_callers": list(self.function_callers.get(func_id, set())),
                "direct_callees": list(self.function_calls.get(func_id, set())),
            }

        return result


class BytecodeInstrumenter:
    """
    字节码增强器 - 在函数调用处插入追踪代码
    """

    def __init__(self):
        self.instrumented_functions: Set[str] = set()

    def instrument_function(self, func: Callable) -> Callable:
        """
        增强函数，在调用处插入追踪代码

        Args:
            func: 要增强的函数

        Returns:
            增强后的函数
        """
        # 这里可以使用字节码操作库如 bytecode 或直接修改字节码
        # 简化实现：使用装饰器方式
        func_id = f"{func.__module__}:{func.__qualname__}"
        if func_id in self.instrumented_functions:
            return func

        self.instrumented_functions.add(func_id)

        def wrapper(*args, **kwargs):
            # 这里可以记录调用信息
            frame = inspect.currentframe()
            if frame and frame.f_back:
                caller_frame = frame.f_back
                caller_info = (
                    caller_frame.f_code.co_filename,
                    caller_frame.f_code.co_name,
                    caller_frame.f_lineno,
                )
                # 记录调用关系
                logger.debug("调用追踪: %s <- %s", func_id, caller_info)

            return func(*args, **kwargs)

        return wrapper

