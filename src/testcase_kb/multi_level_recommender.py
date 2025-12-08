"""
多层次测试用例推荐器
支持函数级、API接口级、业务场景级、跨模块链路级的推荐
"""

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from langchain_core.documents import Document

from .models import (
    TestCaseKnowledgeBase,
    TestCaseEntry,
    ScenarioCase,
    CrossModuleChain,
)
from ..vector_store.summary_to_vector import SummaryToVectorStore

logger = logging.getLogger(__name__)


class MultiLevelTestCaseRecommender:
    """
    多层次测试用例推荐器
    
    支持：
    1. 函数级别推荐（原子用例）
    2. API接口级别推荐（基于api_paths）
    3. 业务场景级别推荐（business_scenarios）
    4. 跨模块链路级别推荐（cross_module_chains）
    """

    def __init__(
        self,
        kb_path: Optional[Path] = None,
        vector_store_path: Optional[Path] = None,
        embedding_config: Optional[Dict[str, Any]] = None,
    ):
        """
        初始化多层次推荐器

        Args:
            kb_path: 测试用例知识库JSON文件路径
            vector_store_path: 向量库路径
            embedding_config: embedding配置
        """
        self.kb_path = Path(kb_path) if kb_path else None
        self.kb: Optional[TestCaseKnowledgeBase] = None
        self.vector_store_path = Path(vector_store_path) if vector_store_path else None
        self.vector_store: Optional[Any] = None
        self.embedding_config = embedding_config

        # 加载知识库
        if self.kb_path and self.kb_path.exists():
            self._load_knowledge_base()

    def _load_knowledge_base(self):
        """加载测试用例知识库"""
        try:
            with open(self.kb_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                self.kb = TestCaseKnowledgeBase(**data)
                logger.info("知识库加载成功: %d 个条目", len(self.kb.entries))
        except Exception as e:
            logger.error("加载知识库失败: %s", e)
            raise

    def load_vector_store(self):
        """加载向量库"""
        if not self.vector_store_path:
            self.vector_store_path = Path("./chroma_db_testcase")

        if not self.vector_store_path.exists():
            raise ValueError(f"向量库不存在: {self.vector_store_path}")

        # 如果提供了自定义 embedding 配置，使用 CustomOpenAIEmbeddings
        if self.embedding_config:
            from ..vector_store.custom_embeddings import CustomOpenAIEmbeddings
            try:
                from langchain_chroma import Chroma
            except ImportError:
                from langchain_community.vectorstores import Chroma

            logger.info("使用自定义 OpenAI Embeddings 加载向量库")
            embeddings = CustomOpenAIEmbeddings(
                base_url=self.embedding_config.get("base_url"),
                api_key=self.embedding_config.get("api_key"),
                model=self.embedding_config.get("model", "text-embedding-ada-002"),
            )

            vectorstore = Chroma(
                persist_directory=str(self.vector_store_path),
                embedding_function=embeddings
            )

            class VectorStoreWrapper:
                def __init__(self, vectorstore, embeddings):
                    self.vectorstore = vectorstore
                    self.embeddings = embeddings

                def search(self, query: str, k: int = 5, filter_dict=None):
                    search_kwargs = {"k": k}
                    if filter_dict:
                        search_kwargs["filter"] = filter_dict
                    retriever = self.vectorstore.as_retriever(search_kwargs=search_kwargs)

                    try:
                        if hasattr(retriever, "invoke"):
                            results = retriever.invoke(query)
                        elif hasattr(retriever, "get_relevant_documents"):
                            results = retriever.get_relevant_documents(query)
                        else:
                            results = self.vectorstore.similarity_search(query, k=k)
                    except Exception as e:
                        logger.warning(f"Retriever 方法失败，使用直接搜索: {e}")
                        results = self.vectorstore.similarity_search(query, k=k)

                    return results

            self.vector_store = VectorStoreWrapper(vectorstore, embeddings)
        else:
            from ..vector_store.summary_to_vector import SummaryToVectorStore
            self.vector_store = SummaryToVectorStore(
                vector_store_path=str(self.vector_store_path),
                embedding_type="auto",
            )
            self.vector_store.load_vector_store()

        logger.info("向量库加载成功")

    def recommend_multi_level(
        self,
        call_chains_data: Dict[str, Any],
        top_k_per_level: Dict[str, int] = None,
    ) -> Dict[str, Any]:
        """
        多层次推荐测试用例

        Args:
            call_chains_data: 调用链数据
            top_k_per_level: 每个级别的推荐数量
                {
                    "function": 10,      # 函数级别
                    "api": 5,            # API接口级别
                    "scenario": 5,       # 业务场景级别
                    "chain": 3,          # 跨模块链路级别
                }

        Returns:
            多层次的推荐结果
        """
        if not self.vector_store:
            raise ValueError("向量库未加载，请先调用load_vector_store()")
        if not self.kb:
            raise ValueError("知识库未加载")

        if top_k_per_level is None:
            top_k_per_level = {
                "function": 10,
                "api": 5,
                "scenario": 5,
                "chain": 3,
            }

        recommendations = {
            "function_level": [],      # 函数级别推荐
            "api_level": [],           # API接口级别推荐
            "scenario_level": [],      # 业务场景级别推荐
            "chain_level": [],         # 跨模块链路级别推荐
            "summary": {},
        }

        # 收集所有修改的函数信息
        modified_functions = self._collect_modified_functions(call_chains_data)
        modified_files = set(f["file"] for f in modified_functions)

        # 1. 函数级别推荐（已有逻辑）
        recommendations["function_level"] = self._recommend_function_level(
            modified_functions, top_k_per_level.get("function", 10)
        )

        # 2. API接口级别推荐
        recommendations["api_level"] = self._recommend_api_level(
            modified_functions, top_k_per_level.get("api", 5)
        )

        # 3. 业务场景级别推荐
        recommendations["scenario_level"] = self._recommend_scenario_level(
            modified_functions, modified_files, top_k_per_level.get("scenario", 5)
        )

        # 4. 跨模块链路级别推荐
        recommendations["chain_level"] = self._recommend_chain_level(
            modified_functions, modified_files, top_k_per_level.get("chain", 3)
        )

        # 统计信息
        recommendations["summary"] = {
            "total_functions": len(modified_functions),
            "function_recommendations": len(recommendations["function_level"]),
            "api_recommendations": len(recommendations["api_level"]),
            "scenario_recommendations": len(recommendations["scenario_level"]),
            "chain_recommendations": len(recommendations["chain_level"]),
        }

        return recommendations

    def _collect_modified_functions(self, call_chains_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """收集所有修改的函数信息"""
        modified_functions = []
        write_list = call_chains_data.get("write_list_with_chains", [])

        for file_info in write_list:
            file_path = file_info.get("file", "")
            for func_info in file_info.get("modified_functions", []):
                func_info["file"] = file_path
                modified_functions.append(func_info)

        return modified_functions

    def _recommend_function_level(
        self,
        modified_functions: List[Dict[str, Any]],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """函数级别推荐（使用向量检索）"""
        recommendations = []

        for func_info in modified_functions:
            func_name = func_info.get("function", "")
            file_path = func_info.get("file", "")

            query = f"函数 {func_name} {file_path}"
            results = self.vector_store.search(query, k=top_k)

            test_cases = []
            for doc in results:
                metadata = doc.metadata
                if (
                    metadata.get("component_name") == func_name
                    or metadata.get("file_path", "").endswith(file_path)
                    or func_name in doc.page_content
                ):
                    test_cases.append({
                        "entry_id": metadata.get("entry_id", ""),
                        "component_name": metadata.get("component_name", ""),
                        "file_path": metadata.get("file_path", ""),
                        "summary": metadata.get("summary", ""),
                        "risk_tags": metadata.get("risk_tags", "").split(",") if metadata.get("risk_tags") else [],
                    })

            if test_cases:
                recommendations.append({
                    "function": func_name,
                    "file": file_path,
                    "test_cases": test_cases,
                })

        return recommendations

    def _recommend_api_level(
        self,
        modified_functions: List[Dict[str, Any]],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """API接口级别推荐（基于api_paths）"""
        recommendations = []

        # 收集所有相关的API路径
        api_paths = set()
        for func_info in modified_functions:
            func_name = func_info.get("function", "")
            file_path = func_info.get("file", "")
            # 从知识库中查找该函数的API路径
            for entry in self.kb.entries:
                if entry.component_name == func_name and entry.file_path.endswith(file_path):
                    api_paths_in_metadata = entry.metadata.get("api_paths", [])
                    if isinstance(api_paths_in_metadata, str):
                        # 如果是字符串，尝试解析
                        api_paths_in_metadata = api_paths_in_metadata.split(", ")
                    elif api_paths_in_metadata:
                        api_paths.update(api_paths_in_metadata)

        # 为每个API路径推荐相关测试用例
        for api_path in api_paths:
            # 使用向量检索查找相关测试用例
            query = f"API接口 {api_path} 接口测试"
            results = self.vector_store.search(query, k=top_k)

            # 筛选包含该API路径的测试用例
            related_entries = []
            for doc in results:
                metadata = doc.metadata
                entry_id = metadata.get("entry_id", "")
                # 查找对应的entry
                for entry in self.kb.entries:
                    if entry.entry_id == entry_id:
                        entry_api_paths = entry.metadata.get("api_paths", [])
                        if isinstance(entry_api_paths, str):
                            entry_api_paths = entry_api_paths.split(", ")
                        if api_path in entry_api_paths:
                            related_entries.append({
                                "entry_id": entry.entry_id,
                                "component_name": entry.component_name,
                                "file_path": entry.file_path,
                                "summary": entry.summary,
                                "api_paths": entry_api_paths,
                                "risk_tags": entry.risk_tags,
                            })
                            break

            if related_entries:
                recommendations.append({
                    "api_path": api_path,
                    "related_functions": [e["component_name"] for e in related_entries],
                    "test_cases": related_entries,
                    "recommendation_type": "api_interface",
                })

        return recommendations

    def _recommend_scenario_level(
        self,
        modified_functions: List[Dict[str, Any]],
        modified_files: Set[str],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """业务场景级别推荐"""
        recommendations = []

        # 收集修改的函数ID
        modified_entry_ids = set()
        for func_info in modified_functions:
            func_name = func_info.get("function", "")
            file_path = func_info.get("file", "")
            for entry in self.kb.entries:
                if entry.component_name == func_name and entry.file_path.endswith(file_path):
                    modified_entry_ids.add(entry.entry_id)

        # 查找相关的业务场景
        related_scenarios = []
        for scenario in self.kb.business_scenarios:
            # 检查场景是否与修改的函数相关
            related_atomic_ids = set(scenario.related_atomic_case_ids)
            if related_atomic_ids & modified_entry_ids:
                related_scenarios.append(scenario)

        # 按优先级排序
        related_scenarios.sort(
            key=lambda s: {"high": 3, "medium": 2, "low": 1}.get(s.priority, 0),
            reverse=True
        )

        # 返回前top_k个
        for scenario in related_scenarios[:top_k]:
            recommendations.append({
                "scenario_id": scenario.scenario_id,
                "title": scenario.title,
                "description": scenario.description,
                "category": scenario.category,
                "priority": scenario.priority,
                "steps": scenario.steps,
                "expected_results": scenario.expected_results,
                "verification_methods": scenario.verification_methods,
                "related_functions": [
                    entry.component_name
                    for entry in self.kb.entries
                    if entry.entry_id in scenario.related_atomic_case_ids
                ],
            })

        return recommendations

    def _recommend_chain_level(
        self,
        modified_functions: List[Dict[str, Any]],
        modified_files: Set[str],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """跨模块链路级别推荐"""
        recommendations = []

        # 收集修改的模块名（文件名）
        modified_modules = {Path(f).name for f in modified_files}

        # 查找相关的跨模块链路
        related_chains = []
        for chain in self.kb.cross_module_chains:
            # 检查链路是否涉及修改的模块
            modules_involved = set(chain.modules_involved)
            if modules_involved & modified_modules:
                related_chains.append(chain)

        # 按风险级别排序
        related_chains.sort(
            key=lambda c: {"high": 3, "medium": 2, "low": 1}.get(c.risk_level, 0),
            reverse=True
        )

        # 返回前top_k个
        for chain in related_chains[:top_k]:
            recommendations.append({
                "chain_id": chain.chain_id,
                "title": chain.title,
                "modules_involved": chain.modules_involved,
                "chain_flow": chain.chain_flow,
                "validation_points": chain.validation_points,
                "validation_methods": chain.validation_methods,
                "risk_level": chain.risk_level,
                "related_functions": [
                    entry.component_name
                    for entry in self.kb.entries
                    if entry.entry_id in chain.related_atomic_case_ids
                ],
            })

        return recommendations

