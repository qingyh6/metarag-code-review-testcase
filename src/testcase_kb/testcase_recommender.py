"""
基于调用链和知识库的测试用例推荐器
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

# 兼容不同版本的 LangChain
try:
    from langchain_core.documents import Document
except ImportError:
    try:
        from langchain.schema import Document
    except ImportError:
        raise ImportError(
            "无法导入 Document，请确保已安装 langchain-core 或 langchain。\n"
            "运行: pip install langchain-core"
        )

from .models import TestCaseKnowledgeBase, TestCaseEntry, ScenarioCase
from ..vector_store.summary_to_vector import SummaryToVectorStore

logger = logging.getLogger(__name__)


class TestCaseRecommender:
    """
    基于调用链和知识库的测试用例推荐器
    """

    def __init__(
        self,
        kb_path: Optional[Path] = None,
        vector_store_path: Optional[Path] = None,
        embedding_type: str = "auto",
        embedding_config: Optional[Dict[str, Any]] = None,
    ):
        """
        初始化测试用例推荐器

        Args:
            kb_path: 测试用例知识库JSON文件路径
            vector_store_path: 向量库路径
            embedding_type: embedding类型（当embedding_config为None时使用）
            embedding_config: embedding配置字典，包含 base_url, api_key, model
                {
                    "base_url": "https://api.openai-proxy.org/v1",
                    "api_key": "sk-xxxxxx",
                    "model": "text-embedding-ada-002"
                }
        """
        self.kb_path = Path(kb_path) if kb_path else None
        self.kb: Optional[TestCaseKnowledgeBase] = None
        self.vector_store_path = Path(vector_store_path) if vector_store_path else None
        self.vector_store: Optional[SummaryToVectorStore] = None
        self.embedding_type = embedding_type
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

    def build_vector_store(self, clear_existing: bool = False):
        """
        将测试用例知识库向量化

        Args:
            clear_existing: 是否清除现有向量库
        """
        if not self.kb:
            raise ValueError("知识库未加载，请先加载知识库")

        if not self.vector_store_path:
            # 使用默认路径
            self.vector_store_path = Path("./chroma_db_testcase")

        logger.info("开始构建测试用例向量库...")

        # 创建向量库转换器
        self.vector_store = SummaryToVectorStore(
            vector_store_path=str(self.vector_store_path),
            embedding_type=self.embedding_type,
        )

        # 将知识库条目转换为Document
        documents = self._kb_to_documents()

        if not documents:
            logger.warning("没有可向量化的文档")
            return

        # 清除现有向量库
        if clear_existing and self.vector_store_path.exists():
            import shutil
            shutil.rmtree(self.vector_store_path)
            logger.info("已清除现有向量库")

        # 构建向量库（使用Chroma.from_documents）
        from langchain_community.vectorstores import Chroma
        
        logger.info("正在构建向量库，文档数: %d", len(documents))
        self.vector_store.vectorstore = Chroma.from_documents(
            documents=documents,
            embedding=self.vector_store.embeddings,
            persist_directory=str(self.vector_store_path)
        )
        logger.info("向量库构建完成")

        logger.info("测试用例向量库构建完成: %d 个文档", len(documents))

    def _kb_to_documents(self) -> List[Document]:
        """
        将知识库条目转换为Document对象

        Returns:
            Document列表
        """
        documents = []

        if not self.kb:
            return documents

        for entry in self.kb.entries:
            # 为每个条目创建文档
            content_parts = [
                f"组件名称: {entry.component_name}",
                f"组件类型: {entry.component_type}",
                f"文件路径: {entry.file_path}",
                f"摘要: {entry.summary}",
            ]

            if entry.signature:
                content_parts.append(f"签名: {entry.signature}")

            # 添加测试场景
            if entry.atomic_scenarios:
                content_parts.append("\n测试场景:")
                for scenario in entry.atomic_scenarios:
                    content_parts.append(f"  - {scenario.title}: {scenario.description}")

            # 添加风险标签
            if entry.risk_tags:
                content_parts.append(f"\n风险标签: {', '.join(entry.risk_tags)}")

            content = "\n".join(content_parts)

            metadata = {
                "entry_id": entry.entry_id,
                "component_name": entry.component_name,
                "component_type": entry.component_type,
                "file_path": entry.file_path,
                "signature": entry.signature or "",
                "summary": entry.summary,
                "risk_tags": ",".join(entry.risk_tags) if entry.risk_tags else "",
                # 新增：AST指纹相关字段
                "ast_fingerprint": entry.ast_fingerprint if hasattr(entry, 'ast_fingerprint') else "",
                "stable_location": entry.stable_location if hasattr(entry, 'stable_location') else "",
            }

            # 添加metadata中的其他信息
            if entry.metadata:
                metadata.update(entry.metadata)

            documents.append(Document(page_content=content, metadata=metadata))

        return documents

    def load_vector_store(self):
        """加载已存在的向量库"""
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
            logger.info(f"  Base URL: {self.embedding_config.get('base_url')}")
            logger.info(f"  Model: {self.embedding_config.get('model', 'text-embedding-ada-002')}")
            
            embeddings = CustomOpenAIEmbeddings(
                base_url=self.embedding_config.get("base_url"),
                api_key=self.embedding_config.get("api_key"),
                model=self.embedding_config.get("model", "text-embedding-ada-002"),
            )
            
            # 直接使用 Chroma 加载，使用自定义的 embedding
            vectorstore = Chroma(
                persist_directory=str(self.vector_store_path),
                embedding_function=embeddings
            )
            
            # 创建一个简单的包装对象，提供 search 方法
            class VectorStoreWrapper:
                def __init__(self, vectorstore, embeddings):
                    self.vectorstore = vectorstore
                    self.embeddings = embeddings
                
                def search(self, query: str, k: int = 5, filter_dict=None):
                    search_kwargs = {"k": k}
                    if filter_dict:
                        search_kwargs["filter"] = filter_dict
                    retriever = self.vectorstore.as_retriever(search_kwargs=search_kwargs)
                    
                    # 兼容不同版本的 LangChain
                    # 新版本使用 invoke()，旧版本使用 get_relevant_documents()
                    try:
                        if hasattr(retriever, "invoke"):
                            # LangChain >= 0.1.0，invoke 返回 List[Document]
                            results = retriever.invoke(query)
                        elif hasattr(retriever, "get_relevant_documents"):
                            # LangChain < 0.1.0
                            results = retriever.get_relevant_documents(query)
                        else:
                            # 直接使用 vectorstore 的 similarity_search_with_score
                            results = self.vectorstore.similarity_search(query, k=k)
                    except Exception as e:
                        # 如果 retriever 方法失败，直接使用 vectorstore
                        logger.warning(f"Retriever 方法失败，使用直接搜索: {e}")
                        results = self.vectorstore.similarity_search(query, k=k)
                    
                    return results
            
            self.vector_store = VectorStoreWrapper(vectorstore, embeddings)
        else:
            # 使用默认的 SummaryToVectorStore
            self.vector_store = SummaryToVectorStore(
                vector_store_path=str(self.vector_store_path),
                embedding_type=self.embedding_type,
            )
            self.vector_store.load_vector_store()
        
        logger.info("向量库加载成功")

    def recommend_test_cases(
        self,
        call_chains_data: Dict[str, Any],
        top_k: int = 10,
        impact_based: bool = True,
        max_total: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        根据调用链推荐测试用例

        Args:
            call_chains_data: 调用链数据（从pr_change_lists_with_chains.json读取）
            top_k: 每个函数推荐的基础测试用例数（会根据影响级别调整）
            impact_based: 是否根据影响级别动态调整推荐数量
            max_total: 总推荐数量上限（None表示不限制）

        Returns:
            推荐的测试用例字典
        """
        if not self.vector_store:
            raise ValueError("向量库未加载，请先调用build_vector_store()或load_vector_store()")

        recommendations = {
            "write_list_recommendations": [],
            "read_list_recommendations": [],
            "summary": {
                "total_functions": 0,
                "total_recommendations": 0,
            },
        }

        # 计算影响级别（用于动态调整推荐数量）
        impact_map = {}
        if impact_based:
            impact_map = self._calculate_impact_levels(call_chains_data)

        # 处理write_list（被修改的函数）
        write_list = call_chains_data.get("write_list_with_chains", [])
        for file_info in write_list:
            file_path = file_info.get("file", "")
            modified_functions = file_info.get("modified_functions", [])

            for func_info in modified_functions:
                func_name = func_info.get("function", "")
                func_id = func_info.get("function_id", "")
                call_chains = func_info.get("call_chains", [])
                
                # 根据影响级别动态调整推荐数量
                if impact_based:
                    func_impact = impact_map.get(func_id, "low")
                    adjusted_top_k = self._adjust_top_k_by_impact(top_k, func_impact)
                else:
                    adjusted_top_k = top_k

                # 构建查询文本
                query_text = self._build_query_text(func_info, file_path, call_chains)

                # 从向量库检索相关测试用例
                test_cases = self._search_test_cases(query_text, func_name, file_path, adjusted_top_k)

                if test_cases:
                    recommendations["write_list_recommendations"].append({
                        "file": file_path,
                        "function": func_name,
                        "function_id": func_id,
                        "call_chains": call_chains,
                        "recommended_test_cases": test_cases,
                        "recommendation_reason": self._generate_recommendation_reason(func_info, test_cases),
                        "impact_level": impact_map.get(func_id, "low") if impact_based else None,
                        "top_k_used": adjusted_top_k,
                    })

        # 处理read_list（受影响的函数）
        read_list = call_chains_data.get("read_list_with_chains", [])
        for file_info in read_list:
            file_path = file_info.get("file", "")
            affected_functions = file_info.get("affected_functions", [])

            for func_info in affected_functions:
                func_name = func_info.get("function", "")
                call_chains = func_info.get("call_chains", [])
                
                # 受影响的函数使用较小的推荐数量
                adjusted_top_k = max(3, top_k // 2) if impact_based else top_k

                # 构建查询文本
                query_text = self._build_query_text(func_info, file_path, call_chains)

                # 从向量库检索相关测试用例
                test_cases = self._search_test_cases(query_text, func_name, file_path, adjusted_top_k)

                if test_cases:
                    recommendations["read_list_recommendations"].append({
                        "file": file_path,
                        "function": func_name,
                        "call_chains": call_chains,
                        "recommended_test_cases": test_cases,
                        "recommendation_reason": "此函数调用了被修改的函数，建议增加回归测试",
                        "top_k_used": adjusted_top_k,
                    })
        
        # 如果设置了总推荐数量上限，进行去重和截断
        if max_total is not None:
            recommendations = self._limit_total_recommendations(recommendations, max_total)

        # 统计信息
        total_funcs = len([f for file_info in write_list for f in file_info.get("modified_functions", [])])
        total_funcs += len([f for file_info in read_list for f in file_info.get("affected_functions", [])])
        total_recs = len(recommendations["write_list_recommendations"]) + len(recommendations["read_list_recommendations"])

        recommendations["summary"] = {
            "total_functions": total_funcs,
            "total_recommendations": total_recs,
            "write_list_functions": len([f for file_info in write_list for f in file_info.get("modified_functions", [])]),
            "read_list_functions": len([f for file_info in read_list for f in file_info.get("affected_functions", [])]),
        }

        return recommendations
    
    def _calculate_impact_levels(self, call_chains_data: Dict[str, Any]) -> Dict[str, str]:
        """
        计算每个函数的影响级别
        
        Args:
            call_chains_data: 调用链数据
            
        Returns:
            函数ID到影响级别的映射
        """
        impact_map = {}
        
        write_list = call_chains_data.get("write_list_with_chains", [])
        for file_info in write_list:
            for func_info in file_info.get("modified_functions", []):
                func_id = func_info.get("function_id", "")
                call_chains = func_info.get("call_chains", [])
                direct_callers = func_info.get("direct_callers", [])
                direct_callees = func_info.get("direct_callees", [])
                
                total_connections = len(call_chains) + len(direct_callers) + len(direct_callees)
                
                if total_connections >= 5 or len(call_chains) >= 3:
                    impact_map[func_id] = "high"
                elif total_connections >= 2 or len(call_chains) >= 1:
                    impact_map[func_id] = "medium"
                else:
                    impact_map[func_id] = "low"
        
        return impact_map
    
    def _adjust_top_k_by_impact(self, base_top_k: int, impact_level: str) -> int:
        """
        根据影响级别调整推荐数量
        
        Args:
            base_top_k: 基础推荐数量
            impact_level: 影响级别 ("high", "medium", "low")
            
        Returns:
            调整后的推荐数量
        """
        multipliers = {
            "high": 2.0,    # 高影响函数推荐2倍数量
            "medium": 1.5,  # 中影响函数推荐1.5倍数量
            "low": 1.0,     # 低影响函数使用基础数量
        }
        
        multiplier = multipliers.get(impact_level, 1.0)
        return int(base_top_k * multiplier)
    
    def _limit_total_recommendations(
        self,
        recommendations: Dict[str, Any],
        max_total: int
    ) -> Dict[str, Any]:
        """
        限制总推荐数量，优先保留高影响函数的推荐
        
        Args:
            recommendations: 推荐结果
            max_total: 最大总推荐数量
            
        Returns:
            限制后的推荐结果
        """
        # 收集所有推荐，按优先级排序
        all_recs = []
        
        # 处理write_list推荐（优先级更高）
        for rec in recommendations.get("write_list_recommendations", []):
            impact = rec.get("impact_level", "low")
            priority = {"high": 3, "medium": 2, "low": 1}.get(impact, 1)
            all_recs.append((priority, "write", rec))
        
        # 处理read_list推荐（优先级较低）
        for rec in recommendations.get("read_list_recommendations", []):
            all_recs.append((0, "read", rec))
        
        # 按优先级排序
        all_recs.sort(key=lambda x: x[0], reverse=True)
        
        # 统计当前总推荐数量
        current_total = sum(
            len(rec.get("recommended_test_cases", []))
            for _, _, rec in all_recs
        )
        
        # 如果超过限制，进行截断
        if current_total > max_total:
            logger.warning(
                f"总推荐数量 {current_total} 超过限制 {max_total}，将进行截断"
            )
            
            new_write_recs = []
            new_read_recs = []
            total_count = 0
            
            for priority, rec_type, rec in all_recs:
                test_cases = rec.get("recommended_test_cases", [])
                remaining = max_total - total_count
                
                if remaining <= 0:
                    break
                
                if len(test_cases) <= remaining:
                    # 全部保留
                    if rec_type == "write":
                        new_write_recs.append(rec)
                    else:
                        new_read_recs.append(rec)
                    total_count += len(test_cases)
                else:
                    # 部分保留
                    rec_copy = rec.copy()
                    rec_copy["recommended_test_cases"] = test_cases[:remaining]
                    rec_copy["truncated"] = True
                    rec_copy["original_count"] = len(test_cases)
                    
                    if rec_type == "write":
                        new_write_recs.append(rec_copy)
                    else:
                        new_read_recs.append(rec_copy)
                    total_count += remaining
                    break
            
            recommendations["write_list_recommendations"] = new_write_recs
            recommendations["read_list_recommendations"] = new_read_recs
            recommendations["summary"]["truncated"] = True
            recommendations["summary"]["original_total"] = current_total
            recommendations["summary"]["final_total"] = total_count
        
        return recommendations

    def _build_query_text(self, func_info: Dict[str, Any], file_path: str, call_chains: List[List[str]]) -> str:
        """
        构建查询文本

        Args:
            func_info: 函数信息
            file_path: 文件路径
            call_chains: 调用链

        Returns:
            查询文本
        """
        func_name = func_info.get("function", "")
        parts = [f"函数 {func_name}", f"文件 {file_path}"]

        # 添加调用链信息
        if call_chains:
            chain_text = " -> ".join([chain[-1].split(":")[-1] if chain else "" for chain in call_chains[:3]])
            if chain_text:
                parts.append(f"调用链: {chain_text}")

        return " ".join(parts)

    def _search_test_cases(
        self,
        query: str,
        func_name: str,
        file_path: str,
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """
        从向量库搜索相关测试用例

        Args:
            query: 查询文本
            func_name: 函数名
            file_path: 文件路径

        Returns:
            测试用例列表
        """
        try:
            # 使用文件名和函数名进行过滤
            filter_dict = None
            # Chroma支持metadata过滤
            # 这里简化处理，使用相似度搜索

            results = self.vector_store.search(query, k=top_k, filter_dict=filter_dict)

            test_cases = []
            for doc in results:
                metadata = doc.metadata
                # 检查是否与目标函数相关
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
                        "scenarios": self._extract_scenarios_from_content(doc.page_content),
                        "relevance_score": getattr(doc, "score", 0.0) if hasattr(doc, "score") else 0.0,
                    })

            return test_cases

        except Exception as e:
            logger.error("搜索测试用例失败: %s", e)
            return []

    def _extract_scenarios_from_content(self, content: str) -> List[Dict[str, str]]:
        """从内容中提取测试场景"""
        scenarios = []
        lines = content.split("\n")
        in_scenarios = False

        for line in lines:
            if "测试场景:" in line:
                in_scenarios = True
                continue
            if in_scenarios and line.strip().startswith("-"):
                # 解析场景
                parts = line.strip().lstrip("-").split(":", 1)
                if len(parts) == 2:
                    scenarios.append({
                        "title": parts[0].strip(),
                        "description": parts[1].strip(),
                    })

        return scenarios

    def _generate_recommendation_reason(self, func_info: Dict[str, Any], test_cases: List[Dict[str, Any]]) -> str:
        """生成推荐理由"""
        func_name = func_info.get("function", "")
        call_chains = func_info.get("call_chains", [])

        reasons = [f"函数 {func_name} 被修改，需要测试"]

        if call_chains:
            reasons.append(f"该函数被 {len(call_chains)} 条调用链调用")

        if test_cases:
            reasons.append(f"找到 {len(test_cases)} 个相关测试用例")

        return "；".join(reasons)

    def save_recommendations(self, recommendations: Dict[str, Any], output_path: Path):
        """保存推荐结果到文件"""
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # 保存JSON格式
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(recommendations, f, ensure_ascii=False, indent=2)

        # 保存可读的文本格式
        text_path = output_path.with_suffix(".txt")
        self._save_recommendations_text(recommendations, text_path)

        logger.info("推荐结果已保存到: %s", output_path)

    def _save_recommendations_text(self, recommendations: Dict[str, Any], output_path: Path):
        """保存推荐结果为文本格式"""
        lines = []
        lines.append("=" * 80)
        lines.append("测试用例推荐报告")
        lines.append("=" * 80)
        lines.append("")

        # 摘要信息
        summary = recommendations.get("summary", {})
        lines.append(f"总函数数: {summary.get('total_functions', 0)}")
        lines.append(f"推荐数: {summary.get('total_recommendations', 0)}")
        lines.append(f"  - 修改的函数: {summary.get('write_list_functions', 0)}")
        lines.append(f"  - 受影响的函数: {summary.get('read_list_functions', 0)}")
        lines.append("")

        # Write list推荐
        lines.append("=" * 80)
        lines.append("被修改函数的测试用例推荐")
        lines.append("=" * 80)
        lines.append("")

        for rec in recommendations.get("write_list_recommendations", []):
            lines.append(f"文件: {rec['file']}")
            lines.append(f"函数: {rec['function']}")
            lines.append(f"推荐理由: {rec['recommendation_reason']}")
            if rec.get("call_chains"):
                lines.append("调用链:")
                for chain in rec["call_chains"][:3]:
                    chain_str = " -> ".join([f.split(":")[-1] for f in chain])
                    lines.append(f"  - {chain_str}")

            lines.append("推荐的测试用例:")
            for i, tc in enumerate(rec.get("recommended_test_cases", []), 1):
                lines.append(f"  {i}. {tc['component_name']} ({tc['file_path']})")
                lines.append(f"     摘要: {tc['summary'][:100]}...")
                if tc.get("risk_tags"):
                    lines.append(f"     风险标签: {', '.join(tc['risk_tags'])}")
                if tc.get("scenarios"):
                    lines.append(f"     测试场景数: {len(tc['scenarios'])}")
            lines.append("")

        # Read list推荐
        lines.append("=" * 80)
        lines.append("受影响函数的测试用例推荐")
        lines.append("=" * 80)
        lines.append("")

        for rec in recommendations.get("read_list_recommendations", []):
            lines.append(f"文件: {rec['file']}")
            lines.append(f"函数: {rec['function']}")
            lines.append(f"推荐理由: {rec['recommendation_reason']}")
            lines.append("推荐的测试用例:")
            for i, tc in enumerate(rec.get("recommended_test_cases", []), 1):
                lines.append(f"  {i}. {tc['component_name']} ({tc['file_path']})")
                lines.append(f"     摘要: {tc['summary'][:100]}...")
            lines.append("")

        output_path.write_text("\n".join(lines), encoding="utf-8")

