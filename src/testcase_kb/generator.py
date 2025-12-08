"""
根据代码摘要生成测试用例知识库
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

from config.settings import settings
from models.schemas import CodeItemSummary, FileSummary
from src.preprocessor.batch_processor import BatchProcessor
from src.utils.github_repo import GitHubRepoHandler, resolve_repo_path
from src.llm import DoubaoLLM
from .ast_analyzer import ASTAnalyzer
from .models import (
    ScenarioCase,
    TestCaseEntry,
    TestCaseKnowledgeBase,
)


logger = logging.getLogger(__name__)


class TestCaseKnowledgeBaseGenerator:
    """
    根据代码摘要构建测试用例知识库。

    典型使用方式：

    ```python
    generator = TestCaseKnowledgeBaseGenerator()
    kb_path = generator.generate("https://github.com/owner/repo")
    ```
    """

    DEFAULT_KB_DIR = Path("./test_case_kb")
    DEFAULT_RULE_CONFIG = Path("config/testcase_rules.yaml")

    def __init__(
        self,
        summary_root: Optional[str] = None,
        kb_output_dir: Optional[str] = None,
        model_name: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        exclude_dirs: Optional[Sequence[str]] = None,
        exclude_files: Optional[Sequence[str]] = None,
        supported_extensions: Optional[Sequence[str]] = None,
        rule_config_path: Optional[str] = None,
    ):
        self.summary_root = Path(summary_root or settings.SUMMARY_OUTPUT_DIR).resolve()
        self.kb_output_dir = Path(kb_output_dir or self.DEFAULT_KB_DIR).resolve()
        self.kb_output_dir.mkdir(parents=True, exist_ok=True)

        self.model_name = model_name or settings.DEFAULT_MODEL
        self.base_url = base_url or settings.OPENAI_BASE_URL
        self.api_key = api_key or settings.OPENAI_API_KEY

        self.exclude_dirs = list(exclude_dirs) if exclude_dirs else list(settings.DEFAULT_EXCLUDE_DIRS)
        self.exclude_files = list(exclude_files) if exclude_files else list(settings.DEFAULT_EXCLUDE_FILES)
        self.supported_extensions = list(supported_extensions) if supported_extensions else list(settings.SUPPORTED_EXTENSIONS)

        self.call_graph: Dict[str, List[str]] = {}
        self.rule_config = self._load_rule_config(rule_config_path)
        self.domain_rules: List[Dict[str, Any]] = self.rule_config.get("domain_rules", [])
        self.exception_keywords: Dict[str, Tuple[str, ...]] = {
            key: tuple(value)
            for key, value in self.rule_config.get("exception_keywords", {}).items()
        }
        self.tag_rules: List[Dict[str, Any]] = self.rule_config.get("tag_rules", [])
        # AST分析器（用于生成AST指纹）
        self.ast_analyzer: Optional[ASTAnalyzer] = None
        # LLM（用于生成详细测试用例信息）
        try:
            self.llm = DoubaoLLM(
                model_name=self.model_name,
                base_url=self.base_url,
                api_key=self.api_key,
                temperature=0.3
            )
        except Exception as e:
            logger.warning("LLM初始化失败，将使用规则生成测试用例: %s", e)
            self.llm = None

    # ------------------------------------------------------------------ #
    # 公共接口
    # ------------------------------------------------------------------ #
    def generate(
        self,
        repo_source: str,
        *,
        branch: Optional[str] = None,
        keep_clone: bool = False,
        regenerate_summaries: bool = True,
        pr_analysis_dir: Optional[str] = None,
    ) -> Path:
        """
        生成指定仓库的测试用例知识库。

        Args:
            repo_source: 本地路径或GitHub链接
            branch: GitHub仓库分支
            keep_clone: 若为远程仓库，处理完成后是否保留克隆
            regenerate_summaries: 是否重新生成摘要（False表示复用已有摘要）

        Returns:
            知识库JSON文件的路径
        """
        repo_root, is_cloned = resolve_repo_path(repo_source, cleanup=keep_clone is False, branch=branch)
        repo_root = Path(repo_root).resolve()
        repo_identifier = self._build_repo_identifier(repo_source, repo_root)
        summary_bucket = (self.summary_root / repo_identifier).resolve()
        summary_bucket.mkdir(parents=True, exist_ok=True)

        logger.info("准备为仓库 %s 生成测试用例知识库", repo_identifier)

        try:
            # 1. 代码摘要：优先复用已有摘要，避免重复生成
            if regenerate_summaries:
                # 检查是否已有摘要文件
                existing_summaries = list(summary_bucket.rglob("*.summary.json"))
                if existing_summaries:
                    logger.info("✅ 发现已有摘要文件 %d 个，跳过重新生成。如需重新生成，请删除 %s 目录", 
                               len(existing_summaries), summary_bucket)
                else:
                    logger.info("⚠️  未找到已有摘要文件，开始生成代码摘要（这可能需要一些时间，需要调用LLM API）...")
                    logger.info("   摘要输出目录: %s", summary_bucket)
                    processor = BatchProcessor(
                        output_dir=str(summary_bucket),
                        model_name=self.model_name,
                        supported_extensions=self.supported_extensions,
                        base_url=self.base_url,
                        api_key=self.api_key,
                    )
                    failed = processor.process_repository(
                        repo_path=str(repo_root),
                        exclude_dirs=self.exclude_dirs,
                        exclude_files=self.exclude_files,
                    )
                    if failed:
                        logger.warning("有 %d 个文件摘要生成失败，详情: %s", len(failed), failed[:5])
                    else:
                        logger.info("✅ 代码摘要生成完成")
            else:
                if not any(summary_bucket.rglob("*.summary.json")):
                    raise FileNotFoundError(
                        f"摘要目录 {summary_bucket} 为空，无法复用。请设置 regenerate_summaries=True。"
                    )

            file_summaries = self._load_file_summaries(summary_bucket)
            if not file_summaries:
                raise RuntimeError(f"在 {summary_bucket} 未找到任何摘要文件")

            # 2. 调用链关系：优先从PR分析结果加载，避免重复分析
            pr_analysis_path = None
            if pr_analysis_dir:
                pr_analysis_path = Path(pr_analysis_dir)
            else:
                # 尝试从settings读取PR分析输出目录
                try:
                    from config.settings import settings as config_settings
                    if hasattr(config_settings, 'PR_ANALYSIS_OUTPUT_DIR'):
                        pr_analysis_path = Path(config_settings.PR_ANALYSIS_OUTPUT_DIR)
                except (ImportError, AttributeError):
                    logger.debug("无法从settings读取PR_ANALYSIS_OUTPUT_DIR，跳过PR分析结果复用")
                    pr_analysis_path = None
            
            if pr_analysis_path and pr_analysis_path.exists():
                call_chains_file = pr_analysis_path / "pr_change_lists_with_chains.json"
                if call_chains_file.exists():
                    try:
                        self.call_graph = self._load_call_graph_from_pr_analysis(call_chains_file)
                        logger.info("✅ 从PR分析结果加载调用链，节点数: %d", len(self.call_graph))
                    except Exception as exc:
                        logger.warning("从PR分析结果加载调用链失败，将重新分析: %s", exc)
                        self.call_graph = self._build_call_graph(repo_root)
                        logger.info("调用图已构建，节点数: %d", len(self.call_graph))
                else:
                    logger.info("PR分析结果中未找到调用链文件，重新构建调用图")
                    self.call_graph = self._build_call_graph(repo_root)
                    logger.info("调用图已构建，节点数: %d", len(self.call_graph))
            else:
                # 基于源码构建调用图，用于跨模块链路分析
                try:
                    logger.info("⚠️  未找到PR分析结果，开始基于源码构建调用图（这可能需要一些时间）...")
                    self.call_graph = self._build_call_graph(repo_root)
                    logger.info("✅ 调用图已构建，节点数: %d", len(self.call_graph))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("构建调用图失败，将回退到基于场景的粗粒度链路。原因: %s", exc)
                    self.call_graph = {}

            # 3. AST分析：优先从PR分析结果加载AST信息，避免重复分析
            if pr_analysis_path and pr_analysis_path.exists():
                # 尝试从PR分析结果目录的子目录加载AST分析结果
                pr_subdirs = [d for d in pr_analysis_path.iterdir() if d.is_dir()]
                ast_loaded = False
                for subdir in pr_subdirs:
                    ast_result_file = subdir / "pr_change_lists_with_chains.json"
                    if ast_result_file.exists():
                        try:
                            # 检查是否可以复用AST分析结果
                            # 注意：这里需要根据实际的AST分析结果格式来调整
                            logger.info("发现PR分析子目录: %s，检查是否可复用AST分析结果", subdir)
                            # 如果PR分析结果中已经包含AST信息，可以在这里加载
                            # 目前先跳过，因为AST分析器需要repo_root来工作
                            break
                        except Exception as exc:
                            logger.debug("无法从PR分析结果加载AST信息: %s", exc)
                
                # 如果无法从PR分析结果加载，则进行AST分析
                if not ast_loaded:
                    try:
                        self.ast_analyzer = ASTAnalyzer(repo_root=repo_root)
                        logger.info("开始AST分析，提取代码节点和代码块...")
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("初始化AST分析器失败: %s", exc)
                        self.ast_analyzer = None
            else:
                # 初始化AST分析器并分析代码库（步骤1：代码库静态分析）
                try:
                    self.ast_analyzer = ASTAnalyzer(repo_root=repo_root)
                    logger.info("开始AST分析，提取代码节点和代码块...")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("初始化AST分析器失败: %s", exc)
                    self.ast_analyzer = None

            kb = self._build_knowledge_base(
                repo_source=repo_source,
                repo_identifier=repo_identifier,
                repo_root=repo_root,
                summary_bucket=summary_bucket,
                file_summaries=file_summaries,
            )
            logger.info("知识库构建完成，开始保存...")
            kb_path = self._persist_kb(kb)
            logger.info("测试用例知识库已生成: %s", kb_path)
            return kb_path
        finally:
            if is_cloned and not keep_clone:
                shutil.rmtree(repo_root, ignore_errors=True)
                logger.info("已清理临时克隆仓库: %s", repo_root)

    # ------------------------------------------------------------------ #
    # 内部方法
    # ------------------------------------------------------------------ #
    def _build_repo_identifier(self, repo_source: str, repo_root: Path) -> str:
        if GitHubRepoHandler.is_github_url(repo_source):
            parsed = GitHubRepoHandler.parse_github_url(repo_source)
            if parsed:
                owner, repo = parsed
                return f"{owner}__{repo}"
        return repo_root.name

    def _is_excluded_path(self, path: Path, repo_root: Path) -> bool:
        """根据配置判断文件是否应被排除在调用图分析之外。"""
        try:
            rel = path.relative_to(repo_root)
        except ValueError:
            return False

        parts = set(rel.parts)
        if any(excluded in parts for excluded in self.exclude_dirs):
            return True
        if path.name in self.exclude_files:
            return True
        return False

    def _load_call_graph_from_pr_analysis(self, call_chains_file: Path) -> Dict[str, List[str]]:
        """
        从PR分析结果加载调用链关系
        
        Args:
            call_chains_file: PR分析结果文件路径（pr_change_lists_with_chains.json）
        
        Returns:
            调用图字典，格式: {caller: [callee1, callee2, ...]}
        """
        call_graph: Dict[str, List[str]] = {}
        
        try:
            with open(call_chains_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            # 从write_list_with_chains和read_list_with_chains中提取调用关系
            for file_info in data.get("write_list_with_chains", []) + data.get("read_list_with_chains", []):
                for func_info in file_info.get("modified_functions", []) + file_info.get("affected_functions", []):
                    func_name = func_info.get("function", "")
                    func_id = func_info.get("function_id", "")
                    
                    # 提取调用者
                    caller = func_id or func_name
                    
                    # 提取被调用者（从direct_callees）
                    callees = func_info.get("direct_callees", [])
                    if callees:
                        if caller not in call_graph:
                            call_graph[caller] = []
                        call_graph[caller].extend(callees)
                    
                    # 提取调用链中的被调用者（从call_chains）
                    call_chains = func_info.get("call_chains", [])
                    for chain in call_chains:
                        if isinstance(chain, list):
                            for i in range(len(chain) - 1):
                                caller_in_chain = chain[i]
                                callee_in_chain = chain[i + 1]
                                if caller_in_chain not in call_graph:
                                    call_graph[caller_in_chain] = []
                                if callee_in_chain not in call_graph[caller_in_chain]:
                                    call_graph[caller_in_chain].append(callee_in_chain)
            
            # 去重
            for caller, callees in call_graph.items():
                call_graph[caller] = list(set(callees))
            
            logger.info("从PR分析结果加载了 %d 个调用关系", sum(len(callees) for callees in call_graph.values()))
            
        except Exception as e:
            logger.warning("从PR分析结果加载调用链失败: %s", e)
            raise
        
        return call_graph
    
    def _build_call_graph(self, repo_root: Path) -> Dict[str, List[str]]:
        """
        使用AST扫描仓库中Python文件，构建简单的函数调用图。

        节点: 函数名（不含模块前缀）
        边: caller -> callee
        """
        graph: Dict[str, List[str]] = {}
        
        # 收集所有Python文件
        py_files = [f for f in Path(repo_root).rglob("*.py") 
                    if not self._is_excluded_path(f, repo_root)]
        
        logger.info("开始构建调用图，扫描 %d 个Python文件...", len(py_files))
        
        processed = 0
        for py_file in py_files:
            processed += 1
            if processed % 50 == 0:
                logger.info("已处理 %d/%d 个文件...", processed, len(py_files))
            
            try:
                code = py_file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue

            try:
                tree = ast.parse(code)
            except SyntaxError:
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    caller = node.name
                    calls: List[str] = []
                    for child in ast.walk(node):
                        if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
                            calls.append(child.func.id)
                    if caller not in graph:
                        graph[caller] = []
                    graph[caller].extend(calls)

        # 去重
        for caller, callees in graph.items():
            seen = set()
            uniq: List[str] = []
            for callee in callees:
                if callee not in seen:
                    seen.add(callee)
                    uniq.append(callee)
            graph[caller] = uniq

        return graph

    def _load_file_summaries(self, summary_bucket: Path) -> List[FileSummary]:
        summaries: List[FileSummary] = []
        for summary_path in sorted(summary_bucket.rglob("*.summary.json")):
            with open(summary_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
                summaries.append(FileSummary(**data))
        return summaries

    def _build_knowledge_base(
        self,
        *,
        repo_source: str,
        repo_identifier: str,
        repo_root: Path,
        summary_bucket: Path,
        file_summaries: Sequence[FileSummary],
    ) -> TestCaseKnowledgeBase:
        # 持久化 repo_root，便于后续根据 stable_location 反查源码（用于 raw_code 等）
        self.repo_root = repo_root

        # 步骤1：AST分析（如果可用）
        ast_nodes_map: Dict[str, Any] = {}  # file_path:component_name -> CodeNode
        ast_blocks_map: Dict[str, List[Any]] = {}  # file_path -> [CodeBlockInfo]
        
        if self.ast_analyzer:
            try:
                ast_nodes, ast_blocks = self.ast_analyzer.analyze_repository(repo_root)
                # 构建索引：file_path:component_name -> CodeNode
                for node in ast_nodes:
                    key = f"{node.file_path}:{node.name}"
                    ast_nodes_map[key] = node
                # 按文件路径组织代码块
                for block in ast_blocks:
                    file_path = block.stable_location.split(":")[0]
                    if file_path not in ast_blocks_map:
                        ast_blocks_map[file_path] = []
                    ast_blocks_map[file_path].append(block)
                logger.info("AST分析完成：%d 个节点，%d 个代码块", len(ast_nodes), len(ast_blocks))
            except Exception as exc:  # noqa: BLE001
                logger.warning("AST分析失败，将使用基础信息: %s", exc)

        # 步骤2：构建原子层（TestCaseEntry）
        entries: List[TestCaseEntry] = []
        
        for file_summary in file_summaries:
            file_entries, _ = self._expand_code_items_with_ast(
                file_summary, ast_nodes_map, ast_blocks_map.get(file_summary.file_path, [])
            )
            entries.extend(file_entries)

        # 步骤3：构建上层用例（业务场景）
        business_scenarios = self._aggregate_business_scenarios(entries)

        now = datetime.now(timezone.utc)
        kb = TestCaseKnowledgeBase(
            repo_identifier=repo_identifier,
            version="2.0.0",
            entries=entries,
            business_scenarios=business_scenarios,
            vector_db_meta={
                "provider": "openai",
                "model": "text-embedding-3-small",
                "dimension": 1536,
                "last_indexed_at": None
            },
            updated_at=now,
        )
        
        # 步骤4：为所有条目和场景生成语义向量
        try:
            self._generate_semantic_vectors(kb)
            logger.info("语义向量生成完成：%d 个条目，%d 个场景", len(entries), len(business_scenarios))
        except Exception as exc:
            logger.warning("生成语义向量失败，知识库将不包含向量数据: %s", exc)
        
        return kb

    def _expand_code_items(self, file_summary: FileSummary) -> List[TestCaseEntry]:
        entries: List[TestCaseEntry] = []
        for item in file_summary.items:
            entries.extend(self._convert_code_item(item, file_summary.file_path, parent_chain=[]))
        return entries

    def _expand_code_items_with_ast(
        self,
        file_summary: FileSummary,
        ast_nodes_map: Dict[str, Any],
        ast_blocks: List[Any],
    ) -> Tuple[List[TestCaseEntry], List[Any]]:
        """扩展代码项并关联AST信息（步骤2：构建原子层）"""
        entries: List[TestCaseEntry] = []
        code_blocks: List[Any] = []
        
        for item in file_summary.items:
            file_entries, file_blocks = self._convert_code_item_with_ast(
                item, file_summary.file_path, parent_chain=[], ast_nodes_map=ast_nodes_map, ast_blocks=ast_blocks
            )
            entries.extend(file_entries)
            code_blocks.extend(file_blocks)
        
        return entries, code_blocks

    def _convert_code_item(
        self,
        item: CodeItemSummary,
        file_path: str,
        parent_chain: Sequence[str],
    ) -> List[TestCaseEntry]:
        results: List[TestCaseEntry] = []
        if item.item_type == "function" and item.function_summary:
            func = item.function_summary
            if parent_chain and func.name == "decorated_function":
                # 装饰器内部包装函数场景与外层重复，跳过独立条目
                return []

            component_name = ".".join((*parent_chain, func.name)) if parent_chain else func.name
            # 生成基础AST指纹和稳定位置（如果没有AST分析器，使用基础哈希）
            base_fingerprint = self._hash_id(f"{file_path}:{component_name}:function")
            base_stable_location = f"{file_path}:{func.line_start}-{func.line_end}"
            
            # 提取测试意图和相关信息
            testing_intent = self._extract_testing_intent(func.summary, component_name)
            related_apis = self._extract_related_apis(func.summary, file_path, component_name)
            logic_labels = self._extract_logic_labels(func.summary, component_name)
            
            # 生成详细的测试用例信息
            test_case_details = self._generate_test_case_details(
                component_name=component_name,
                summary=func.summary,
                file_path=file_path,
                signature=func.signature,
            )
            
            entry = TestCaseEntry(
                entry_id=self._make_entry_id(file_path, component_name, "function"),
                component_name=component_name,
                component_type="function",
                file_path=file_path,
                signature=func.signature,
                summary=func.summary,
                description=func.summary,  # 使用 summary 作为 description
                testing_intent=testing_intent,
                related_apis=related_apis,
                logic_labels=logic_labels,
                pre_conditions=test_case_details.get("pre_conditions", []),
                test_steps=test_case_details.get("test_steps", []),
                expected_result=test_case_details.get("expected_result"),
                expected_results=test_case_details.get("expected_results", []),
                test_code=test_case_details.get("test_code"),
                scenario_title=test_case_details.get("scenario_title"),
                category=test_case_details.get("category"),
                priority=test_case_details.get("priority"),
                metadata=self._enrich_metadata(
                    component_name=component_name,
                    summary_text=func.summary,
                    file_path=file_path,
                    base_metadata={"line_start": func.line_start, "line_end": func.line_end},
                ),
            )
            results.append(entry)

            for nested in func.nested_items:
                results.extend(
                    self._convert_code_item(
                        nested,
                        file_path=file_path,
                        parent_chain=[*parent_chain, func.name],
                    )
                )

        elif item.item_type == "class" and item.class_summary:
            cls = item.class_summary
            component_name = ".".join((*parent_chain, cls.name)) if parent_chain else cls.name
            # 生成基础AST指纹和稳定位置
            base_fingerprint = self._hash_id(f"{file_path}:{component_name}:class")
            base_stable_location = f"{file_path}:{cls.line_start}-{cls.line_end}"
            
            # 提取测试意图和相关信息
            testing_intent = self._extract_testing_intent(cls.summary, component_name)
            related_apis = self._extract_related_apis(cls.summary, file_path, component_name)
            logic_labels = self._extract_logic_labels(cls.summary, component_name)
            
            # 生成详细的测试用例信息
            test_case_details = self._generate_test_case_details(
                component_name=component_name,
                summary=cls.summary,
                file_path=file_path,
                signature=None,
                component_type="class",
            )
            
            entry = TestCaseEntry(
                entry_id=self._make_entry_id(file_path, component_name, "class"),
                component_name=component_name,
                component_type="class",
                file_path=file_path,
                signature=None,
                summary=cls.summary,
                description=cls.summary,  # 使用 summary 作为 description
                testing_intent=testing_intent,
                related_apis=related_apis,
                logic_labels=logic_labels,
                pre_conditions=test_case_details.get("pre_conditions", []),
                test_steps=test_case_details.get("test_steps", []),
                expected_result=test_case_details.get("expected_result"),
                expected_results=test_case_details.get("expected_results", []),
                test_code=test_case_details.get("test_code"),
                scenario_title=test_case_details.get("scenario_title"),
                category=test_case_details.get("category"),
                priority=test_case_details.get("priority"),
                metadata=self._enrich_metadata(
                    component_name=component_name,
                    summary_text=cls.summary,
                    file_path=file_path,
                    base_metadata={
                        "attributes": cls.attributes,
                        "line_start": cls.line_start,
                        "line_end": cls.line_end,
                    },
                ),
            )
            results.append(entry)

            for nested in cls.nested_items:
                results.extend(
                    self._convert_code_item(
                        nested,
                        file_path=file_path,
                        parent_chain=[*parent_chain, cls.name],
                    )
                )

        return results

    def _convert_code_item_with_ast(
        self,
        item: CodeItemSummary,
        file_path: str,
        parent_chain: Sequence[str],
        ast_nodes_map: Dict[str, Any],
        ast_blocks: List[Any],
    ) -> Tuple[List[TestCaseEntry], List[Any]]:
        """转换代码项并关联AST信息"""
        # 先使用原有方法生成基础Entry
        entries = self._convert_code_item(item, file_path, parent_chain)
        code_blocks: List[Any] = []
        
        # 为每个Entry匹配AST节点（新模型中不再需要AST指纹和稳定位置字段）
        for entry in entries:
            # 匹配AST节点（用于增强测试意图和逻辑标签）
            ast_key = f"{file_path}:{entry.component_name}"
            ast_node = ast_nodes_map.get(ast_key)
            
            if ast_node:
                # 基于AST节点信息增强测试意图和逻辑标签
                # 可以在这里进一步优化 testing_intent 和 logic_labels
                pass
            
            # 匹配该Entry相关的代码块（用于后续处理，但不存储在Entry中）
            entry_code_blocks = self._match_code_blocks_for_entry(entry, ast_blocks)
            code_blocks.extend(entry_code_blocks)
        
        return entries, code_blocks

    def _match_code_blocks_for_entry(self, entry: TestCaseEntry, ast_blocks: List[Any]) -> List[Any]:
        """为Entry匹配相关的代码块（用于增强测试意图和逻辑标签）"""
        matched_blocks: List[Any] = []
        entry_start = entry.metadata.get("line_start", 0)
        entry_end = entry.metadata.get("line_end", 0)

        for ast_block in ast_blocks:
            # 检查代码块是否属于该Entry（通过行号范围）
            if not (entry_start <= ast_block.start_line <= entry_end):
                continue
            
            # 基于代码块信息增强 entry 的逻辑标签
            logic_lower = str(ast_block.logic_type).lower() if hasattr(ast_block, 'logic_type') else ""
            desc_lower = ast_block.description.lower() if hasattr(ast_block, 'description') else ""
            
            # 更新逻辑标签
            if logic_lower == "exception" and "#Exception" not in entry.logic_labels:
                entry.logic_labels.append("#Exception")
            if any(kw in desc_lower for kw in ("auth", "token", "jwt", "permission", "鉴权", "权限")):
                if "#Security" not in entry.logic_labels:
                    entry.logic_labels.append("#Security")
            
            matched_blocks.append(ast_block)

        return matched_blocks

    def _extract_semantic_features(self, text: str) -> List[str]:
        """从文本中提取语义特征"""
        features: List[str] = []
        text_lower = text.lower()
        
        # 简单的关键词提取
        keywords_map = {
            "validation": ["校验", "验证", "检查", "validate", "check"],
            "calculation": ["计算", "calculate", "compute", "sum", "count"],
            "exception": ["异常", "error", "exception", "try", "except"],
            "call": ["调用", "call", "invoke", "request"],
            "assignment": ["赋值", "assign", "set", "="],
        }
        
        for feature, keywords in keywords_map.items():
            if any(keyword in text_lower for keyword in keywords):
                features.append(feature)
        
        return features if features else ["general"]

    # 注意：_build_global_indexes 方法已移除，因为新模型不再需要这些索引

    def _make_entry_id(self, file_path: str, component_name: str, component_type: str) -> str:
        raw = f"{file_path}:{component_name}:{component_type}"
        return self._hash_id(raw)

    def _hash_id(self, seed: str, length: int = 12) -> str:
        return hashlib.md5(seed.encode("utf-8")).hexdigest()[:length]

    def _generate_test_case_details(
        self,
        component_name: str,
        summary: str,
        file_path: str,
        signature: Optional[str] = None,
        component_type: str = "function",
    ) -> Dict[str, Any]:
        """
        生成详细的测试用例信息，包括前置条件、测试步骤、预期结果等
        
        Returns:
            包含测试用例详细信息的字典
        """
        details = {
            "pre_conditions": [],
            "test_steps": [],
            "expected_result": None,
            "expected_results": [],
            "test_code": None,
            "scenario_title": None,
            "category": "functional",
            "priority": "medium",
        }
        
        # 尝试使用LLM生成详细测试用例信息
        if self.llm:
            try:
                llm_details = self._llm_generate_test_case_details(
                    component_name=component_name,
                    summary=summary,
                    file_path=file_path,
                    signature=signature,
                    component_type=component_type,
                )
                if llm_details:
                    details.update(llm_details)
            except Exception as e:
                logger.debug("LLM生成测试用例详情失败，使用规则生成: %s", e)
        
        # 如果LLM生成失败或未使用LLM，使用规则生成
        if not details.get("test_steps"):
            details.update(self._rule_based_generate_test_case_details(
                component_name=component_name,
                summary=summary,
                file_path=file_path,
                signature=signature,
                component_type=component_type,
            ))
        
        return details
    
    def _llm_generate_test_case_details(
        self,
        component_name: str,
        summary: str,
        file_path: str,
        signature: Optional[str] = None,
        component_type: str = "function",
    ) -> Optional[Dict[str, Any]]:
        """使用LLM生成详细的测试用例信息"""
        try:
            prompt = f"""你是测试专家，请为以下{component_type}生成详细的测试用例信息。

