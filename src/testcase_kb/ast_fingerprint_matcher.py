"""
基于AST指纹的精准匹配器
实现代码变更与测试用例的精准联动
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .ast_analyzer import ASTAnalyzer, CodeBlockInfo
from .models import (
    TestCaseKnowledgeBase,
    TestCaseEntry,
    ScenarioCase,
)

logger = logging.getLogger(__name__)


class ASTFingerprintMatcher:
    """
    基于AST指纹的精准匹配器
    
    核心功能：
    1. 从代码变更中提取函数/代码块并计算AST指纹
    2. 在知识库中通过AST指纹索引精准匹配用例
    3. 返回匹配的方法用例、场景用例、异常用例、链路用例
    """

    def __init__(
        self,
        kb_path: Optional[Path] = None,
        vector_store_path: Optional[Path] = None,
        embedding_config: Optional[Dict[str, Any]] = None,
    ):
        """
        初始化匹配器
        
        Args:
            kb_path: 测试用例知识库JSON文件路径（优先使用）
            vector_store_path: 向量库路径（如果未提供kb_path，则从向量库加载）
            embedding_config: embedding配置（从向量库加载时需要）
        """
        self.kb_path = Path(kb_path) if kb_path else None
        self.vector_store_path = Path(vector_store_path) if vector_store_path else None
        self.embedding_config = embedding_config
        self.kb: Optional[TestCaseKnowledgeBase] = None
        self.ast_analyzer: Optional[ASTAnalyzer] = None
        
        # 加载知识库（优先从JSON，如果没有则从向量库）
        if self.kb_path and self.kb_path.exists():
            self._load_knowledge_base()
        elif self.vector_store_path and self.vector_store_path.exists():
            logger.info("未提供JSON知识库，尝试从向量库加载...")
            self._load_from_vector_store()
        else:
            raise ValueError("必须提供kb_path或vector_store_path之一")
        
        # 构建索引：AST指纹 -> Entry/Block/Scenario/Exception/Chain
        self._build_indexes()

    def _load_knowledge_base(self):
        """加载测试用例知识库（从JSON文件）"""
        try:
            with open(self.kb_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                self.kb = TestCaseKnowledgeBase(**data)
                logger.info("知识库加载成功: %d 个条目", len(self.kb.entries))
        except Exception as e:
            logger.error("加载知识库失败: %s", e)
            raise
    
    def _load_from_vector_store(self):
        """
        从向量库加载知识库信息（部分功能）
        
        注意：向量库只包含Entry的基本信息，不包含scenarios、exceptions、chains的完整关联关系
        """
        try:
            from langchain_core.documents import Document
            
            # 加载向量库
            if self.embedding_config:
                from ..vector_store.custom_embeddings import CustomOpenAIEmbeddings
                try:
                    from langchain_chroma import Chroma
                except ImportError:
                    from langchain_community.vectorstores import Chroma
                
                embeddings = CustomOpenAIEmbeddings(
                    base_url=self.embedding_config.get("base_url"),
                    api_key=self.embedding_config.get("api_key"),
                    model=self.embedding_config.get("model", "text-embedding-ada-002"),
                )
                vectorstore = Chroma(
                    persist_directory=str(self.vector_store_path),
                    embedding_function=embeddings
                )
            else:
                from ..vector_store.summary_to_vector import SummaryToVectorStore
                vector_store = SummaryToVectorStore(
                    vector_store_path=str(self.vector_store_path),
                )
                vector_store.load_vector_store()
                vectorstore = vector_store.vectorstore
            
            # 从向量库获取所有文档
            # 注意：Chroma可能不支持直接获取所有文档，这里使用一个通用查询
            # 实际使用时，建议还是使用JSON知识库
            logger.warning("从向量库加载知识库功能有限，建议使用JSON知识库文件")
            logger.warning("向量库主要用于语义搜索，AST指纹匹配建议使用JSON知识库")
            
            # 创建一个最小化的知识库对象（仅用于基本匹配）
            # 这里需要从向量库metadata中提取信息
            # 但为了完整功能，建议使用JSON知识库
            
        except Exception as e:
            logger.error("从向量库加载失败: %s", e)
            raise ValueError("从向量库加载知识库失败，请使用JSON知识库文件")

    def _build_indexes(self):
        """构建AST指纹索引"""
        # Entry索引：ast_fingerprint -> TestCaseEntry
        self.entry_fingerprint_index: Dict[str, TestCaseEntry] = {}
        # Block索引：ast_fingerprint -> CodeBlockInfo (使用 CodeBlockInfo 替代 CodeBlock)
        self.block_fingerprint_index: Dict[str, Any] = {}
        # Block -> Entry 映射（代码块级别追踪所属原子条目）
        self.block_entry_map: Dict[str, str] = {}
        # Entry -> Scenarios (业务场景层)映射
        self.entry_business_scenarios_map: Dict[str, List[ScenarioCase]] = {}
        # 兼容性：为不存在的字段创建空字典
        self.block_scenarios_map: Dict[str, List[Any]] = {}
        self.entry_exceptions_map: Dict[str, List[Any]] = {}
        self.entry_chains_map: Dict[str, List[Any]] = {}
        
        # 构建Entry索引（简化版本，只使用实际存在的字段）
        for entry in self.kb.entries:
            # 如果 entry 有 ast_fingerprint 字段，则使用它
            ast_fingerprint = getattr(entry, "ast_fingerprint", None)
            if ast_fingerprint:
                self.entry_fingerprint_index[ast_fingerprint] = entry
            
            # 如果 entry 有 code_blocks 字段，则处理代码块
            code_blocks = getattr(entry, "code_blocks", [])
            for block in code_blocks:
                block_fingerprint = getattr(block, "ast_fingerprint", None)
                if block_fingerprint:
                    self.block_fingerprint_index[block_fingerprint] = block
                    block_id = getattr(block, "block_id", None)
                    if block_id:
                        self.block_entry_map[block_id] = entry.entry_id
        
        # 构建业务场景层索引（通过related_atomic_case_ids）
        business_scenarios = getattr(self.kb, "business_scenarios", [])
        for scenario in business_scenarios:
            related_ids = getattr(scenario, "related_atomic_case_ids", [])
            for entry_id in related_ids:
                if entry_id not in self.entry_business_scenarios_map:
                    self.entry_business_scenarios_map[entry_id] = []
                self.entry_business_scenarios_map[entry_id].append(scenario)
        
        logger.info("索引构建完成: %d 个Entry指纹, %d 个Block指纹", 
                   len(self.entry_fingerprint_index), len(self.block_fingerprint_index))

    def match_by_changed_files(
        self,
        changed_files: List[Path],
        repo_root: Path,
    ) -> Dict[str, Any]:
        """
        通过变更文件匹配用例
        
        Args:
            changed_files: 变更的文件路径列表
            repo_root: 代码库根路径
        
        Returns:
            匹配结果字典
        """
        if not self.ast_analyzer:
            self.ast_analyzer = ASTAnalyzer(repo_root=repo_root)
        
        # 分析变更文件，提取AST节点和代码块
        matched_entries: Set[str] = set()
        matched_blocks: Set[str] = set()
        
        for changed_file in changed_files:
            if not changed_file.exists():
                continue
            
            # 分析文件
            nodes, blocks = self.ast_analyzer.analyze_file(changed_file)
            
            # 匹配Entry
            for node in nodes:
                if node.ast_fingerprint in self.entry_fingerprint_index:
                    entry = self.entry_fingerprint_index[node.ast_fingerprint]
                    matched_entries.add(entry.entry_id)
                    logger.info("匹配到Entry: %s (%s)", entry.component_name, entry.entry_id)
            
            # 匹配代码块
            for block_info in blocks:
                block_fingerprint = getattr(block_info, "ast_fingerprint", None)
                if block_fingerprint and block_fingerprint in self.block_fingerprint_index:
                    block = self.block_fingerprint_index[block_fingerprint]
                    block_id = getattr(block, "block_id", None)
                    if block_id:
                        matched_blocks.add(block_id)
                    # 找到代码块所属的Entry
                    for entry in self.kb.entries:
                        code_blocks = getattr(entry, "code_blocks", [])
                        if any(getattr(b, "block_id", None) == getattr(block, "block_id", None) for b in code_blocks):
                            matched_entries.add(entry.entry_id)
                            break
        
        return self._build_match_result(matched_entries, matched_blocks)

    def match_by_function_names(
        self,
        function_list: List[Dict[str, Any]],
        repo_root: Path,
    ) -> Dict[str, Any]:
        """
        通过函数名列表匹配用例（支持改名匹配）
        
        Args:
            function_list: 函数信息列表，格式: [{"file": "path/to/file.py", "function": "func_name", "line": 10}]
            repo_root: 代码库根路径
        
        Returns:
            匹配结果字典
        """
        if not self.ast_analyzer:
            self.ast_analyzer = ASTAnalyzer(repo_root=repo_root)
        
        matched_entries: Set[str] = set()
        matched_blocks: Set[str] = set()
        
        # 按文件分组
        files_map: Dict[str, List[Dict[str, Any]]] = {}
        for func_info in function_list:
            file_path = func_info.get("file", "")
            if file_path:
                # 标准化路径（处理相对路径和绝对路径）
                if Path(file_path).is_absolute():
                    # 如果是绝对路径，尝试转换为相对路径
                    try:
                        file_path = str(Path(file_path).relative_to(repo_root))
                    except ValueError:
                        # 如果无法转换为相对路径，保持原样
                        pass
                
                if file_path not in files_map:
                    files_map[file_path] = []
                files_map[file_path].append(func_info)
        
        # 分析每个文件并匹配
        for file_path, func_list in files_map.items():
            # 尝试多种路径组合
            possible_paths = [
                repo_root / file_path,
                Path(file_path),  # 可能是绝对路径
            ]
            
            full_path = None
            for path in possible_paths:
                if path.exists():
                    full_path = path
                    break
            
            if not full_path:
                # 文件不存在时，只使用函数名匹配（不进行 AST 分析）
                # 这对于 PR 分析场景是正常的，因为文件可能不在本地
                logger.debug("文件不存在，仅使用函数名匹配: %s", file_path)
                # 直接通过函数名匹配，跳过 AST 分析
                for func_info in func_list:
                    func_name = func_info.get("function", "")
                    # 通过函数名直接匹配知识库中的用例
                    for entry in self.kb.entries:
                        alias_names = getattr(entry, "alias_names", [])
                        entry_path = getattr(entry, "file_path", "") or ""
                        entry_basename = Path(entry_path).name if entry_path else ""
                        file_basename = Path(file_path).name if file_path else ""
                        if (entry.component_name == func_name or 
                            func_name in alias_names or
                            entry.component_name.endswith(f".{func_name}") or
                            entry.component_name.split(".")[-1] == func_name):
                            # 检查文件路径是否匹配（放宽匹配规则，兼容不同根路径）
                            path_match = False
                            if file_path and entry_path:
                                path_match = (
                                    file_path in entry_path or
                                    entry_path in file_path or
                                    file_basename == entry_basename
                                )
                            else:
                                path_match = True  # 没有路径信息时，仅按函数名匹配
                            
                            if path_match:
                                matched_entries.add(entry.entry_id)
                                logger.debug("通过函数名和文件路径匹配到Entry: %s -> %s (%s)", func_name, entry.component_name, entry_path)
                continue
            
            # 分析文件
            nodes, blocks = self.ast_analyzer.analyze_file(full_path)
            
            # 匹配函数
            for func_info in func_list:
                func_name = func_info.get("function", "")
                
                # 方法1：通过函数名匹配（支持改名）
                for node in nodes:
                    if node.name == func_name or func_name in node.name:
                        if node.ast_fingerprint in self.entry_fingerprint_index:
                            entry = self.entry_fingerprint_index[node.ast_fingerprint]
                            matched_entries.add(entry.entry_id)
                            logger.info("通过函数名匹配到Entry: %s -> %s", func_name, entry.component_name)
                        # 也检查别名
                        for entry in self.kb.entries:
                            alias_names = getattr(entry, "alias_names", [])
                            if (entry.component_name == func_name or 
                                func_name in alias_names or
                                entry.component_name.endswith(f".{func_name}")):
                                entry_fingerprint = getattr(entry, "ast_fingerprint", None)
                                node_fingerprint = getattr(node, "ast_fingerprint", None)
                                if entry_fingerprint and node_fingerprint and entry_fingerprint == node_fingerprint:
                                    matched_entries.add(entry.entry_id)
                                    break
        
        return self._build_match_result(matched_entries, matched_blocks)

    def match_by_call_chains_data(
        self,
        call_chains_data: Dict[str, Any],
        repo_root: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """
        通过调用链数据匹配用例（优化版：优先使用函数名直接匹配，无需读取文件）
        
        Args:
            call_chains_data: 调用链分析结果（包含write_list_with_chains和read_list_with_chains）
            repo_root: 代码库根路径（可选，如果提供则尝试读取文件进行AST匹配）
        
        Returns:
            匹配结果字典
        """
        matched_entries: Set[str] = set()
        matched_blocks: Set[str] = set()
        
        # 从write_list中提取函数
        write_list = call_chains_data.get("write_list_with_chains", [])
        read_list = call_chains_data.get("read_list_with_chains", [])
        
        logger.info("开始匹配，write_list文件数: %d, read_list文件数: %d", len(write_list), len(read_list))
        
        # 方法1：直接通过函数名和文件路径匹配（无需读取文件）
        for file_info in write_list + read_list:
            file_path = file_info.get("file", "")  # 例如: "src/api.py"
            
            # 标准化文件路径（处理相对路径和绝对路径）
            normalized_file_path = self._normalize_file_path(file_path, repo_root)
            
            for func_info in file_info.get("modified_functions", []) + file_info.get("affected_functions", []):
                func_name = func_info.get("function", "")
                func_id = func_info.get("function_id", "")
                
                # 在知识库中查找匹配的Entry
                matched = self._match_entry_by_name_and_path(func_name, normalized_file_path, file_path)
                if matched:
                    matched_entries.update(matched)
                    logger.info("直接匹配到Entry: %s (%s) -> %d 个匹配", func_name, file_path, len(matched))
        
        # 方法2：如果提供了repo_root，尝试通过AST指纹精确匹配（可选）
        if repo_root and repo_root.exists():
            logger.info("尝试通过AST指纹精确匹配...")
            function_list = []
            for file_info in write_list + read_list:
                file_path = file_info.get("file", "")
                for func_info in file_info.get("modified_functions", []) + file_info.get("affected_functions", []):
                    function_list.append({
                        "file": file_path,
                        "function": func_info.get("function", ""),
                        "line": func_info.get("line", 0),
                    })
            
            # 使用AST匹配（会读取文件）
            ast_matched = self.match_by_function_names(function_list, repo_root)
            ast_matched_ids = set(ast_matched.get("summary", {}).get("matched_entry_ids", []))
            matched_entries.update(ast_matched_ids)
            if ast_matched_ids:
                logger.info("AST指纹匹配到 %d 个Entry", len(ast_matched_ids))
        
        return self._build_match_result(matched_entries, matched_blocks)
    
    def _normalize_file_path(self, file_path: str, repo_root: Optional[Path]) -> str:
        """
        标准化文件路径，尝试匹配知识库中的路径格式
        
        Args:
            file_path: 原始文件路径（可能是相对路径或绝对路径）
            repo_root: 代码库根路径
        
        Returns:
            标准化后的路径（用于匹配）
        """
        # 如果知识库中有repo_root信息，使用它来标准化
        if hasattr(self.kb, 'repo_root') and self.kb.repo_root:
            kb_repo_root = Path(self.kb.repo_root)
            
            # 如果file_path是相对路径，尝试转换为绝对路径
            if not Path(file_path).is_absolute():
                if repo_root:
                    abs_path = (repo_root / file_path).resolve()
                else:
                    abs_path = (kb_repo_root / file_path).resolve()
                
                # 检查是否在知识库的repo_root下
                try:
                    rel_path = abs_path.relative_to(kb_repo_root)
                    return str(abs_path)  # 返回绝对路径用于匹配
                except ValueError:
                    pass
            
            # 如果file_path已经是绝对路径
            if Path(file_path).is_absolute():
                return file_path
        
        # 如果无法标准化，返回原路径
        return file_path
    
    def _match_entry_by_name_and_path(
        self,
        func_name: str,
        normalized_file_path: str,
        original_file_path: str,
    ) -> Set[str]:
        """
        通过函数名和文件路径直接匹配Entry（无需读取文件）
        改进版：增强匹配逻辑，提高匹配准确率
        
        Args:
            func_name: 函数名
            normalized_file_path: 标准化后的文件路径
            original_file_path: 原始文件路径
        
        Returns:
            匹配的Entry ID集合
        """
        matched_ids: Set[str] = set()
        
        # 构建匹配路径列表（尝试多种格式）
        match_paths = [
            normalized_file_path,
            original_file_path,
        ]
        
        # 如果normalized_file_path是绝对路径，也尝试相对路径
        if Path(normalized_file_path).is_absolute():
            if hasattr(self.kb, 'repo_root') and self.kb.repo_root:
                try:
                    rel_path = Path(normalized_file_path).relative_to(Path(self.kb.repo_root))
                    match_paths.append(str(rel_path))
                    # 也尝试去掉repo_root前缀
                    if str(normalized_file_path).startswith(str(self.kb.repo_root)):
                        match_paths.append(str(normalized_file_path)[len(str(self.kb.repo_root)):].lstrip('/'))
                except ValueError:
                    pass
        
        # 提取函数名的不同变体（用于更灵活的匹配）
        func_name_variants = [
            func_name,
            func_name.lower(),
            func_name.replace("_", ""),
            func_name.replace("_", "-"),
        ]
        
        # 在知识库中查找匹配的Entry
        for entry in self.kb.entries:
            entry_file_path = entry.file_path
            entry_component_name = entry.component_name
            
            # 改进的函数名匹配逻辑
            name_matched = False
            
            # 精确匹配
            if entry_component_name == func_name:
                name_matched = True
            # 后缀匹配（支持类方法）
            elif entry_component_name.endswith(f".{func_name}"):
                name_matched = True
            # 别名匹配
            elif func_name in getattr(entry, "alias_names", []):
                name_matched = True
            # 最后一段匹配（支持嵌套类/模块）
            elif entry_component_name.split(".")[-1] == func_name:
                name_matched = True
            # 变体匹配（忽略大小写、下划线等）
            else:
                entry_name_lower = entry_component_name.lower()
                entry_name_last = entry_component_name.split(".")[-1].lower()
                for variant in func_name_variants:
                    variant_lower = variant.lower()
                    if (variant_lower == entry_name_lower or 
                        variant_lower == entry_name_last or
                        variant_lower in entry_name_lower or
                        entry_name_last in variant_lower):
                        name_matched = True
                        break
            
            if not name_matched:
                continue
            
            # 改进的文件路径匹配逻辑
            path_matched = False
            entry_path_normalized = entry_file_path.replace("\\", "/")
            
            for match_path in match_paths:
                if not match_path:
                    continue
                match_path_normalized = match_path.replace("\\", "/")
                
                # 精确匹配
                if entry_path_normalized == match_path_normalized:
                    path_matched = True
                    break
                # 后缀匹配
                elif entry_path_normalized.endswith(match_path_normalized):
                    path_matched = True
                    break
                # 包含匹配
                elif match_path_normalized in entry_path_normalized:
                    path_matched = True
                    break
                # 文件名匹配（放宽匹配规则）
                elif Path(entry_path_normalized).name == Path(match_path_normalized).name:
                    path_matched = True
                    break
                # 路径片段匹配（支持部分路径匹配）
                elif any(segment in entry_path_normalized for segment in match_path_normalized.split("/") if segment):
                    # 进一步验证：检查关键路径片段
                    match_segments = [s for s in match_path_normalized.split("/") if s]
                    entry_segments = [s for s in entry_path_normalized.split("/") if s]
                    if len(match_segments) >= 2:  # 至少两个片段才认为是有效匹配
                        # 检查最后两个片段是否匹配
                        if (match_segments[-1] in entry_segments and 
                            match_segments[-2] in entry_segments):
                            path_matched = True
                            break
            
            if path_matched:
                matched_ids.add(entry.entry_id)
                logger.debug("匹配到Entry: %s (%s) -> %s (%s)", 
                           func_name, original_file_path, entry.component_name, entry.file_path)
        
        return matched_ids
    
    def match_by_semantic_similarity(
        self,
        query_text: str,
        func_name: Optional[str] = None,
        file_path: Optional[str] = None,
        top_k: int = 5,
        similarity_threshold: float = 0.7,
    ) -> List[Dict[str, Any]]:
        """
        通过语义相似度匹配测试用例
        
        Args:
            query_text: 查询文本（功能描述、变更摘要等）
            func_name: 函数名（可选，用于过滤）
            file_path: 文件路径（可选，用于过滤）
            top_k: 返回前k个最相似的结果
            similarity_threshold: 相似度阈值（0-1）
        
        Returns:
            匹配的测试用例列表，包含相似度分数
        """
        if not hasattr(self.kb, 'entries') or not self.kb.entries:
            return []
        
        # 如果知识库中有向量，使用向量相似度
        # 否则使用基于文本的简单相似度
        matched_cases = []
        
        # 构建查询文本（包含函数名和文件路径信息）
        enhanced_query = query_text
        if func_name:
            enhanced_query = f"{func_name}: {enhanced_query}"
        if file_path:
            enhanced_query = f"{file_path} {enhanced_query}"
        
        # 计算每个Entry的相似度
        for entry in self.kb.entries:
            # 如果指定了函数名或文件路径，先进行过滤
            if func_name:
                entry_name = entry.component_name.split(".")[-1]
                if func_name.lower() not in entry.component_name.lower() and entry_name.lower() != func_name.lower():
                    continue
            
            if file_path:
                entry_path_normalized = entry.file_path.replace("\\", "/")
                file_path_normalized = file_path.replace("\\", "/")
                if (file_path_normalized not in entry_path_normalized and 
                    Path(entry_path_normalized).name != Path(file_path_normalized).name):
                    continue
            
            # 计算相似度（使用content_for_embedding字段）
            similarity = self._calculate_text_similarity(
                query_text=enhanced_query,
                entry_text=entry.content_for_embedding,
            )
            
            if similarity >= similarity_threshold:
                matched_cases.append({
                    "entry_id": entry.entry_id,
                    "component_name": entry.component_name,
                    "file_path": entry.file_path,
                    "summary": entry.summary,
                    "description": entry.description,
                    "testing_intent": entry.testing_intent,
                    "test_steps": entry.test_steps,
                    "expected_results": entry.expected_results,
                    "pre_conditions": entry.pre_conditions,
                    "similarity_score": similarity,
                })
        
        # 按相似度排序并返回top_k
        matched_cases.sort(key=lambda x: x["similarity_score"], reverse=True)
        return matched_cases[:top_k]
    
    def _calculate_text_similarity(self, query_text: str, entry_text: str) -> float:
        """
        计算文本相似度（简单的基于关键词的相似度）
        如果知识库中有向量，应该使用向量相似度
        
        Args:
            query_text: 查询文本
            entry_text: Entry文本
        
        Returns:
            相似度分数（0-1）
        """
        # 简单的基于关键词的相似度计算
        query_words = set(query_text.lower().split())
        entry_words = set(entry_text.lower().split())
        
        if not query_words or not entry_words:
            return 0.0
        
        # Jaccard相似度
        intersection = len(query_words & entry_words)
        union = len(query_words | entry_words)
        
        if union == 0:
            return 0.0
        
        jaccard_similarity = intersection / union
        
        # 如果查询文本是entry_text的子串，增加相似度
        if query_text.lower() in entry_text.lower():
            jaccard_similarity = min(1.0, jaccard_similarity + 0.2)
        
        return jaccard_similarity

    def _build_match_result(
        self,
        matched_entry_ids: Set[str],
        matched_block_ids: Set[str],
    ) -> Dict[str, Any]:
        """
        构建匹配结果
        
        Args:
            matched_entry_ids: 匹配的Entry ID集合
            matched_block_ids: 匹配的代码块ID集合
        
        Returns:
            匹配结果字典
        """
        # 1. 方法级用例（原子层）——同时标注命中的代码块
        method_cases = []
        for entry_id in matched_entry_ids:
            entry = next((e for e in self.kb.entries if e.entry_id == entry_id), None)
            if entry:
                code_blocks = getattr(entry, "code_blocks", [])
                entry_block_ids = {getattr(b, "block_id", "") for b in code_blocks if getattr(b, "block_id", None)}
                hit_block_ids = list(entry_block_ids & matched_block_ids)
                method_cases.append({
                    "entry_id": entry.entry_id,
                    "component_name": entry.component_name,
                    "component_type": entry.component_type,
                    "file_path": entry.file_path,
                    "signature": entry.signature,
                    "summary": entry.summary,
                    "risk_tags": getattr(entry, "risk_tags", []),
                    "ast_fingerprint": getattr(entry, "ast_fingerprint", ""),
                    "stable_location": getattr(entry, "stable_location", ""),
                    "matched_block_ids": hit_block_ids,
                    "atomic_scenarios": [
                        {
                            "title": getattr(s, "title", ""),
                            "description": getattr(s, "description", ""),
                            "category": getattr(s, "category", ""),
                            "priority": getattr(s, "priority", ""),
                            "related_code_block_ids": getattr(s, "related_code_block_ids", []),
                        }
                        for s in getattr(entry, "atomic_scenarios", [])
                    ],
                    "code_blocks": [
                        {
                            "block_id": getattr(b, "block_id", ""),
                            "logic_type": getattr(b, "logic_type", ""),
                            "description": getattr(b, "description", ""),
                            "ast_fingerprint": getattr(b, "ast_fingerprint", ""),
                            "start_line": getattr(b, "start_line", 0),
                            "end_line": getattr(b, "end_line", 0),
                            "stable_location": getattr(b, "stable_location", ""),
                            "risk_tags": getattr(b, "risk_tags", []),
                            "covered_lines": getattr(b, "covered_lines", []),
                            "semantic_features": getattr(b, "semantic_features", []),
                            "raw_code": getattr(b, "raw_code", ""),
                        }
                        for b in getattr(entry, "code_blocks", [])
                    ],
                })
        
        # 2. 场景级用例（业务场景层）——以命中的代码块为核心进行反向关联
        scenario_cases = []
        scenario_ids_seen = set()

        # 2.1 通过代码块ID反向查找业务场景（如果 block_scenarios_map 存在）
        for block_id in matched_block_ids:
            for scenario in self.block_scenarios_map.get(block_id, []):
                scenario_id = getattr(scenario, "scenario_id", None)
                if not scenario_id or scenario_id in scenario_ids_seen:
                    continue
                scenario_ids_seen.add(scenario_id)
                scenario_cases.append({
                    "scenario_id": scenario_id,
                    "title": getattr(scenario, "title", ""),
                    "description": getattr(scenario, "description", ""),
                    "category": getattr(scenario, "category", ""),
                    "priority": getattr(scenario, "priority", ""),
                    "related_atomic_case_ids": getattr(scenario, "related_atomic_case_ids", []),
                    "pre_conditions": getattr(scenario, "pre_conditions", []),
                    "steps": getattr(scenario, "steps", []),
                    "expected_results": getattr(scenario, "expected_results", []),
                    "verification_methods": getattr(scenario, "verification_methods", []),
                    "semantic_features": getattr(scenario, "semantic_features", []),
                    "related_code_block_ids": getattr(scenario, "related_code_block_ids", []),
                })

        # 2.2 补充：对于已命中的 Entry，其业务场景也纳入（兼容旧用例），但带上是否有命中块
        for entry_id in matched_entry_ids:
            for scenario in self.entry_business_scenarios_map.get(entry_id, []):
                scenario_id = getattr(scenario, "scenario_id", None)
                if not scenario_id or scenario_id in scenario_ids_seen:
                    continue
                scenario_ids_seen.add(scenario_id)
                scenario_cases.append({
                    "scenario_id": scenario_id,
                    "title": getattr(scenario, "title", ""),
                    "description": getattr(scenario, "description", ""),
                    "category": getattr(scenario, "category", ""),
                    "priority": getattr(scenario, "priority", ""),
                    "related_atomic_case_ids": getattr(scenario, "related_atomic_case_ids", []),
                    "pre_conditions": getattr(scenario, "pre_conditions", []),
                    "steps": getattr(scenario, "steps", []),
                    "expected_results": getattr(scenario, "expected_results", []),
                    "verification_methods": getattr(scenario, "verification_methods", []),
                    "semantic_features": getattr(scenario, "semantic_features", []),
                    "related_code_block_ids": getattr(scenario, "related_code_block_ids", []),
                })
        
        # 3. 异常级用例（如果存在）
        exception_cases = []
        exception_ids_seen = set()
        for entry_id in matched_entry_ids:
            exceptions = self.entry_exceptions_map.get(entry_id, [])
            for exception in exceptions:
                exception_id = getattr(exception, "exception_id", None)
                if not exception_id or exception_id in exception_ids_seen:
                    continue
                exception_ids_seen.add(exception_id)
                exception_cases.append({
                    "exception_id": exception_id,
                    "exception_type": getattr(exception, "exception_type", ""),
                    "severity": getattr(exception, "severity", ""),
                    "trigger_conditions": getattr(exception, "trigger_conditions", []),
                    "expected_results": getattr(exception, "expected_results", []),
                    "related_atomic_case_ids": getattr(exception, "related_atomic_case_ids", []),
                    "related_code_block_ids": getattr(exception, "related_code_block_ids", []),
                    "detection_methods": getattr(exception, "detection_methods", []),
                    "recovery_strategy": getattr(exception, "recovery_strategy", ""),
                    "semantic_features": getattr(exception, "semantic_features", []),
                })
        
        # 4. 链路级用例（跨模块链路层，如果存在）
        chain_cases = []
        chain_ids_seen = set()
        for entry_id in matched_entry_ids:
            chains = self.entry_chains_map.get(entry_id, [])
            for chain in chains:
                chain_id = getattr(chain, "chain_id", None)
                if not chain_id or chain_id in chain_ids_seen:
                    continue
                chain_ids_seen.add(chain_id)
                chain_cases.append({
                    "chain_id": chain_id,
                    "title": getattr(chain, "title", ""),
                    "modules_involved": getattr(chain, "modules_involved", []),
                    "related_scenario_ids": getattr(chain, "related_scenario_ids", []),
                    "related_atomic_case_ids": getattr(chain, "related_atomic_case_ids", []),
                    "validation_points": getattr(chain, "validation_points", []),
                    "chain_flow": getattr(chain, "chain_flow", []),
                    "validation_methods": getattr(chain, "validation_methods", []),
                    "risk_level": getattr(chain, "risk_level", ""),
                    "semantic_features": getattr(chain, "semantic_features", []),
                })
        
        return {
            "summary": {
                "matched_method_cases": len(method_cases),
                "matched_scenario_cases": len(scenario_cases),
                "matched_exception_cases": len(exception_cases),
                "matched_chain_cases": len(chain_cases),
                "matched_entry_ids": list(matched_entry_ids),
                "matched_block_ids": list(matched_block_ids),
            },
            "method_level": method_cases,
            "scenario_level": scenario_cases,
            "exception_level": exception_cases,
            "chain_level": chain_cases,
        }

