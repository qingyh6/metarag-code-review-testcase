"""
PR变更分析器 - 分析PR的代码变更并生成三个列表
"""

from __future__ import annotations

import ast
import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from git import Repo
from git.exc import GitCommandError

from .call_tracer import CallChainTracer

logger = logging.getLogger(__name__)


class PRChangeAnalyzer:
    """
    分析PR的代码变更，生成三个列表：
    - read_list: 本次代码没有直接修改但是有影响的（如上层调用）
    - write_list: 直接修改的代码
    - new_list: 新增的代码，与当前仓库没有依赖
    """

    def __init__(
        self,
        repo_path: Path,
        exclude_dirs: Optional[List[str]] = None,
        exclude_files: Optional[List[str]] = None,
    ):
        """
        初始化PR分析器

        Args:
            repo_path: 仓库根路径
            exclude_dirs: 排除的目录列表
            exclude_files: 排除的文件列表
        """
        self.repo_path = Path(repo_path).resolve()
        self.repo = Repo(str(self.repo_path))
        self.exclude_dirs = exclude_dirs or [".git", "__pycache__", "node_modules", ".venv", "venv"]
        self.exclude_files = exclude_files or []

        # 调用图：file_path -> {function_name -> [called_functions]}
        self.call_graph: Dict[str, Dict[str, List[str]]] = {}
        # 反向调用图：file_path -> {function_name -> [callers]}
        self.reverse_call_graph: Dict[str, Dict[str, List[str]]] = {}
        
        # 调用链追踪器
        self.call_tracer = CallChainTracer(self.repo_path)

    def analyze_pr_from_url(self, pr_url: str, output_dir: Optional[Path] = None) -> Dict[str, List[str]]:
        """
        从PR URL分析变更并生成三个列表文件

        Args:
            pr_url: PR链接，例如 https://github.com/owner/repo/pull/123
            output_dir: 输出目录，默认为当前目录

        Returns:
            包含read_list、write_list、new_list的字典
        """
        # 解析PR URL
        owner, repo_name, pr_number = self._parse_pr_url(pr_url)
        logger.info("分析PR: %s/%s#%s", owner, repo_name, pr_number)

        # 获取PR的变更文件
        changed_files = self._get_pr_changed_files(owner, repo_name, pr_number)
        logger.info("发现 %d 个变更文件", len(changed_files))

        # 分析变更
        result = self.analyze_changes(changed_files, output_dir)

        return result

    def analyze_pr_from_branch(self, base_branch: str, feature_branch: str, output_dir: Optional[Path] = None) -> Dict[str, List[str]]:
        """
        从分支对比分析变更并生成三个列表文件

        Args:
            base_branch: 基础分支（通常是main或master）
            feature_branch: 功能分支
            output_dir: 输出目录，默认为当前目录

        Returns:
            包含read_list、write_list、new_list的字典
        """
        # 获取两个分支之间的差异
        changed_files = self._get_branch_diff_files(base_branch, feature_branch)
        logger.info("发现 %d 个变更文件", len(changed_files))

        # 分析变更
        result = self.analyze_changes(changed_files, output_dir)

        return result

    def analyze_changes(self, changed_files: List[Dict], output_dir: Optional[Path] = None) -> Dict[str, Any]:
        """
        分析变更文件并生成三个列表（包含函数调用链，支持跨文件/跨模块调用）

        Args:
            changed_files: 变更文件列表，每个元素包含 {'path': str, 'status': str}
                           status可以是 'added', 'modified', 'removed', 'renamed'
            output_dir: 输出目录

        Returns:
            包含read_list、write_list、new_list和调用链信息的字典
        """
        if output_dir is None:
            output_dir = Path.cwd()
        else:
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)

        # 分类文件并提取被修改的函数
        write_list: List[str] = []
        new_list: List[str] = []
        modified_files: Set[str] = set()
        modified_functions: Set[str] = set()  # 格式: "file_path:function_name"

        for file_info in changed_files:
            file_path = file_info.get("path", "")
            status = file_info.get("status", "modified")

            if not file_path or not self._is_code_file(file_path):
                continue

            full_path = self.repo_path / file_path
            if not full_path.exists():
                # 文件被删除，跳过
                continue

            if status == "added":
                # 检查是否是新增且无依赖的文件
                if self._is_new_file_without_dependencies(file_path):
                    new_list.append(file_path)
                else:
                    # 新增但有依赖的文件，也加入write_list
                    write_list.append(file_path)
                    modified_files.add(file_path)
                    # 提取新增文件中的函数
                    funcs = self._extract_functions_from_file(file_path)
                    modified_functions.update(funcs)
            elif status in ("modified", "renamed"):
                write_list.append(file_path)
                modified_files.add(file_path)
                # 提取修改文件中的函数
                funcs = self._extract_functions_from_file(file_path)
                modified_functions.update(funcs)

        # 使用调用链追踪器分析调用链
        logger.info("分析函数调用链...")
        call_chain_info = self.call_tracer.get_function_call_chains(modified_functions, modified_files)

        # 生成read_list：找到调用被修改函数的文件和调用链
        read_list_data = self._generate_read_list_with_chains(modified_files, modified_functions, call_chain_info)

        # 生成write_list的调用链信息
        write_list_data = self._generate_write_list_with_chains(write_list, modified_functions, call_chain_info)

        # 去重和排序（保持向后兼容）
        read_list_files = sorted(set([item["file"] for item in read_list_data]))
        write_list_files = sorted(set(write_list))
        new_list_files = sorted(set(new_list))

        # 保存到文件
        self._save_lists_with_chains(output_dir, read_list_data, write_list_data, new_list_files)

        logger.info("分析完成:")
        logger.info("  read_list: %d 个文件, %d 个函数调用链", len(read_list_files), len(read_list_data))
        logger.info("  write_list: %d 个文件, %d 个函数", len(write_list_files), len(write_list_data))
        logger.info("  new_list: %d 个文件", len(new_list_files))

        return {
            "read_list": read_list_files,  # 向后兼容
            "write_list": write_list_files,  # 向后兼容
            "new_list": new_list_files,
            "read_list_with_chains": read_list_data,
            "write_list_with_chains": write_list_data,
        }

    def _parse_pr_url(self, pr_url: str) -> Tuple[str, str, str]:
        """
        解析PR URL，提取owner、repo和PR编号

        Args:
            pr_url: PR链接

        Returns:
            (owner, repo, pr_number)
        """
        return self._parse_pr_url_static(pr_url)

    @staticmethod
    def _parse_pr_url_static(pr_url: str) -> Tuple[str, str, str]:
        """
        静态方法：解析PR URL，提取owner、repo和PR编号

        Args:
            pr_url: PR链接

        Returns:
            (owner, repo, pr_number)
        """
        # 支持多种格式：
        # https://github.com/owner/repo/pull/123
        # https://github.com/owner/repo/pull/123/
        # github.com/owner/repo/pull/123
        patterns = [
            r"https?://github\.com/([^/]+)/([^/]+)/pull/(\d+)",
            r"github\.com/([^/]+)/([^/]+)/pull/(\d+)",
        ]

        for pattern in patterns:
            match = re.search(pattern, pr_url)
            if match:
                owner, repo, pr_number = match.groups()
                # 移除可能的.git后缀
                if repo.endswith(".git"):
                    repo = repo[:-4]
                return (owner, repo, pr_number)

        raise ValueError(f"无法解析PR URL: {pr_url}")

    def _get_pr_changed_files(self, owner: str, repo_name: str, pr_number: str) -> List[Dict]:
        """
        获取PR的变更文件列表

        Args:
            owner: 仓库所有者
            repo_name: 仓库名称
            pr_number: PR编号

        Returns:
            变更文件列表
        """
        # 优先使用GitHub API（如果可用）
        try:
            import requests
            
            api_url = f"https://api.github.com/repos/{owner}/{repo_name}/pulls/{pr_number}/files"
            
            # 检查是否有GitHub token（可选，但可以提高API限制）
            github_token = None
            try:
                import os
                github_token = os.environ.get("GITHUB_TOKEN")
            except Exception:
                pass
            
            headers = {}
            if github_token:
                headers["Authorization"] = f"token {github_token}"
            
            response = requests.get(api_url, headers=headers, timeout=10)
            if response.status_code == 200:
                files = response.json()
                logger.info("成功从GitHub API获取PR变更文件")
                return [
                    {
                        "path": f["filename"],
                        "status": f["status"],
                        "additions": f.get("additions", 0),
                        "deletions": f.get("deletions", 0),
                    }
                    for f in files
                ]
            elif response.status_code == 404:
                raise ValueError(f"PR #{pr_number} 不存在或无法访问")
            else:
                logger.warning("GitHub API返回状态码 %d，将尝试使用git命令", response.status_code)
        except ImportError:
            logger.warning("requests库未安装，无法使用GitHub API，将尝试使用git命令")
        except Exception as e:
            logger.warning("使用GitHub API失败: %s，将尝试使用git命令", e)

        # 回退方案：使用git命令
        # 这需要PR分支已经在本地或可以fetch
        logger.info("尝试使用git命令获取PR变更...")
        return self._get_changed_files_from_git(owner, repo_name, pr_number)

    def _get_changed_files_from_git(self, owner: str, repo_name: str, pr_number: str) -> List[Dict]:
        """
        使用git命令获取变更文件（需要PR分支在本地）

        Args:
            owner: 仓库所有者
            repo_name: 仓库名称
            pr_number: PR编号

        Returns:
            变更文件列表
        """
        try:
            # 尝试fetch PR的ref
            # GitHub PR的ref格式为: refs/pull/{pr_number}/head
            pr_ref = f"refs/pull/{pr_number}/head"
            
            try:
                # 尝试fetch PR
                self.repo.git.fetch("origin", f"{pr_ref}:pr-{pr_number}")
                pr_branch = f"pr-{pr_number}"
            except GitCommandError:
                # 如果fetch失败，尝试查找已有的PR分支
                try:
                    # 获取所有远程分支
                    result = subprocess.run(
                        ["git", "branch", "-r"],
                        cwd=str(self.repo_path),
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    
                    branches = result.stdout.split("\n")
                    pr_branch = None
                    for branch in branches:
                        branch = branch.strip()
                        if f"pull/{pr_number}" in branch or f"pr/{pr_number}" in branch:
                            pr_branch = branch.replace("origin/", "").strip()
                            break
                    
                    if not pr_branch:
                        raise ValueError(f"无法找到PR #{pr_number}的分支。请手动fetch: git fetch origin pull/{pr_number}/head:pr-{pr_number}")
                except Exception as e:
                    raise ValueError(f"无法获取PR #{pr_number}的分支: {e}")

            # 获取基础分支（通常是main或master）
            base_branch = None
            for branch_name in ["main", "master", "develop"]:
                try:
                    self.repo.git.show_ref(f"refs/remotes/origin/{branch_name}")
                    base_branch = f"origin/{branch_name}"
                    break
                except GitCommandError:
                    continue
            
            if not base_branch:
                # 使用当前分支作为基础
                base_branch = self.repo.active_branch.name
                logger.warning("无法确定基础分支，使用当前分支: %s", base_branch)

            # 获取差异文件
            try:
                diff = self.repo.git.diff("--name-status", base_branch, pr_branch)
            except GitCommandError as e:
                raise ValueError(f"无法比较分支差异: {e}")

            files = []
            for line in diff.strip().split("\n"):
                if not line:
                    continue
                parts = line.split("\t", 1)
                if len(parts) == 2:
                    status_char, file_path = parts
                    status_map = {
                        "A": "added",
                        "M": "modified",
                        "D": "removed",
                        "R": "renamed",
                    }
                    files.append(
                        {
                            "path": file_path,
                            "status": status_map.get(status_char, "modified"),
                        }
                    )

            return files

        except Exception as e:
            logger.error("使用git命令获取变更失败: %s", e)
            raise ValueError(
                f"无法获取PR #{pr_number}的变更文件。\n"
                f"建议:\n"
                f"1. 设置GITHUB_TOKEN环境变量以使用GitHub API\n"
                f"2. 或手动fetch PR分支: git fetch origin pull/{pr_number}/head:pr-{pr_number}"
            )

    def _get_branch_diff_files(self, base_branch: str, feature_branch: str) -> List[Dict]:
        """
        获取两个分支之间的差异文件

        Args:
            base_branch: 基础分支
            feature_branch: 功能分支

        Returns:
            变更文件列表
        """
        try:
            # 确保分支存在
            try:
                self.repo.git.fetch("origin", base_branch, feature_branch)
            except Exception:
                pass

            # 获取差异
            diff = self.repo.git.diff("--name-status", f"origin/{base_branch}", f"origin/{feature_branch}")

            files = []
            for line in diff.strip().split("\n"):
                if not line:
                    continue
                parts = line.split("\t", 1)
                if len(parts) == 2:
                    status_char, file_path = parts
                    status_map = {
                        "A": "added",
                        "M": "modified",
                        "D": "removed",
                        "R": "renamed",
                    }
                    files.append(
                        {
                            "path": file_path,
                            "status": status_map.get(status_char, "modified"),
                        }
                    )

            return files

        except Exception as e:
            logger.error("获取分支差异失败: %s", e)
            raise

    def _build_call_graph(self):
        """构建调用图"""
        logger.info("构建调用图...")
        self.call_graph = {}
        self.reverse_call_graph = {}

        for py_file in self.repo_path.rglob("*.py"):
            if self._is_excluded_path(py_file):
                continue

            try:
                code = py_file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue

            try:
                tree = ast.parse(code)
            except SyntaxError:
                continue

            rel_path = str(py_file.relative_to(self.repo_path))
            self.call_graph[rel_path] = {}
            self.reverse_call_graph[rel_path] = {}

            # 提取函数定义和调用
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    func_name = node.name
                    called_funcs = []

                    # 查找函数调用
                    for child in ast.walk(node):
                        if isinstance(child, ast.Call):
                            if isinstance(child.func, ast.Name):
                                called_funcs.append(child.func.id)
                            elif isinstance(child.func, ast.Attribute):
                                # 处理 method() 调用
                                if isinstance(child.func.value, ast.Name):
                                    called_funcs.append(f"{child.func.value.id}.{child.func.attr}")

                    if func_name not in self.call_graph[rel_path]:
                        self.call_graph[rel_path][func_name] = []
                    self.call_graph[rel_path][func_name].extend(called_funcs)

                    # 构建反向调用图
                    for called_func in called_funcs:
                        if called_func not in self.reverse_call_graph[rel_path]:
                            self.reverse_call_graph[rel_path][called_func] = []
                        self.reverse_call_graph[rel_path][called_func].append(func_name)

        logger.info("调用图构建完成，包含 %d 个文件", len(self.call_graph))

    def _generate_read_list(self, modified_files: Set[str]) -> List[str]:
        """
        生成read_list：找到调用被修改函数的文件

        Args:
            modified_files: 被修改的文件集合

        Returns:
            read_list文件列表
        """
        read_list: Set[str] = set()

        # 收集所有被修改文件中定义的函数和类
        modified_functions: Dict[str, Set[str]] = {}  # file_path -> {function_names}
        modified_classes: Dict[str, Set[str]] = {}  # file_path -> {class_names}

        for modified_file in modified_files:
            if not modified_file.endswith(".py"):
                continue

            full_path = self.repo_path / modified_file
            if not full_path.exists():
                continue

            try:
                code = full_path.read_text(encoding="utf-8")
                tree = ast.parse(code)

                functions = set()
                classes = set()

                for node in ast.walk(tree):
                    if isinstance(node, ast.FunctionDef):
                        functions.add(node.name)
                    elif isinstance(node, ast.ClassDef):
                        classes.add(node.name)

                if functions:
                    modified_functions[modified_file] = functions
                if classes:
                    modified_classes[modified_file] = classes

            except Exception:
                continue

        # 在所有文件中查找调用被修改函数/类的文件
        for file_path, functions in self.call_graph.items():
            if file_path in modified_files:
                # 跳过已修改的文件
                continue

            if not file_path.endswith(".py"):
                continue

            # 检查是否调用了被修改文件中的函数
            for func_name, called_funcs in functions.items():
                for called_func in called_funcs:
                    # 检查每个被修改的文件
                    for mod_file, mod_funcs in modified_functions.items():
                        if called_func in mod_funcs:
                            read_list.add(file_path)
                            break

                    # 检查类方法调用（简化处理）
                    if "." in called_func:
                        class_name = called_func.split(".")[0]
                        for mod_file, mod_classes in modified_classes.items():
                            if class_name in mod_classes:
                                read_list.add(file_path)
                                break

        # 也检查import关系
        for file_path in self.call_graph.keys():
            if file_path in modified_files or file_path in read_list:
                continue

            if not file_path.endswith(".py"):
                continue

            full_path = self.repo_path / file_path
            if not full_path.exists():
                continue

            try:
                code = full_path.read_text(encoding="utf-8")
                tree = ast.parse(code)

                # 检查是否import了被修改的文件
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        # 检查相对导入
                        if node.module:
                            # 简化处理：检查模块名是否匹配被修改的文件
                            for mod_file in modified_files:
                                mod_name = mod_file.replace("/", ".").replace(".py", "")
                                if mod_name in (node.module or ""):
                                    read_list.add(file_path)
                                    break
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            for mod_file in modified_files:
                                mod_name = mod_file.replace("/", ".").replace(".py", "")
                                if mod_name in alias.name:
                                    read_list.add(file_path)
                                    break

            except Exception:
                continue

        return list(read_list)

    def _is_new_file_without_dependencies(self, file_path: str) -> bool:
        """
        判断新增文件是否与当前仓库没有依赖

        Args:
            file_path: 文件路径

        Returns:
            如果文件没有依赖则返回True
        """
        full_path = self.repo_path / file_path
        if not full_path.exists():
            return False

        if not file_path.endswith(".py"):
            # 非Python文件，假设无依赖
            return True

        try:
            code = full_path.read_text(encoding="utf-8")
            tree = ast.parse(code)

            # 检查是否有import其他模块
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    # 检查是否是导入当前仓库的模块
                    if isinstance(node, ast.ImportFrom):
                        module = node.module
                        if module and not module.startswith(".") and not self._is_standard_library(module):
                            # 可能是导入当前仓库的模块
                            return False
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            if not self._is_standard_library(alias.name):
                                # 可能是导入当前仓库的模块
                                return False

            # 如果没有import当前仓库的模块，认为是新文件
            return True

        except Exception:
            return False

    def _is_standard_library(self, module_name: str) -> bool:
        """判断是否是标准库模块"""
        import sys

        # 获取标准库模块列表
        stdlib_modules = {
            "os",
            "sys",
            "json",
            "re",
            "pathlib",
            "datetime",
            "typing",
            "collections",
            "itertools",
            "functools",
            "logging",
            "subprocess",
            "tempfile",
            "shutil",
            "hashlib",
            "base64",
            "urllib",
            "http",
            "socket",
            "threading",
            "multiprocessing",
            "asyncio",
            "concurrent",
            "queue",
            "sqlite3",
            "csv",
            "xml",
            "html",
            "email",
            "uuid",
            "random",
            "math",
            "statistics",
            "decimal",
            "fractions",
            "cmath",
            "array",
            "struct",
            "codecs",
            "unicodedata",
            "stringprep",
            "readline",
            "rlcompleter",
        }

        # 检查模块名或其前缀
        parts = module_name.split(".")
        if parts[0] in stdlib_modules:
            return True

        # 尝试导入检查
        try:
            __import__(parts[0])
            # 如果能导入且不在当前仓库，可能是标准库或第三方库
            # 这里简化处理，假设能导入的就是标准库或第三方库
            return True
        except ImportError:
            # 无法导入，可能是当前仓库的模块
            return False

    def _is_code_file(self, file_path: str) -> bool:
        """判断是否是代码文件"""
        code_extensions = {".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".go", ".rs", ".cpp", ".c", ".h"}
        return any(file_path.endswith(ext) for ext in code_extensions)

    def _is_excluded_path(self, path: Path) -> bool:
        """判断路径是否应被排除"""
        try:
            rel = path.relative_to(self.repo_path)
        except ValueError:
            return False

        parts = set(rel.parts)
        if any(excluded in parts for excluded in self.exclude_dirs):
            return True
        if path.name in self.exclude_files:
            return True
        return False

    def _save_lists(self, output_dir: Path, read_list: List[str], write_list: List[str], new_list: List[str]):
        """
        保存三个列表到文件（向后兼容的简单格式）

        Args:
            output_dir: 输出目录
            read_list: read_list
            write_list: write_list
            new_list: new_list
        """
        # 保存为JSON文件
        output = {
            "read_list": read_list,
            "write_list": write_list,
            "new_list": new_list,
        }

        json_path = output_dir / "pr_change_lists.json"
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(output, f, ensure_ascii=False, indent=2)

        # 保存为单独的文本文件
        (output_dir / "read_list.txt").write_text("\n".join(read_list) + "\n", encoding="utf-8")
        (output_dir / "write_list.txt").write_text("\n".join(write_list) + "\n", encoding="utf-8")
        (output_dir / "new_list.txt").write_text("\n".join(new_list) + "\n", encoding="utf-8")

        logger.info("列表文件已保存到: %s", output_dir)

    def _save_lists_with_chains(
        self,
        output_dir: Path,
        read_list_data: List[Dict[str, Any]],
        write_list_data: List[Dict[str, Any]],
        new_list: List[str],
    ):
        """
        保存包含调用链信息的列表到文件

        Args:
            output_dir: 输出目录
            read_list_data: 包含调用链的read_list数据
            write_list_data: 包含调用链的write_list数据
            new_list: new_list
        """
        # 保存详细的JSON文件
        output = {
            "read_list": [item["file"] for item in read_list_data],
            "write_list": [item["file"] for item in write_list_data],
            "new_list": new_list,
            "read_list_with_chains": read_list_data,
            "write_list_with_chains": write_list_data,
        }

        json_path = output_dir / "pr_change_lists_with_chains.json"
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(output, f, ensure_ascii=False, indent=2)

        # 保存为可读的文本格式
        self._save_read_list_text(output_dir, read_list_data)
        self._save_write_list_text(output_dir, write_list_data)
        (output_dir / "new_list.txt").write_text("\n".join(new_list) + "\n", encoding="utf-8")

        logger.info("调用链文件已保存到: %s", output_dir)

    def _save_read_list_text(self, output_dir: Path, read_list_data: List[Dict[str, Any]]):
        """保存read_list的文本格式（包含调用链）"""
        lines = []
        for item in read_list_data:
            lines.append(f"文件: {item['file']}")
            if item.get("affected_functions"):
                lines.append("  受影响的函数:")
                for func_info in item["affected_functions"]:
                    lines.append(f"    - {func_info['function']} (行 {func_info.get('line', '?')})")
                    if func_info.get("call_chains"):
                        lines.append("      调用链:")
                        for chain in func_info["call_chains"][:3]:  # 只显示前3条链
                            chain_str = " -> ".join([f"{f.split(':')[1]}" for f in chain])
                            lines.append(f"        {chain_str}")
            lines.append("")
        
        (output_dir / "read_list_with_chains.txt").write_text("\n".join(lines), encoding="utf-8")

    def _save_write_list_text(self, output_dir: Path, write_list_data: List[Dict[str, Any]]):
        """保存write_list的文本格式（包含调用链）"""
        lines = []
        for item in write_list_data:
            lines.append(f"文件: {item['file']}")
            if item.get("modified_functions"):
                lines.append("  修改的函数:")
                for func_info in item["modified_functions"]:
                    lines.append(f"    - {func_info['function']} (行 {func_info.get('line', '?')})")
                    if func_info.get("call_chains"):
                        lines.append("      被调用链:")
                        for chain in func_info["call_chains"][:3]:  # 只显示前3条链
                            chain_str = " -> ".join([f"{f.split(':')[1]}" for f in chain])
                            lines.append(f"        {chain_str}")
            lines.append("")
        
        (output_dir / "write_list_with_chains.txt").write_text("\n".join(lines), encoding="utf-8")

    def _extract_functions_from_file(self, file_path: str) -> Set[str]:
        """
        从文件中提取函数标识符

        Args:
            file_path: 文件路径

        Returns:
            函数标识符集合（格式: "file_path:function_name"）
        """
        functions = set()
        
        if not file_path.endswith(".py"):
            return functions

        full_path = self.repo_path / file_path
        if not full_path.exists():
            return functions

        try:
            code = full_path.read_text(encoding="utf-8")
            tree = ast.parse(code)

            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    func_id = f"{file_path}:{node.name}"
                    functions.add(func_id)

        except Exception as e:
            logger.debug("提取函数失败 %s: %s", file_path, e)

        return functions

    def _generate_read_list_with_chains(
        self,
        modified_files: Set[str],
        modified_functions: Set[str],
        call_chain_info: Dict[str, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        生成包含调用链的read_list

        Args:
            modified_files: 被修改的文件集合
            modified_functions: 被修改的函数集合
            call_chain_info: 调用链信息

        Returns:
            read_list数据（包含调用链）
        """
        read_list_data: Dict[str, Dict[str, Any]] = {}

        # 遍历所有调用链信息
        for func_id, func_info in call_chain_info.items():
            file_path = func_info["file"]
            func_name = func_info["function"]
            call_chains = func_info.get("call_chains", [])

            # 跳过已修改的文件
            if file_path in modified_files:
                continue

            # 初始化文件条目
            if file_path not in read_list_data:
                read_list_data[file_path] = {
                    "file": file_path,
                    "affected_functions": [],
                }

            # 添加受影响的函数信息
            affected_func = {
                "function": func_name,
                "function_id": func_id,
                "call_chains": call_chains,
                "direct_callers": func_info.get("direct_callers", []),
            }

            # 尝试获取函数行号
            full_path = self.repo_path / file_path
            if full_path.exists():
                try:
                    code = full_path.read_text(encoding="utf-8")
                    tree = ast.parse(code)
                    for node in ast.walk(tree):
                        if isinstance(node, ast.FunctionDef) and node.name == func_name:
                            affected_func["line"] = node.lineno
                            break
                except Exception:
                    pass

            read_list_data[file_path]["affected_functions"].append(affected_func)

        return list(read_list_data.values())

    def _generate_write_list_with_chains(
        self,
        write_list_files: List[str],
        modified_functions: Set[str],
        call_chain_info: Dict[str, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        生成包含调用链的write_list

        Args:
            write_list_files: write_list文件列表
            modified_functions: 被修改的函数集合
            call_chain_info: 调用链信息

        Returns:
            write_list数据（包含调用链）
        """
        write_list_data: Dict[str, Dict[str, Any]] = {}

        # 按文件分组
        for func_id in modified_functions:
            file_path, func_name = func_id.split(":", 1)
            
            if file_path not in write_list_files:
                continue

            if file_path not in write_list_data:
                write_list_data[file_path] = {
                    "file": file_path,
                    "modified_functions": [],
                }

            func_info = call_chain_info.get(func_id, {})
            modified_func = {
                "function": func_name,
                "function_id": func_id,
                "call_chains": func_info.get("call_chains", []),
                "direct_callers": func_info.get("direct_callers", []),
                "direct_callees": func_info.get("direct_callees", []),
            }

            # 尝试获取函数行号
            full_path = self.repo_path / file_path
            if full_path.exists():
                try:
                    code = full_path.read_text(encoding="utf-8")
                    tree = ast.parse(code)
                    for node in ast.walk(tree):
                        if isinstance(node, ast.FunctionDef) and node.name == func_name:
                            modified_func["line"] = node.lineno
                            break
                except Exception:
                    pass

            write_list_data[file_path]["modified_functions"].append(modified_func)

        return list(write_list_data.values())