组件名称: {component_name}
文件路径: {file_path}
函数签名: {signature or 'N/A'}
功能摘要: {summary}

请生成标准的测试用例，包含以下信息：

1. 前置条件（pre_conditions）：测试执行前需要满足的条件，3-5条
   - 格式：清晰描述需要准备的环境、数据、配置等
   - 示例：["测试环境已部署相关服务", "准备有效的测试数据", "配置必要的依赖项"]

2. 测试步骤（test_steps）：详细的执行步骤，5-8条
   - 格式：使用清晰的步骤描述，避免包含文件路径等实现细节
   - 格式：步骤1、步骤2...或使用Given-When-Then格式
   - 示例：["准备测试数据", "调用函数并传入参数", "验证返回结果", "检查异常情况"]

3. 预期结果（expected_results）：多个预期结果，3-5条
   - 格式：清晰描述每个预期结果
   - 示例：["函数返回正确的结果", "异常情况被正确处理", "日志记录符合预期"]

请以JSON格式输出，格式如下：
{{
  "pre_conditions": ["条件1", "条件2", ...],
  "test_steps": ["步骤1", "步骤2", ...],
  "expected_results": ["结果1", "结果2", ...],
  "scenario_title": "场景标题",
  "category": "functional|security|robustness|integration",
  "priority": "high|medium|low"
}}

要求：
- 前置条件要具体、可执行
- 测试步骤要清晰、按顺序，避免包含文件路径等实现细节
- 预期结果要明确、可验证
- 所有内容使用中文

只输出JSON，不要包含其他说明。"""
            
            response = self.llm.invoke(prompt)
            if not response:
                return None
            
            # 解析JSON响应
            import json
            start = response.find("{")
            end = response.rfind("}")
            if start == -1 or end == -1 or end <= start:
                return None
            
            json_str = response[start:end + 1]
            result = json.loads(json_str)
            
            # 提取expected_result（单个）
            expected_result = None
            if result.get("expected_results"):
                expected_result = "; ".join(result["expected_results"][:3])
            
            return {
                "pre_conditions": result.get("pre_conditions", [])[:5],
                "test_steps": result.get("test_steps", [])[:8],
                "expected_result": expected_result,
                "expected_results": result.get("expected_results", [])[:5],
                "scenario_title": result.get("scenario_title"),
                "category": result.get("category", "functional"),
                "priority": result.get("priority", "medium"),
            }
        except Exception as e:
            logger.debug("LLM生成测试用例详情异常: %s", e)
            return None
    
    def _rule_based_generate_test_case_details(
        self,
        component_name: str,
        summary: str,
        file_path: str,
        signature: Optional[str] = None,
        component_type: str = "function",
    ) -> Dict[str, Any]:
        """基于规则生成测试用例详情（LLM不可用时的回退方案）"""
        summary_lower = summary.lower()
        name_lower = component_name.lower()
        
        # 生成前置条件
        pre_conditions = [
            f"导入 {component_name} 所在模块 `{file_path}`",
            "准备最小化依赖（配置、外部服务 Mock、数据库连接等）",
        ]
        
        # 根据组件类型和功能添加特定前置条件
        if "upload" in name_lower or "文件" in summary:
            pre_conditions.append("准备合法与非法输入样本，并开启详细日志")
        if "auth" in name_lower or "token" in name_lower or "鉴权" in summary:
            pre_conditions.append("准备有效和无效的认证凭证")
        if "db" in name_lower or "database" in name_lower or "数据库" in summary:
            pre_conditions.append("准备测试数据库连接和测试数据")
        if "api" in name_lower or "http" in summary_lower:
            pre_conditions.append("Mock外部API响应")
        
        # 生成测试步骤
        test_steps = []
        
        # 主流程步骤
        if component_type == "function":
            test_steps.append("准备测试数据，包括正常输入和边界值")
            test_steps.append(f"调用 {component_name} 函数，传入测试数据")
            test_steps.append("验证函数返回值是否符合预期")
            test_steps.append("检查函数执行后的状态变化（如有）")
        else:
            test_steps.append(f"实例化 {component_name} 类")
            test_steps.append("准备测试数据")
            test_steps.append("调用核心方法，传入测试数据")
            test_steps.append("验证对象状态和方法返回值")
        
        # 根据功能特点添加特定步骤
        if "upload" in name_lower or "文件" in summary:
            test_steps.append("测试文件上传功能，使用合法文件名")
            test_steps.append("测试文件上传功能，使用包含非法字符的文件名（如 '../test.txt'），验证安全过滤")
            test_steps.append("测试文件上传功能，使用系统路径（如 '/etc/passwd'），验证仅允许写入指定目录")
        if "auth" in name_lower or "token" in name_lower or "鉴权" in summary:
            test_steps.append("使用有效token调用接口，验证成功响应")
            test_steps.append("使用无效token调用接口，验证返回401错误")
            test_steps.append("使用过期token调用接口，验证正确处理")
        if "timeout" in summary_lower or "超时" in summary:
            test_steps.append("模拟外部依赖超时场景")
            test_steps.append("验证系统返回504错误或超时处理结果")
            test_steps.append("检查日志记录是否符合预期")
        
        # 如果没有生成足够的步骤，添加通用步骤
        if len(test_steps) < 5:
            test_steps.extend([
                f"测试 {component_name} 的正常功能流程",
                f"测试 {component_name} 的边界值处理",
                f"测试 {component_name} 的异常参数处理",
                "验证异常情况下的错误处理机制",
            ])
        
        # 生成预期结果
        expected_results = [
            f"{component_name} 的返回值符合预期",
            f"{component_name} 的状态变化符合业务逻辑",
            "关键日志和事件记录正确",
        ]
        
        if "upload" in name_lower or "文件" in summary:
            expected_results.extend([
                "非法字符被正确过滤",
                "文件仅被写入到允许的目录",
                "文件上传功能正常工作",
            ])
        if "auth" in name_lower or "token" in name_lower or "鉴权" in summary:
            expected_results.extend([
                "有效token通过验证，返回成功响应",
                "无效token被拒绝，返回401错误",
                "鉴权逻辑正确执行",
            ])
        if "timeout" in summary_lower or "超时" in summary:
            expected_results.extend([
                "超时场景返回504错误或正确的超时处理结果",
                "超时事件被正确记录到日志",
                "系统在超时后能够正常恢复",
            ])
        
        # 确定类别和优先级
        category = "functional"
        priority = "medium"
        
        if any(kw in summary_lower or kw in name_lower for kw in ["auth", "token", "permission", "权限", "安全"]):
            category = "security"
            priority = "high"
        elif any(kw in summary_lower or kw in name_lower for kw in ["timeout", "超时", "exception", "异常"]):
            category = "robustness"
        elif any(kw in summary_lower or kw in name_lower for kw in ["integration", "集成", "chain", "链路"]):
            category = "integration"
        
        return {
            "pre_conditions": pre_conditions[:5],
            "test_steps": test_steps[:8],
            "expected_result": "; ".join(expected_results[:3]),
            "expected_results": expected_results[:5],
            "scenario_title": "主流程验证",
            "category": category,
            "priority": priority,
        }
    
    def _extract_testing_intent(self, summary_text: str, component_name: str) -> str:
        """从摘要中提取测试意图"""
        # 基于摘要和组件名生成测试意图
        summary_lower = summary_text.lower()
        name_lower = component_name.lower()
        
        # 根据关键词推断测试意图
        if any(kw in summary_lower or kw in name_lower for kw in ["auth", "token", "jwt", "鉴权", "权限"]):
            return f"验证 {component_name} 的鉴权逻辑，确保合法和非法凭证都能被正确处理"
        elif any(kw in summary_lower or kw in name_lower for kw in ["upload", "文件上传", "保存文件"]):
            return f"验证 {component_name} 的文件上传功能，确保文件安全性和路径校验"
        elif any(kw in summary_lower or kw in name_lower for kw in ["timeout", "超时", "retry", "重试"]):
            return f"验证 {component_name} 在超时和依赖失败场景下的降级和恢复机制"
        elif any(kw in summary_lower or kw in name_lower for kw in ["db", "database", "sql", "事务"]):
            return f"验证 {component_name} 的数据一致性和事务处理能力"
        elif any(kw in summary_lower or kw in name_lower for kw in ["cache", "缓存"]):
            return f"验证 {component_name} 的缓存逻辑和一致性"
        else:
            return f"验证 {component_name} 的核心功能，确保输入输出符合预期"

    def _extract_related_apis(self, summary_text: str, file_path: str, component_name: str) -> List[str]:
        """提取关联的API/函数"""
        apis: List[str] = []
        
        # 从摘要中提取API路径
        api_paths = re.findall(r"/api/[a-zA-Z0-9/_\-]+", summary_text)
        apis.extend(api_paths)
        
        # 从文件路径推断
        if "api" in file_path.split("/"):
            apis.append(f"{file_path}:{component_name}")
        
        # 从摘要中提取函数调用
        func_calls = re.findall(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\(", summary_text)
        for func in func_calls[:5]:  # 限制数量
            if func not in ["print", "len", "str", "int", "list", "dict"]:  # 排除内置函数
                apis.append(f"{file_path}:{func}")
        
        return sorted(set(apis))

    def _extract_logic_labels(self, summary_text: str, component_name: str) -> List[str]:
        """提取逻辑/技术标签"""
        labels: List[str] = []
        summary_lower = summary_text.lower()
        name_lower = component_name.lower()
        
        # 根据关键词添加标签
        if any(kw in summary_lower or kw in name_lower for kw in ["transaction", "事务", "commit", "rollback"]):
            labels.append("#Transaction")
        if any(kw in summary_lower or kw in name_lower for kw in ["concurrent", "并发", "thread", "async"]):
            labels.append("#Concurrency")
        if any(kw in summary_lower or kw in name_lower for kw in ["fallback", "降级", "cache", "default"]):
            labels.append("#Fallback")
        if any(kw in summary_lower or kw in name_lower for kw in ["validate", "校验", "check", "verify"]):
            labels.append("#Validation")
        if any(kw in summary_lower or kw in name_lower for kw in ["exception", "异常", "error", "try"]):
            labels.append("#Exception")
        if any(kw in summary_lower or kw in name_lower for kw in ["auth", "token", "permission", "权限"]):
            labels.append("#Security")
        
        return labels if labels else []

    def _infer_risk_tags(self, summary_text: str, component_name: str) -> List[str]:
        summary_lower = summary_text.lower()
        name_lower = component_name.lower()

        # 默认认为是功能相关
        tags: List[str] = ["functional"]
        for rule in self.tag_rules:
            keywords = rule.get("keywords", [])
            if any(keyword in summary_lower or keyword in name_lower for keyword in keywords):
                tag = rule.get("tag", "functional")
                tags.append(tag)

        seen = set()
        ordered_tags: List[str] = []
        for tag in tags:
            if tag not in seen:
                seen.add(tag)
                ordered_tags.append(tag)
        return ordered_tags

    # 注意：_build_function_scenarios 方法已移除，因为新模型不再使用 atomic_scenarios
    def _build_function_scenarios(
        self, summary_text: str, component_name: str, code_block_ids: Optional[List[str]] = None
    ) -> List[Any]:
        summary_lower = summary_text.lower()
        anchor = f"{component_name}"
        code_block_ids = code_block_ids or []

        scenarios: List[Any] = [
            {
                "title": "主流程验证",
                "description": (
                    f'根据摘要"{summary_text}"构造 2~3 组典型输入，断言 {anchor} 的返回值、'
                    "状态变化及关键日志/事件均符合业务预期。覆盖成功路径的核心分支。"
                ),
                "category": "functional",
                "priority": "medium",
            },
            {
                "title": "输入边界与异常",
                "description": (
                    "注入 None、空字符串、超长字符串(>1024)、极小/极大数值、非法结构体；"
                    "期望函数返回显式错误/默认值且不抛出未捕获异常，同时记录告警日志。"
                ),
                "category": "robustness",
                "priority": "medium",
            },
        ]

        for rule in self.domain_rules:
            match_keywords = [keyword.lower() for keyword in rule.get("match", [])]
            if any(keyword in summary_lower for keyword in match_keywords):
                # 兼容 desc 和 description 字段，如果没有则从 title 生成
                desc = rule.get("desc") or rule.get("description")
                if not desc:
                    # 如果没有描述，根据 title 和 category 生成默认描述
                    title = rule.get("title", "未命名场景")
                    category = rule.get("category", "functional")
                    desc = f"针对 {component_name} 的 {title} 场景，验证 {category} 相关功能。"
                
                scenarios.append({
                    "title": rule.get("title", "未命名场景"),
                    "description": desc,
                    "category": rule.get("category", "functional"),
                    "priority": rule.get("priority", "medium"),
                })

        return self._deduplicate_scenarios(scenarios)

    # 注意：_build_class_scenarios 方法已移除，因为新模型不再使用 atomic_scenarios
    def _build_class_scenarios(self, summary_text: str, component_name: str) -> List[Any]:
        scenarios = [
            {
                "title": "类实例化与默认配置",
                "description": f"针对 {component_name} 的初始化路径，验证属性默认值及依赖注入是否正确。",
                "category": "integration",
                "priority": "low",
            },
            {
                "title": "组合方法协同",
                "description": "串联调用类的核心方法，验证状态变化、缓存及资源释放。",
                "category": "functional",
                "priority": "medium",
            },
        ]
        if "缓存" in summary_text or "单例" in summary_text or "resource" in summary_text.lower():
            scenarios.append({
                "title": "资源生命周期",
                "description": "模拟长生命周期/异常终止，确认资源释放、连接关闭与重复初始化安全。",
                "category": "robustness",
                "priority": "medium",
            })
        return self._deduplicate_scenarios(scenarios)

    def _deduplicate_scenarios(self, scenarios: Iterable[Any]) -> List[Any]:
        seen_titles = set()
        unique: List[Any] = []
        for scenario in scenarios:
            title = scenario.get("title") if isinstance(scenario, dict) else getattr(scenario, "title", "")
            if title and title not in seen_titles:
                seen_titles.add(title)
                unique.append(scenario)
        return unique

    def _enrich_metadata(
        self,
        *,
        component_name: str,
        summary_text: str,
        file_path: str,
        base_metadata: Dict[str, Any],
    ) -> Dict[str, Any]:
        metadata = dict(base_metadata)
        api_paths = self._infer_api_paths(component_name, summary_text, file_path)
        related_config = self._infer_related_config(component_name, summary_text)
        history_bugs = self._infer_history_bugs(component_name, summary_text)

        if api_paths:
            metadata["api_paths"] = api_paths
        if related_config:
            metadata["related_config"] = related_config
        if history_bugs:
            metadata["history_bugs"] = history_bugs

        return metadata

    def _infer_api_paths(self, component_name: str, summary_text: str, file_path: str) -> List[str]:
        paths = re.findall(r"/api/[a-zA-Z0-9/_\-]+", summary_text)
        if paths:
            return sorted(set(paths))

        if "api" in file_path.split("/"):
            guess = f"/api/{component_name.replace('_', '-').lower()}"
            return [guess]

        if any(keyword in component_name.lower() for keyword in ("upload", "download", "auth", "data")):
            return [f"/api/{component_name.replace('_', '-').lower()}"]

        return []

    def _infer_related_config(self, component_name: str, summary_text: str) -> List[str]:
        configs = sorted(
            {match for match in re.findall(r"\b[A-Z][A-Z0-9_]{2,}\b", summary_text) if not match.isdigit()}
        )
        lower_name = component_name.lower()
        if "upload" in lower_name:
            configs.extend(["MAX_FILE_SIZE=10MB", "ALLOWED_EXTENSIONS=['jpg','png']", "UPLOAD_FOLDER=/uploads"])
        if "token" in lower_name or "auth" in lower_name:
            configs.extend(["TOKEN_EXPIRE_MINUTES=30", "ALLOWED_ALGORITHMS=['HS256']"])
        if "external" in lower_name or "http" in summary_text.lower():
            configs.append("EXTERNAL_API_TIMEOUT=5s")
        return sorted(set(configs))

    def _infer_history_bugs(self, component_name: str, summary_text: str) -> List[str]:
        history: List[str] = []
        lower = component_name.lower()
        if "upload" in lower:
            history.append("文件重名时未追加时间戳导致覆盖（已修复）")
            history.append("上传目录权限不足导致失败（需提前校验）")
        if "filter" in lower or "sensitive" in summary_text.lower():
            history.append("嵌套结构未脱敏导致敏感信息泄露（需递归处理）")
        if "token" in lower or "auth" in lower:
            history.append("过期 token 未及时失效（需检查过期时间）")
        if "external" in lower:
            history.append("下游 5xx 未触发熔断，导致接口雪崩（已增加熔断）")
        return history

    def _aggregate_business_scenarios(self, entries: Sequence[TestCaseEntry]) -> List[ScenarioCase]:
        """聚合业务场景，基于测试意图和涉及模块"""
        scenario_map: Dict[str, ScenarioCase] = {}
        
        # 按测试意图和模块分组
        for entry in entries:
            # 从 entry 的 testing_intent 和 logic_labels 生成场景
            intent_key = entry.testing_intent or f"验证 {entry.component_name} 功能"
            module = self._infer_module_name(entry.file_path)
            
            key = f"{intent_key}:{module}"
            if key not in scenario_map:
                scenario_map[key] = ScenarioCase(
                    scenario_id=self._hash_id(f"scenario:{key}"),
                    title=f"{entry.component_name} 测试场景",
                    testing_intent=intent_key,
                    involved_modules=[module] if module else [],
                    steps=[f"测试 {entry.component_name} 的核心功能"],
                    related_atomic_case_ids=[],
                )
            
            scenario_case = scenario_map[key]
            if entry.entry_id not in scenario_case.related_atomic_case_ids:
                scenario_case.related_atomic_case_ids.append(entry.entry_id)
            
            # 更新涉及模块
            if module and module not in scenario_case.involved_modules:
                scenario_case.involved_modules.append(module)
            
            # 更新步骤
            step = f"验证 {entry.component_name} ({entry.component_type})"
            if step not in scenario_case.steps:
                scenario_case.steps.append(step)

        scenarios = list(scenario_map.values())
        existing_ids = {entry.entry_id for entry in entries}
        filtered: List[ScenarioCase] = []
        for scenario in scenarios:
            scenario.related_atomic_case_ids = [
                case_id for case_id in scenario.related_atomic_case_ids if case_id in existing_ids
            ]
            if scenario.related_atomic_case_ids:
                filtered.append(scenario)
        return filtered

    # 注意：_build_exception_cases 方法已移除，因为新模型不再使用 ExceptionCase
    def _build_exception_cases(self, entries: Sequence[TestCaseEntry]) -> List[Any]:
        # 新模型不再需要异常用例，返回空列表
        return []

        for case in exception_map.values():
            case.trigger_conditions = self._deduplicate_texts(case.trigger_conditions)
            case.expected_results = self._deduplicate_texts(case.expected_results)
            case.recovery_strategy = self._deduplicate_texts(case.recovery_strategy)
            case.detection_methods = self._deduplicate_texts(case.detection_methods)

        return list(exception_map.values())

    def _extract_exception_signals(self, entry: TestCaseEntry) -> List[str]:
        summary_lower = entry.summary.lower()
        name_lower = entry.component_name.lower()
        signals: List[str] = []
        target_text = f"{name_lower} {summary_lower}"

        for exc_type, keywords in self.exception_keywords.items():
            if any(keyword.lower() in target_text for keyword in keywords):
                signals.append(exc_type)

        if not signals:
            signals.append("generic_boundary")

        return signals

    def _build_exception_triggers(self, exc_type: str, entry: TestCaseEntry) -> List[str]:
        metadata = entry.metadata or {}
        params = self._extract_parameter_names(entry.signature)
        primary_param = params[0] if params else "关键参数"
        api_path = metadata.get("api_paths", [None])[0]
        triggers: List[str] = []

        if exc_type == "timeout":
            if api_path:
                triggers.append(
                    f"{entry.component_name} 调用外部接口 {api_path} 时，将响应时间模拟为 > 10 秒（超出超时阈值）。"
                )
            triggers.append(
                f"{entry.component_name} 处理大文件/慢 IO 时，通过 fault injection 将 I/O 操作阻塞，触发 TimeoutError。"
            )
        elif exc_type == "null_or_empty":
            triggers.append(f"{entry.component_name} 的参数 {primary_param} 依次传入 None、''、空数组，观察输入校验。")
        elif exc_type == "out_of_range":
            triggers.append(
                f"{entry.component_name} 的参数 {primary_param} 传入 0、-1、999999 等越界值，验证阈值控制。"
            )
        elif exc_type == "dependency_failure":
            detail = api_path or "外部依赖"
            triggers.append(f"Mock {detail} 返回 500/503、DNS 失败或抛出异常，验证调用方的异常处理。")
        elif exc_type == "permission_breach":
            triggers.append(
                f"使用低权限或过期 token 调用 {entry.component_name}（如 {api_path or '受保护接口'}），模拟越权访问。"
            )
        elif exc_type == "file_injection":
            triggers.append(
                f"向 {entry.component_name} 上传文件名为 '../etc/passwd'、'/tmp/evil.sh'、超长名称的文件，观察路径校验。"
            )
        elif exc_type == "data_leakage":
            triggers.append(
                f"{entry.component_name} 处理包含 password/token 的数据，并在日志或响应中检查是否残留明文。"
            )
        else:  # generic_boundary
            triggers.append(f"{entry.component_name} 覆盖空值、极值、非法结构体等边界条件。")

        return triggers

    def _build_exception_expectations(self, exc_type: str, entry: TestCaseEntry) -> List[str]:
        metadata = entry.metadata or {}
        api_path = metadata.get("api_paths", [None])[0]
        expectations: List[str] = []
        name_lower = entry.component_name.lower()

        if exc_type == "timeout":
            status = "504" if ("external" in name_lower or api_path) else "408" if "upload" in name_lower else "500"
            expectations.extend(
                [
                    f"{entry.component_name} 捕获 TimeoutError/asyncio.TimeoutError，返回状态码 {status} 并提示「操作超时，请稍后重试」。",
                    "错误日志包含超时接口/文件、耗时及请求 ID，系统可继续处理后续请求。",
                ]
            )
        elif exc_type == "null_or_empty":
            expectations.extend(
                [
                    f"检测到空参数后立即返回 400（缺少 {entry.component_name} 入参），并给出明确提示。",
                    "未执行后续逻辑，记录一次告警或审计日志。",
                ]
            )
        elif exc_type == "out_of_range":
            expectations.extend(
                [
                    "输入越界时返回 400 或自动截断到安全范围，并在响应中说明允许区间。",
                    "不会发生数组越界/SQL 错误，日志保留越界值以供排查。",
                ]
            )
        elif exc_type == "dependency_failure":
            expectations.extend(
                [
                    f"{entry.component_name} 捕获下游异常，返回降级响应或缓存数据，避免阻塞。",
                    "触发熔断/重试统计，并向监控平台上报依赖故障。",
                ]
            )
        elif exc_type == "permission_breach":
            expectations.extend(
                [
                    "越权请求返回 403，无内部堆栈或敏感信息泄露。",
                    "审计日志记录用户 ID、角色、访问的资源路径、来源 IP。",
                ]
            )
        elif exc_type == "file_injection":
            expectations.extend(
                [
                    "非法文件名被 secure_filename 等策略过滤，拒绝写入非受控目录。",
                    "若检测到注入尝试，返回 400 并记录安全事件，临时文件被清理。",
                ]
            )
        elif exc_type == "data_leakage":
            expectations.extend(
                [
                    "日志与响应中的敏感字段（token/password等）全部被脱敏或移除。",
                    "系统只保留必要的操作凭证，不写入明文敏感信息。",
                ]
            )
        else:
            expectations.append("边界输入返回默认值/空结果，服务保持可用。")

        return expectations

    def _build_exception_recoveries(self, exc_type: str, entry: TestCaseEntry) -> List[str]:
        recoveries: Dict[str, List[str]] = {
            "timeout": [
                "实现指数退避重试（如最多 3 次，每次间隔 1s），最终返回降级/缓存数据。",
                "提供手动重试入口或前端提示，可安全重传请求。",
            ],
            "null_or_empty": [
                "在入口处统一参数校验，返回 400 并引导填写必填字段。",
            ],
            "out_of_range": [
                "启用参数上限/下限配置，超限时自动截断或拒绝，并建议合理取值。",
            ],
            "dependency_failure": [
                "结合熔断器/降级开关，切换到缓存或备份依赖，告警运维团队。",
            ],
            "permission_breach": [
                "触发风控/告警流程，临时冻结异常账号或要求二次验证。",
            ],
            "file_injection": [
                "启用白名单扩展名和 secure_filename，检测到注入时立即清理临时文件。",
            ],
            "data_leakage": [
                "统一走脱敏组件输出，只留必要字段；对日志开启访问控制和定期审计。",
            ],
            "generic_boundary": [
                "返回默认值或错误提示，并将异常上报监控，确保线程池不崩溃。",
            ],
        }
        return recoveries.get(exc_type, recoveries["generic_boundary"])

    def _build_exception_detections(self, exc_type: str) -> List[str]:
        mapping: Dict[str, List[str]] = {
            "timeout": [
                "使用 pytest-mock/respx 模拟 TimeoutError 或延迟响应。",
                "在集成环境中注入限速代理，观测超时行为。",
            ],
            "null_or_empty": [
                "pytest.mark.parametrize 传入 None/''/[] 等空值。",
            ],
            "out_of_range": [
                "参数化测试覆盖 -1、0、999999 等极值。",
            ],
            "dependency_failure": [
                "Mock requests/HTTP client 抛出 ConnectionError 或返回 5xx。",
                "在本地代理中断开到下游的连接。",
            ],
            "permission_breach": [
                "使用不同角色/过期 token 调用接口，断言 403。",
            ],
            "file_injection": [
                "上传包含 ../、绝对路径、超长名称的文件，查看存储路径是否受控。",
            ],
            "data_leakage": [
                "将敏感字段注入日志/响应路径，检查输出是否被脱敏。",
            ],
            "generic_boundary": [
                "构造空值/极值/非法结构的综合测试用例。",
            ],
        }
        return mapping.get(exc_type, mapping["generic_boundary"])

    def _exception_severity(self, exc_type: str) -> str:
        mapping = {
            "timeout": "critical",
            "dependency_failure": "critical",
            "permission_breach": "critical",
            "file_injection": "major",
            "data_leakage": "major",
            "null_or_empty": "minor",
            "out_of_range": "minor",
        }
        return mapping.get(exc_type, "major")

    def _deduplicate_texts(self, texts: List[str]) -> List[str]:
        seen = set()
        deduped: List[str] = []
        for text in texts:
            if text not in seen:
                seen.add(text)
                deduped.append(text)
        return deduped

    def _extract_parameter_names(self, signature: Optional[str]) -> List[str]:
        if not signature or "(" not in signature or ")" not in signature:
            return []
        try:
            params_str = signature.split("(", 1)[1].rsplit(")", 1)[0]
        except IndexError:
            return []
        params: List[str] = []
        for raw in params_str.split(","):
            name = raw.strip()
            if not name:
                continue
            name = name.replace("*", "")
            if ":" in name:
                name = name.split(":", 1)[0]
            if "=" in name:
                name = name.split("=", 1)[0]
            name = name.strip()
            if name and name not in {"self"}:
                params.append(name)
        return params

    def _build_chain_flow(
        self,
        scenario: ScenarioCase,
        atomic_index: Dict[str, TestCaseEntry],
    ) -> List[str]:
        """
        使用调用图对同一业务场景下的函数进行排序，形成更贴近真实执行路径的链路。
        """
        entries: List[TestCaseEntry] = []
        for entry_id in scenario.related_atomic_case_ids:
            entry = atomic_index.get(entry_id)
            if not entry:
                continue
            entries.append(entry)

        if not entries:
            return []

        # 基于调用图对函数名排序
        names = [entry.component_name for entry in entries]
        if self.call_graph:
            ordered_names = self._order_by_call_graph(names)
            # 保持每个名字对应的多个entry顺序
            name_to_entries: Dict[str, List[TestCaseEntry]] = {}
            for entry in entries:
                name_to_entries.setdefault(entry.component_name, []).append(entry)

            flow: List[str] = []
            seen = set()
            for name in ordered_names:
                for entry in name_to_entries.get(name, []):
                    step = f"{Path(entry.file_path).name}/{entry.component_name}"
                    if step not in seen:
                        seen.add(step)
                        flow.append(step)
            return flow

        # 回退：保持场景中原始顺序
        flow: List[str] = []
        seen = set()
        for entry in entries:
            step = f"{Path(entry.file_path).name}/{entry.component_name}"
            if step not in seen:
                seen.add(step)
                flow.append(step)
        return flow

    def _order_by_call_graph(self, names: Sequence[str]) -> List[str]:
        """
        在调用图的约束下对函数名进行拓扑排序，仅考虑 names 集合内部的调用关系。
        """
        nodes = set(names)
        if not nodes:
            return []

        adj: Dict[str, List[str]] = {name: [] for name in nodes}
        indegree: Dict[str, int] = {name: 0 for name in nodes}

        for caller in nodes:
            for callee in self.call_graph.get(caller, []):
                if callee in nodes:
                    adj[caller].append(callee)
                    indegree[callee] += 1

        queue: List[str] = [n for n in nodes if indegree[n] == 0]
        ordered: List[str] = []

        while queue:
            current = queue.pop(0)
            ordered.append(current)
            for callee in adj[current]:
                indegree[callee] -= 1
                if indegree[callee] == 0:
                    queue.append(callee)

        # 若存在环或孤立点，追加剩余节点
        for name in nodes:
            if name not in ordered:
                ordered.append(name)

        return ordered

    def _modules_from_flow(self, flow: Sequence[str]) -> List[str]:
        modules: List[str] = []
        for step in flow:
            module = step.split("/", 1)[0]
            if module not in modules:
                modules.append(module)
        return modules

    def _unique_module_files(self, modules: Sequence[str]) -> List[str]:
        seen = set()
        ordered: List[str] = []
        for module in modules:
            if module not in seen:
                seen.add(module)
                ordered.append(module)
        return ordered

    def _derive_chain_risk_level(self, scenario_ids: Sequence[str], priority_map: Dict[str, str]) -> str:
        priorities = {priority_map.get(sid, "medium") for sid in scenario_ids}
        if "high" in priorities:
            return "high"
        if "medium" in priorities:
            return "medium"
        return "low"

    def _build_chain_validation_points(
        self,
        flow: Sequence[str],
        scenario: ScenarioCase,
    ) -> List[str]:
        points: List[str] = []
        for idx in range(len(flow) - 1):
            src = flow[idx]
            dst = flow[idx + 1]
            points.append(f"验证 {src} 输出的关键参数/状态被 {dst} 正确接收，无篡改或遗漏。")

        if scenario.category == "security":
            points.append("验证鉴权结果在链路中透传一致，越权请求被准确阻断。")
            points.append("验证敏感信息在跨模块日志/响应中均已脱敏。")
        if scenario.category == "robustness":
            points.append("验证异常在链路中逐级向上抛出时被友好处理，无 500 崩溃。")
        if scenario.category == "functional":
            points.append("验证链路整体业务数据与数据库状态保持一致。")
        if any("upload" in step.lower() for step in flow):
            points.append("验证文件流从入口到存储模块路径受控，未写入未知目录。")

        return points

    def _build_chain_validation_methods(self, scenario: ScenarioCase) -> List[str]:
        methods: List[str] = []
        if scenario.verification_methods:
            methods.extend(scenario.verification_methods)
        methods.extend(
            [
                "使用接口自动化（Postman/pytest-httpx）执行完整链路并抓包分析。",
                "在关键模块添加结构化日志，关联 request_id 验证参数传递轨迹。",
            ]
        )
        if scenario.category == "security":
            methods.append("结合安全扫描/越权测试工具验证 token 透传与脱敏。")
        if scenario.category == "robustness":
            methods.append("使用 fault injection 工具模拟下游异常观察链路恢复。")
        return methods

    # 注意：_build_cross_module_chains 方法已移除，因为新模型不再使用 CrossModuleChain
    def _build_cross_module_chains(
        self,
        *,
        business_scenarios: Sequence[ScenarioCase],
        entries: Sequence[TestCaseEntry],
    ) -> List[Any]:
        atomic_index: Dict[str, TestCaseEntry] = {entry.entry_id: entry for entry in entries}
        scenario_priority: Dict[str, str] = {scenario.scenario_id: scenario.priority for scenario in business_scenarios}
        chain_map: Dict[str, Dict[str, Any]] = {}

        for scenario in business_scenarios:
            flow = self._build_chain_flow(scenario, atomic_index)
            if len(flow) < 2:
                continue

            modules = self._modules_from_flow(flow)
            key = "->".join(modules)
            if key not in chain_map:
                chain_map[key] = {
                    "title": f"{modules[0].split('/')[-1]}→{modules[-1].split('/')[-1]}链路",
                    "modules": modules,
                    "scenario_ids": set(),
                    "atomic_ids": set(),
                    "flows": [],
                    "validation_points": [],
                    "validation_methods": [],
                }

            bucket = chain_map[key]
            bucket["scenario_ids"].add(scenario.scenario_id)
            # track 原子用例（此处的 ID 即为 TestCaseEntry.entry_id）
            bucket["atomic_ids"].update(scenario.related_atomic_case_ids)
            bucket["flows"].append(" → ".join(flow))
            bucket["validation_points"].extend(self._build_chain_validation_points(flow, scenario))
            bucket["validation_methods"].extend(self._build_chain_validation_methods(scenario))

        chains: List[Any] = []
        # 新模型不再需要跨模块链路，返回空列表
        return chains

    def _infer_module_name(self, file_path: str) -> str:
        path = Path(file_path)
        parts = path.parts
        if "src" in parts:
            idx = parts.index("src")
            module_parts = parts[idx + 1 : idx + 3]
            if module_parts:
                return "/".join(module_parts)
        return "/".join(parts[-2:])

    def _build_scenario_blueprint(
        self,
        scenario: Any,
        entry: TestCaseEntry,
    ) -> Dict[str, Any]:
        title = scenario.get("title") if isinstance(scenario, dict) else getattr(scenario, "title", "")
        category = scenario.get("category") if isinstance(scenario, dict) else getattr(scenario, "category", "functional")

        if title == "资源生命周期":
            category = "robustness"
        elif title == "组合方法协同":
            category = "functional"

        pre_conditions = self._default_preconditions(entry, category)
        steps = self._default_steps(entry, scenario)
        verification_methods = scenario.verification_methods or ["单元测试 + 日志校验"]

        if title == "安全验证与异常凭证":
            pre_conditions = [
                "启动 API 服务并可通过 8000 端口访问",
                "初始化含普通用户(ID:1001)与管理员(ID:9999)的测试数据",
                "生成合法 JWT、过期 JWT、伪造签名 token、空 token",
            ]
            steps = [
                "调用被 require_auth 装饰的接口（如 /api/user/1001），携带合法普通用户 token，期望 200 与正确数据",
                "调用同一接口但 Authorization 为空，期望返回 401 且日志记录空 token 访问",
                "携带伪造 token（篡改签名）调用接口，validate_token 应返回 False，接口返回 401",
                "使用普通用户 token 访问 /api/user/9999（管理员），应返回 403 并提示无权限",
                "调用 log 相关接口传入包含 token/password 的 JSON，filter_sensitive_data 应将敏感值替换为 ***",
            ]
            verification_methods = [
                "API 集成测试 + 日志断言",
                "检索审计日志确认记录用户ID/IP/时间",
            ]

        return {
            "category": category,
            "pre_conditions": pre_conditions,
            "steps": steps,
            "verification_methods": verification_methods,
        }

    def _default_preconditions(self, entry: TestCaseEntry, category: str) -> List[str]:
        pre_conditions = [
            f"导入 {entry.component_name} 所在模块 `{entry.file_path}`",
            "准备最小化依赖（配置、外部服务 Mock、数据库连接等）",
        ]
        if category in ("security", "integration"):
            pre_conditions.append("准备合法与非法输入样本，并开启详细日志")
        return pre_conditions

    def _default_steps(self, entry: TestCaseEntry, scenario: Any) -> List[str]:
        steps: List[str] = []
        examples = scenario.get("input_examples", []) if isinstance(scenario, dict) else getattr(scenario, "input_examples", None) or ["典型输入"]
        expected = scenario.get("expected_results", []) if isinstance(scenario, dict) else getattr(scenario, "expected_results", None) or ["输出符合摘要描述"]
        pair_len = max(len(examples), len(expected))
        for idx in range(pair_len):
            example = examples[idx] if idx < len(examples) else examples[-1]
            exp = expected[idx] if idx < len(expected) else expected[-1]
            steps.append(f"调用 {entry.component_name}，输入 {example}，断言 {exp}")
        if scenario.verification_methods:
            steps.append(f"使用 {scenario.verification_methods[0]} 进一步确认副作用")
        return steps

    # 注意：_build_composite_scenarios 方法已移除，因为新模型不再需要复合场景
    def _build_composite_scenarios(self, entries: Sequence[TestCaseEntry]) -> List[ScenarioCase]:
        composites: List[ScenarioCase] = []

        name_to_entry = {entry.component_name: entry for entry in entries}
        security_components = [
            "require_auth",
            "validate_token",
            "get_user",
            "filter_sensitive_data",
        ]
        related_entries = [name_to_entry[name] for name in security_components if name in name_to_entry]
        if related_entries:
            scenario_id = self._hash_id("composite:security_auth_flow")
            composites.append(
                ScenarioCase(
                    scenario_id=scenario_id,
                    title="安全验证与异常凭证",
                    testing_intent="验证鉴权流程对合法与非法凭证的处理，覆盖空 token/伪造 token/过期 token/权限越权以及敏感信息过滤",
                    involved_modules=[self._infer_module_name(entry.file_path) for entry in related_entries],
                    steps=[
                        "合法 token 调用 require_auth 保护的接口，应返回 200 并包含对应用户数据",
                        "空 token 请求应返回 401，日志记录空 token 访问来源",
                        "伪造 token 请求触发 validate_token False，并返回 401",
                        "普通用户访问管理员资源，应由 get_user 判定权限并返回 403",
                        "调用日志写入接口时，filter_sensitive_data 应将 token/password 等字段脱敏",
                    ],
                    related_atomic_case_ids=[entry.entry_id for entry in related_entries],
                )
            )

        return composites

    def _load_rule_config(self, rule_config_path: Optional[str]) -> Dict[str, Any]:
        config = self._default_rule_config()
        cfg_path = Path(rule_config_path).resolve() if rule_config_path else self.DEFAULT_RULE_CONFIG.resolve()

        if cfg_path.exists():
            try:
                with open(cfg_path, "r", encoding="utf-8") as fp:
                    data = yaml.safe_load(fp) or {}
                for key in ("domain_rules", "exception_keywords", "tag_rules"):
                    if key in data:
                        config[key] = data[key]
            except Exception as exc:  # noqa: BLE001
                logger.warning("加载测试规则配置失败，将使用默认配置。原因: %s", exc)
        else:
            logger.warning("未找到测试规则配置 %s，将使用默认配置。", cfg_path)

        return self._normalize_rule_config(config)

    def _default_rule_config(self) -> Dict[str, Any]:
        return {
            "domain_rules": [
                {
                    "title": "安全验证与异常凭证",
                    "category": "security",
                    "priority": "high",
                    "match": ["token", "jwt", "签名", "鉴权", "auth"],
                    "inputs": ["token=''", "token=None", "token=超长随机串", "token=伪造签名", "token=已过期 JWT"],
                    "expected": [
                        "非法 token 返回 False/401/403",
                        "合法 token 返回 True 并刷新会话",
                        "异常 token 触发安全日志/审计记录",
                    ],
                    "methods": ["单元测试模拟多种 token", "检查安全日志/告警"],
                },
                {
                    "title": "集成类异常（超时/依赖失败）",
                    "category": "integration",
                    "priority": "high",
                    "match": ["http", "request", "api", "external", "调用", "下游", "io"],
                    "inputs": ["下游返回500", "下游超时 >5s", "DNS 解析失败", "文件 I/O 阻塞", "网络抖动导致请求失败"],
                    "expected": [
                        "达到设定重试次数后触发降级/熔断",
                        "fallback 返回兜底响应并记录监控",
                        "未导致调用方阻塞或崩溃",
                    ],
                    "methods": ["使用 mock server 注入错误", "fault injection 模拟网络/IO 超时"],
                },
                {
                    "title": "高负载与批量压力",
                    "category": "performance",
                    "priority": "high",
                    "match": ["cache", "批量", "stream", "并发"],
                    "inputs": ["并发100+请求", "批量数据>1000条", "持续压测10分钟"],
                    "expected": [
                        "平均响应时间在 SLA 内",
                        "无资源泄漏或缓存击穿",
                        "触发限流时返回友好提示",
                    ],
                    "methods": ["压力测试工具(ab/locust)", "性能监控指标"],
                },
                {
                    "title": "缓存一致性验证",
                    "category": "functional",
                    "priority": "medium",
                    "match": ["cache", "lru", "memo"],
                    "inputs": ["反复 set 相同 key", "插入超过容量+1 的 key", "并发 get/set 操作"],
                    "expected": [
                        "命中缓存时不访问底层存储",
                        "淘汰策略符合 LRU/FIFO 设定",
                        "缓存刷新后底层数据与缓存一致",
                    ],
                    "methods": ["单元测试 + mock 底层存储", "并发测试工具"],
                },
                {
                    "title": "数据一致性与回滚",
                    "category": "data_integrity",
                    "priority": "high",
                    "match": ["db", "database", "sql", "事务"],
                    "inputs": ["事务中途故意抛出异常", "并发更新同一记录"],
                    "expected": [
                        "失败后事务完整回滚",
                        "无脏数据/重复写入",
                        "记录补偿或告警日志",
                    ],
                    "methods": ["数据库事务单元测试", "检查数据库状态"],
                },
                {
                    "title": "文件上传安全",
                    "category": "security",
                    "priority": "high",
                    "match": ["upload", "文件上传", "附件", "保存文件"],
                    "inputs": [
                        "文件名='../test.txt'",
                        "文件名='/etc/passwd'",
                        "超长文件名",
                        "重复文件名上传",
                        "上传可执行脚本(.exe/.sh)",
                    ],
                    "expected": [
                        "secure_filename 过滤非法字符",
                        "仅允许写入 uploads/ 目录",
                        "可执行/非法扩展名被拒绝",
                        "目录无权限时报错并记录日志",
                    ],
                    "methods": ["集成测试模拟上传", "检查文件系统及日志"],
                },
                {
                    "title": "数据泄露防护",
                    "category": "security",
                    "priority": "high",
                    "match": ["filter", "mask", "脱敏", "sensitive"],
                    "inputs": [
                        "数据包含 'Password','PassWord','TOKEN'",
                        "嵌套 dict/list 中包含敏感字段",
                        "日志 payload 包含 token/password",
                    ],
                    "expected": [
                        "所有变体均被脱敏为 ****",
                        "嵌套结构递归处理",
                        "日志/响应中无明文敏感信息",
                    ],
                    "methods": ["单元测试递归数据结构", "日志抓取检查脱敏"],
                },
            ],
            "exception_keywords": {
                "null_or_empty": ["空值", "null", "none", "empty", "blank"],
                "out_of_range": ["越界", "溢出", "overflow", "range", "limit"],
                "timeout": ["超时", "timeout", "延迟"],
                "dependency_failure": ["下游", "依赖", "外部", "request", "http", "调用失败"],
                "permission_breach": ["auth", "权限", "admin", "role", "token"],
                "file_injection": ["upload", "文件", "路径", "secure_filename"],
                "data_leakage": ["敏感", "sensitive", "log", "脱敏"],
            },
            "tag_rules": [
                {
                    "tag": "security",
                    "priority": "high",
                    "keywords": ["auth", "token", "sign", "encrypt", "security", "权限", "鉴权", "admin", "sensitive", "脱敏"],
                },
                {
                    "tag": "performance",
                    "priority": "high",
                    "keywords": ["cache", "批量", "stream", "并发", "性能"],
                },
                {
                    "tag": "data_integrity",
                    "priority": "high",
                    "keywords": ["db", "database", "sql", "事务", "transaction"],
                },
                {
                    "tag": "robustness",
                    "priority": "high",
                    "keywords": ["retry", "fallback", "异常", "error", "降级", "filter", "sanitize"],
                },
                {
                    "tag": "integration",
                    "priority": "high",
                    "keywords": ["http", "request", "socket", "external", "api", "调用", "下游"],
                },
                {
                    "tag": "io",
                    "priority": "medium",
                    "keywords": ["文件", "upload", "download", "读写"],
                },
            ],
        }

    def _normalize_rule_config(self, config: Dict[str, Any]) -> Dict[str, Any]:
        for rule in config.get("domain_rules", []):
            rule["category"] = rule.get("category", "functional").lower()
            rule["priority"] = rule.get("priority", "medium").lower()
            rule["scope"] = rule.get("scope", "atomic").lower()
            rule["match"] = [str(keyword).lower() for keyword in rule.get("match", [])]
        for rule in config.get("tag_rules", []):
            rule["tag"] = rule.get("tag", "functional").lower()
            rule["priority"] = rule.get("priority", "medium").lower()
            rule["keywords"] = [str(keyword).lower() for keyword in rule.get("keywords", [])]
        normalized_exception_keywords = {}
        for exc_type, keywords in config.get("exception_keywords", {}).items():
            normalized_exception_keywords[exc_type] = tuple(str(keyword).lower() for keyword in keywords)
        config["exception_keywords"] = normalized_exception_keywords
        return config

    def _generate_semantic_vectors(self, kb: TestCaseKnowledgeBase):
        """
        为知识库中的所有条目和场景生成语义向量
        
        Args:
            kb: 测试用例知识库对象
        """
        try:
            # 尝试从配置文件读取 embedding 配置
            embedding_config = self._load_embedding_config()
            if not embedding_config:
                logger.warning("未找到 embedding 配置，跳过向量生成")
                return
            
            # 导入 embedding 类
            from src.vector_store.custom_embeddings import CustomOpenAIEmbeddings
            
            # 初始化 embeddings
            embeddings = CustomOpenAIEmbeddings(
                base_url=embedding_config["base_url"],
                api_key=embedding_config["api_key"],
                model=embedding_config["model"]
            )
            
            # 收集所有需要生成向量的文本
            texts_to_embed: List[str] = []
            entry_indices: List[int] = []
            scenario_indices: List[int] = []
            
            # 为每个 entry 生成向量
            for idx, entry in enumerate(kb.entries):
                text = entry.content_for_embedding
                if text.strip():  # 只处理非空文本
                    texts_to_embed.append(text)
                    entry_indices.append(idx)
            
            # 为每个 scenario 生成向量
            for idx, scenario in enumerate(kb.business_scenarios):
                text = scenario.content_for_embedding
                if text.strip():  # 只处理非空文本
                    texts_to_embed.append(text)
                    scenario_indices.append(idx)
            
            if not texts_to_embed:
                logger.warning("没有需要生成向量的文本")
                return
            
            logger.info("开始生成语义向量，共 %d 个文本", len(texts_to_embed))
            
            # 批量生成向量（分批处理，避免一次性请求过多）
            batch_size = 100
            all_vectors: List[List[float]] = []
            
            for i in range(0, len(texts_to_embed), batch_size):
                batch_texts = texts_to_embed[i:i + batch_size]
                try:
                    batch_vectors = embeddings.embed_documents(batch_texts)
                    all_vectors.extend(batch_vectors)
                    logger.info("已生成 %d/%d 个向量", min(i + batch_size, len(texts_to_embed)), len(texts_to_embed))
                except Exception as e:
                    logger.error("生成向量批次失败 (索引 %d-%d): %s", i, min(i + batch_size, len(texts_to_embed)), e)
                    # 为失败的批次填充 None
                    all_vectors.extend([None] * len(batch_texts))
            
            # 将向量分配回对应的 entry 和 scenario
            vector_idx = 0
            
            # 分配 entry 向量
            for entry_idx in entry_indices:
                if vector_idx < len(all_vectors) and all_vectors[vector_idx] is not None:
                    kb.entries[entry_idx].semantic_vector = all_vectors[vector_idx]
                vector_idx += 1
            
            # 分配 scenario 向量
            for scenario_idx in scenario_indices:
                if vector_idx < len(all_vectors) and all_vectors[vector_idx] is not None:
                    kb.business_scenarios[scenario_idx].semantic_vector = all_vectors[vector_idx]
                vector_idx += 1
            
            # 更新 vector_db_meta
            kb.vector_db_meta.update({
                "provider": "openai",
                "model": embedding_config["model"],
                "dimension": len(all_vectors[0]) if all_vectors and all_vectors[0] else 1536,
                "last_indexed_at": datetime.now(timezone.utc).isoformat()
            })
            
            logger.info("语义向量生成完成")
            
        except ImportError as e:
            logger.warning("无法导入 embedding 模块，跳过向量生成: %s", e)
        except Exception as e:
            logger.error("生成语义向量时发生错误: %s", e, exc_info=True)
            raise
    
    def _load_embedding_config(self) -> Optional[Dict[str, str]]:
        """
        加载 embedding 配置
        
        优先级：
        1. config/testcase_vector_store.json 中的 embedding 配置
        2. 环境变量
        3. 返回 None（跳过向量生成）
        
        Returns:
            embedding 配置字典，包含 base_url, api_key, model，如果未找到则返回 None
        """
        # 尝试从配置文件读取
        config_path = Path("config/testcase_vector_store.json")
        if config_path.exists():
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    config = json.load(f)
                    embedding_config = config.get("embedding")
                    if embedding_config and embedding_config.get("base_url") and embedding_config.get("api_key"):
                        logger.info("从配置文件读取 embedding 配置")
                        return {
                            "base_url": embedding_config["base_url"],
                            "api_key": embedding_config["api_key"],
                            "model": embedding_config.get("model", "text-embedding-ada-002")
                        }
            except Exception as e:
                logger.warning("读取 embedding 配置文件失败: %s", e)
        
        # 尝试从环境变量读取
        import os
        base_url = os.getenv("EMBEDDING_BASE_URL")
        api_key = os.getenv("EMBEDDING_API_KEY") or os.getenv("OPENAI_API_KEY")
        model = os.getenv("EMBEDDING_MODEL", "text-embedding-ada-002")
        
        if base_url and api_key:
            logger.info("从环境变量读取 embedding 配置")
            return {
                "base_url": base_url,
                "api_key": api_key,
                "model": model
            }
        
        return None

    def _persist_kb(self, kb: TestCaseKnowledgeBase) -> Path:
        """
        持久化测试用例知识库到JSON文件
        
        Args:
            kb: 测试用例知识库对象
        
        Returns:
            保存的文件路径
        """
        try:
            # 使用模型中定义的时间字段；当前模型为 updated_at
            timestamp = kb.updated_at.strftime("%Y%m%d_%H%M%S")
            file_name = f"{kb.repo_identifier}_test_case_kb_{timestamp}.json"
            output_path = self.kb_output_dir / file_name
            
            logger.info("开始保存用例知识库到: %s", output_path)
            logger.info("知识库统计: %d 个entries, %d 个业务场景", 
                       len(kb.entries), len(kb.business_scenarios))
            
            # 确保输出目录存在
            output_path.parent.mkdir(parents=True, exist_ok=True)
            
            # 序列化知识库
            kb_dict = kb.model_dump(exclude_none=False, mode='json')
            
            # 保存为JSON文件
            with open(output_path, "w", encoding="utf-8") as fp:
                json.dump(kb_dict, fp, ensure_ascii=False, indent=2, default=str)
            
            # 验证文件是否成功保存
            if output_path.exists():
                file_size = output_path.stat().st_size
                logger.info("✅ 用例知识库已成功保存: %s (大小: %.2f MB)", 
                           output_path, file_size / 1024 / 1024)
                print(f"\n✅ 用例知识库已保存: {output_path}")
                print(f"   文件大小: {file_size / 1024 / 1024:.2f} MB")
                print(f"   Entries数量: {len(kb.entries)}")
                print(f"   业务场景数量: {len(kb.business_scenarios)}")
            else:
                logger.error("❌ 文件保存失败: %s 不存在", output_path)
                raise RuntimeError(f"用例知识库文件保存失败: {output_path}")
            
            return output_path
            
        except Exception as e:
            logger.error("保存用例知识库时发生错误: %s", e, exc_info=True)
            print(f"\n❌ 保存用例知识库失败: {e}")
            raise


def generate_test_case_knowledge_base(
    repo_source: str,
    *,
    branch: Optional[str] = None,
    keep_clone: bool = False,
    regenerate_summaries: bool = True,
    summary_root: Optional[str] = None,
    kb_output_dir: Optional[str] = None,
    rule_config_path: Optional[str] = None,
    pr_analysis_dir: Optional[str] = None,
) -> Path:
    """
    便捷函数：根据仓库链接生成测试用例知识库。

    你可以在这里填入自己的仓库链接，例如：

    ```python
    generate_test_case_knowledge_base("https://github.com/owner/project")
    ```
    
    Args:
        repo_source: 仓库路径或GitHub链接
        branch: 分支名（可选）
        keep_clone: 是否保留克隆的仓库
        regenerate_summaries: 是否重新生成摘要（False表示复用已有摘要）
        summary_root: 摘要存储根目录
        kb_output_dir: 知识库输出目录
        rule_config_path: 规则配置文件路径
        pr_analysis_dir: PR分析结果目录（如果提供，会复用其中的调用链和AST分析结果）
    """

    generator = TestCaseKnowledgeBaseGenerator(
        summary_root=summary_root,
        kb_output_dir=kb_output_dir,
        rule_config_path=rule_config_path,
    )
    return generator.generate(
        repo_source=repo_source,
        branch=branch,
        keep_clone=keep_clone,
        regenerate_summaries=regenerate_summaries,
        pr_analysis_dir=pr_analysis_dir,
    )


