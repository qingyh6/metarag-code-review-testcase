#!/usr/bin/env python3
"""
综合分析PR变更的影响范围和推荐测试用例
"""

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.testcase_kb.testcase_recommender import TestCaseRecommender
from src.testcase_kb.multi_level_recommender import MultiLevelTestCaseRecommender
from src.testcase_kb.ast_fingerprint_matcher import ASTFingerprintMatcher

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


class ChangeImpactAnalyzer:
    """变更影响分析器"""
    
    def __init__(self, call_chains_data: Dict[str, Any]):
        """
        初始化分析器
        
        Args:
            call_chains_data: 调用链数据
        """
        self.call_chains_data = call_chains_data
        self.impact_analysis = {}
    
    def analyze_impact(self) -> Dict[str, Any]:
        """
        分析变更的影响范围
        
        Returns:
            影响分析结果
        """
        logger.info("开始分析变更影响范围...")
        
        write_list = self.call_chains_data.get("write_list_with_chains", [])
        read_list = self.call_chains_data.get("read_list_with_chains", [])
        
        # 统计信息
        total_modified_files = len(write_list)
        total_modified_functions = sum(
            len(file_info.get("modified_functions", []))
            for file_info in write_list
        )
        total_affected_files = len(read_list)
        total_affected_functions = sum(
            len(file_info.get("affected_functions", []))
            for file_info in read_list
        )
        
        # 分析修改的函数
        modified_functions_detail = []
        for file_info in write_list:
            file_path = file_info.get("file", "")
            for func_info in file_info.get("modified_functions", []):
                func_name = func_info.get("function", "")
                call_chains = func_info.get("call_chains", [])
                direct_callers = func_info.get("direct_callers", [])
                direct_callees = func_info.get("direct_callees", [])
                
                modified_functions_detail.append({
                    "file": file_path,
                    "function": func_name,
                    "function_id": func_info.get("function_id", ""),
                    "line": func_info.get("line", 0),
                    "call_chains_count": len(call_chains),
                    "direct_callers_count": len(direct_callers),
                    "direct_callees_count": len(direct_callees),
                    "impact_level": self._calculate_impact_level(
                        len(call_chains),
                        len(direct_callers),
                        len(direct_callees)
                    ),
                })
        
        # 分析受影响的函数
        affected_functions_detail = []
        for file_info in read_list:
            file_path = file_info.get("file", "")
            for func_info in file_info.get("affected_functions", []):
                func_name = func_info.get("function", "")
                call_chains = func_info.get("call_chains", [])
                
                affected_functions_detail.append({
                    "file": file_path,
                    "function": func_name,
                    "call_chains_count": len(call_chains),
                    "impact_level": self._calculate_impact_level(
                        len(call_chains), 0, 0
                    ),
                })
        
        # 按影响级别排序
        modified_functions_detail.sort(
            key=lambda x: self._impact_level_priority(x["impact_level"]),
            reverse=True
        )
        affected_functions_detail.sort(
            key=lambda x: self._impact_level_priority(x["impact_level"]),
            reverse=True
        )
        
        self.impact_analysis = {
            "summary": {
                "total_modified_files": total_modified_files,
                "total_modified_functions": total_modified_functions,
                "total_affected_files": total_affected_files,
                "total_affected_functions": total_affected_functions,
            },
            "modified_functions": modified_functions_detail,
            "affected_functions": affected_functions_detail,
            "high_impact_functions": [
                f for f in modified_functions_detail
                if f["impact_level"] == "high"
            ],
            "medium_impact_functions": [
                f for f in modified_functions_detail
                if f["impact_level"] == "medium"
            ],
            "low_impact_functions": [
                f for f in modified_functions_detail
                if f["impact_level"] == "low"
            ],
        }
        
        logger.info("影响范围分析完成")
        return self.impact_analysis
    
    def _calculate_impact_level(
        self,
        call_chains_count: int,
        direct_callers_count: int,
        direct_callees_count: int
    ) -> str:
        """
        计算影响级别
        
        Args:
            call_chains_count: 调用链数量
            direct_callers_count: 直接调用者数量
            direct_callees_count: 直接被调用者数量
            
        Returns:
            影响级别: "high", "medium", "low"
        """
        total_connections = call_chains_count + direct_callers_count + direct_callees_count
        
        if total_connections >= 5 or call_chains_count >= 3:
            return "high"
        elif total_connections >= 2 or call_chains_count >= 1:
            return "medium"
        else:
            return "low"
    
    def _impact_level_priority(self, level: str) -> int:
        """影响级别优先级（用于排序）"""
        priority_map = {"high": 3, "medium": 2, "low": 1}
        return priority_map.get(level, 0)
    
    def generate_impact_report(self) -> str:
        """
        生成影响范围分析报告（文本格式）
        
        Returns:
            报告文本
        """
        lines = []
        lines.append("=" * 80)
        lines.append("变更影响范围分析报告")
        lines.append("=" * 80)
        lines.append("")
        
        summary = self.impact_analysis.get("summary", {})
        lines.append("📊 统计摘要")
        lines.append("-" * 80)
        lines.append(f"修改的文件数: {summary.get('total_modified_files', 0)}")
        lines.append(f"修改的函数数: {summary.get('total_modified_functions', 0)}")
        lines.append(f"受影响的文件数: {summary.get('total_affected_files', 0)}")
        lines.append(f"受影响的函数数: {summary.get('total_affected_functions', 0)}")
        lines.append("")
        
        # 高影响函数
        high_impact = self.impact_analysis.get("high_impact_functions", [])
        if high_impact:
            lines.append("🔴 高影响函数（优先测试）")
            lines.append("-" * 80)
            for func in high_impact:
                lines.append(f"  - {func['function']} ({func['file']})")
                lines.append(f"    调用链数: {func['call_chains_count']}, "
                           f"调用者: {func['direct_callers_count']}, "
                           f"被调用: {func['direct_callees_count']}")
            lines.append("")
        
        # 中影响函数
        medium_impact = self.impact_analysis.get("medium_impact_functions", [])
        if medium_impact:
            lines.append("🟡 中影响函数")
            lines.append("-" * 80)
            for func in medium_impact[:10]:  # 只显示前10个
                lines.append(f"  - {func['function']} ({func['file']})")
            if len(medium_impact) > 10:
                lines.append(f"  ... 还有 {len(medium_impact) - 10} 个函数")
            lines.append("")
        
        # 修改的函数详情
        lines.append("📝 修改的函数详情")
        lines.append("-" * 80)
        for func in self.impact_analysis.get("modified_functions", [])[:20]:
            lines.append(f"  - {func['function']} ({func['file']}:{func['line']})")
            lines.append(f"    影响级别: {func['impact_level']}, "
                       f"调用链: {func['call_chains_count']}")
        lines.append("")
        
        return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="综合分析PR变更的影响范围和推荐测试用例",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 完整分析（包括影响范围和测试用例推荐）
  python scripts/analyze_change_impact.py \\
      --call-chains ./pr_analysis_output/pr_change_lists_with_chains.json \\
      --vector-store ./chroma_db_testcase \\
      --output ./change_impact_analysis.json

  # 使用AST指纹精准匹配（代码与用例联动，推荐）
  # 方式1: 使用PR链接
  python scripts/analyze_change_impact.py \\
      --call-chains ./pr_analysis_output/pr_change_lists_with_chains.json \\
      --kb-path ./test_case_kb/repo_test_case_kb.json \\
      --repo-root https://github.com/owner/repo/pull/123 \\
      --output ./change_impact_analysis.json \\
      --ast-fingerprint-match

  # 方式2: 使用本地路径
  python scripts/analyze_change_impact.py \\
      --call-chains ./pr_analysis_output/pr_change_lists_with_chains.json \\
      --kb-path ./test_case_kb/repo_test_case_kb.json \\
      --repo-root ./repo \\
      --output ./change_impact_analysis.json \\
      --ast-fingerprint-match

  # 方式3: 不指定repo-root，从知识库自动获取
  python scripts/analyze_change_impact.py \\
      --call-chains ./pr_analysis_output/pr_change_lists_with_chains.json \\
      --kb-path ./test_case_kb/repo_test_case_kb.json \\
      --output ./change_impact_analysis.json \\
      --ast-fingerprint-match

  # 多层次推荐（函数级、API级、场景级、链路级）
  python scripts/analyze_change_impact.py \\
      --call-chains ./pr_analysis_output/pr_change_lists_with_chains.json \\
      --kb-path ./test_case_kb/repo_test_case_kb.json \\
      --vector-store ./chroma_db_testcase \\
      --output ./change_impact_analysis.json \\
      --multi-level

  # 只分析影响范围（不使用向量库）
  python scripts/analyze_change_impact.py \\
      --call-chains ./pr_analysis_output/pr_change_lists_with_chains.json \\
      --output ./change_impact_analysis.json \\
      --impact-only
        """,
    )
    
    parser.add_argument(
        "--call-chains",
        type=str,
        required=True,
        help="调用链分析结果JSON文件路径（pr_change_lists_with_chains.json）",
    )
    
    parser.add_argument(
        "--vector-store",
        type=str,
        default="./chroma_db_testcase",
        help="向量库路径（默认: ./chroma_db_testcase）",
    )
    
    parser.add_argument(
        "--output",
        type=str,
        default="./change_impact_analysis.json",
        help="输出文件路径（默认: ./change_impact_analysis.json）",
    )
    
    parser.add_argument(
        "--top-k",
        type=int,
        default=10,
        help="每个函数推荐的基础测试用例数（默认: 10，会根据影响级别动态调整）",
    )
    
    parser.add_argument(
        "--max-total",
        type=int,
        default=None,
        help="总推荐数量上限（默认: 不限制，如果设置则优先保留高影响函数的推荐）",
    )
    
    parser.add_argument(
        "--no-impact-based",
        action="store_true",
        help="禁用基于影响级别的动态调整（所有函数使用相同的推荐数量）",
    )
    
    parser.add_argument(
        "--impact-only",
        action="store_true",
        help="只分析影响范围，不推荐测试用例",
    )
    
    parser.add_argument(
        "--multi-level",
        action="store_true",
        help="启用多层次推荐（函数级、API级、业务场景级、跨模块链路级）",
    )
    
    parser.add_argument(
        "--kb-path",
        type=str,
        help="测试用例知识库JSON文件路径（多层次推荐或AST指纹匹配需要）",
    )
    
    parser.add_argument(
        "--ast-fingerprint-match",
        action="store_true",
        help="启用基于AST指纹的精准匹配（代码与用例联动）",
    )
    
    parser.add_argument(
        "--repo-root",
        type=str,
        help="代码库根路径或PR链接（可选，用于AST指纹精确匹配）。可以是：1) 本地路径 2) GitHub PR链接 3) GitHub仓库链接。如果不提供，将只使用函数名匹配（无需读取文件）",
    )
    
    args = parser.parse_args()
    
    # 检查文件是否存在
    call_chains_path = Path(args.call_chains)
    if not call_chains_path.exists():
        logger.error("调用链文件不存在: %s", call_chains_path)
        sys.exit(1)
    
    # 加载调用链数据
    logger.info("加载调用链数据: %s", call_chains_path)
    with open(call_chains_path, "r", encoding="utf-8") as f:
        call_chains_data = json.load(f)
    
    # 1. 分析影响范围
    logger.info("=" * 80)
    logger.info("步骤 1/2: 分析变更影响范围")
    logger.info("=" * 80)
    
    impact_analyzer = ChangeImpactAnalyzer(call_chains_data)
    impact_analysis = impact_analyzer.analyze_impact()
    
    # 打印影响范围报告
    impact_report = impact_analyzer.generate_impact_report()
    print("\n" + impact_report)
    
    # 2. 推荐测试用例（如果启用）
    recommendations = None
    multi_level_recommendations = None
    ast_fingerprint_matches = None
    
    if not args.impact_only:
        logger.info("=" * 80)
        logger.info("步骤 2/2: 推荐测试用例")
        logger.info("=" * 80)
        
        vector_store_path = Path(args.vector_store)
        if not vector_store_path.exists():
            logger.error("向量库不存在: %s", vector_store_path)
            logger.error("请先运行: python scripts/build_testcase_vector_store.py --config config/testcase_vector_store.json")
            sys.exit(1)
        
        # 尝试从配置文件读取 embedding 配置
        embedding_config = None
        config_path = Path("config/testcase_vector_store.json")
        if config_path.exists():
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    config = json.load(f)
                    embedding_config = config.get("embedding")
                    if embedding_config:
                        logger.info("从配置文件读取 embedding 配置")
            except Exception as e:
                logger.warning(f"读取配置文件失败: {e}，将使用默认配置")
        
        # AST指纹精准匹配（优先）
        if args.ast_fingerprint_match:
            # 检查知识库文件或向量库
            kb_path_obj = Path(args.kb_path) if args.kb_path else None
            
            if not kb_path_obj and not vector_store_path.exists():
                logger.error("AST指纹匹配需要指定知识库路径(--kb-path)或向量库(--vector-store)")
                sys.exit(1)
            
            if kb_path_obj and not kb_path_obj.exists():
                logger.error("知识库文件不存在: %s", kb_path_obj)
                logger.info("提示: 如果只有向量库，可以不提供--kb-path，系统会尝试从向量库加载")
                sys.exit(1)
            
            # 确定代码库路径
            repo_root = None
            if args.repo_root:
                from src.utils.github_repo import GitHubRepoHandler, resolve_repo_path
                
                # 检查是否是GitHub PR链接
                pr_url = args.repo_root
                if "github.com" in pr_url and "/pull/" in pr_url:
                    # 是PR链接，提取仓库信息
                    logger.info("检测到GitHub PR链接: %s", pr_url)
                    try:
                        # 从PR链接提取仓库URL（去掉/pull/xxx部分）
                        repo_url = pr_url.split("/pull/")[0]
                        logger.info("提取仓库URL: %s", repo_url)
                        
                        resolved_path, is_cloned = resolve_repo_path(
                            repo_url,
                            cleanup=False,
                        )
                        repo_root = Path(resolved_path)
                        logger.info("代码库路径: %s (是否临时克隆: %s)", repo_root, is_cloned)
                    except Exception as e:
                        logger.error("解析PR链接失败: %s", e)
                        sys.exit(1)
                elif GitHubRepoHandler.is_github_url(args.repo_root):
                    # 是GitHub仓库链接，克隆或解析
                    logger.info("检测到GitHub仓库链接，正在解析: %s", args.repo_root)
                    try:
                        resolved_path, is_cloned = resolve_repo_path(
                            args.repo_root,
                            cleanup=False,  # 不自动清理，让用户决定
                        )
                        repo_root = Path(resolved_path)
                        logger.info("代码库路径: %s (是否临时克隆: %s)", repo_root, is_cloned)
                    except Exception as e:
                        logger.error("解析GitHub链接失败: %s", e)
                        sys.exit(1)
                else:
                    # 是本地路径
                    repo_root = Path(args.repo_root)
                    if not repo_root.exists():
                        logger.error("代码库路径不存在: %s", repo_root)
                        sys.exit(1)
            else:
                # 尝试从知识库中获取仓库信息
                logger.info("未指定代码库路径，尝试从知识库中获取...")
                try:
                    # 需要从JSON知识库获取仓库信息
                    if not kb_path_obj:
                        logger.warning("无法从向量库获取仓库信息，请使用 --repo-root 参数")
                        repo_root = None
                    else:
                        with open(kb_path_obj, "r", encoding="utf-8") as f:
                            kb_data = json.load(f)
                        repo_source = kb_data.get("repo_source", "")
                        repo_root_str = kb_data.get("repo_root", "")
                        
                        if repo_root_str:
                            repo_root = Path(repo_root_str)
                            if repo_root.exists():
                                logger.info("从知识库获取代码库路径: %s", repo_root)
                            else:
                                logger.warning("知识库中的代码库路径不存在: %s", repo_root)
                                if repo_source:
                                    logger.info("尝试使用仓库源地址: %s", repo_source)
                                    from src.utils.github_repo import resolve_repo_path
                                    try:
                                        resolved_path, is_cloned = resolve_repo_path(
                                            repo_source,
                                            cleanup=False,
                                        )
                                        repo_root = Path(resolved_path)
                                        logger.info("从仓库源地址解析代码库路径: %s", repo_root)
                                    except Exception as e:
                                        logger.error("从仓库源地址解析失败: %s", e)
                                        logger.error("请使用 --repo-root 参数指定代码库路径")
                                        sys.exit(1)
                        elif repo_source:
                            logger.info("从知识库获取仓库源地址: %s", repo_source)
                            from src.utils.github_repo import resolve_repo_path
                            try:
                                resolved_path, is_cloned = resolve_repo_path(
                                    repo_source,
                                    cleanup=False,
                                )
                                repo_root = Path(resolved_path)
                                logger.info("从仓库源地址解析代码库路径: %s", repo_root)
                            except Exception as e:
                                logger.error("从仓库源地址解析失败: %s", e)
                                logger.error("请使用 --repo-root 参数指定代码库路径")
                                sys.exit(1)
                        else:
                            logger.error("无法从知识库获取代码库信息，请使用 --repo-root 参数指定")
                            sys.exit(1)
                except Exception as e:
                    logger.error("读取知识库失败: %s", e)
                    logger.error("请使用 --repo-root 参数指定代码库路径")
                    sys.exit(1)
            
            logger.info("=" * 80)
            logger.info("使用AST指纹精准匹配模式（代码与用例联动）")
            logger.info("=" * 80)
            
            # 创建AST指纹匹配器（优先使用JSON知识库，如果没有则使用向量库）
            if kb_path_obj and kb_path_obj.exists():
                logger.info("使用JSON知识库文件: %s", kb_path_obj)
                matcher = ASTFingerprintMatcher(kb_path=kb_path_obj)
            else:
                logger.info("使用向量库: %s (注意：功能可能受限，建议使用JSON知识库)", vector_store_path)
                logger.warning("向量库主要用于语义搜索，AST指纹匹配的完整功能需要JSON知识库")
                matcher = ASTFingerprintMatcher(
                    vector_store_path=vector_store_path,
                    embedding_config=embedding_config,
                )
            
            # 使用之前确定的repo_root（可选，用于AST指纹精确匹配）
            # 如果不提供，只使用函数名和文件路径匹配（无需读取文件）
            repo_root_for_match = repo_root
            if args.repo_root:
                from src.utils.github_repo import GitHubRepoHandler, resolve_repo_path
                
                pr_url = args.repo_root
                if "github.com" in pr_url and "/pull/" in pr_url:
                    repo_url = pr_url.split("/pull/")[0]
                    try:
                        resolved_path, is_cloned = resolve_repo_path(repo_url, cleanup=False)
                        repo_root = Path(resolved_path)
                    except Exception as e:
                        logger.warning("解析PR链接失败，将只使用函数名匹配: %s", e)
                elif GitHubRepoHandler.is_github_url(args.repo_root):
                    try:
                        resolved_path, is_cloned = resolve_repo_path(args.repo_root, cleanup=False)
                        repo_root = Path(resolved_path)
                    except Exception as e:
                        logger.warning("解析GitHub链接失败，将只使用函数名匹配: %s", e)
                else:
                    repo_root = Path(args.repo_root)
                    if not repo_root.exists():
                        logger.warning("代码库路径不存在，将只使用函数名匹配: %s", repo_root)
                        repo_root = None
            
            # 执行匹配（repo_root可选，如果不提供则只使用函数名匹配）
            logger.info("开始AST指纹匹配...")
            if repo_root_for_match:
                logger.info("使用代码库路径进行AST指纹精确匹配: %s", repo_root_for_match)
            else:
                logger.info("未提供代码库路径，使用函数名和文件路径直接匹配（无需读取文件）")
            logger.info("提示: 如果匹配失败，可能是路径不匹配或代码已变更")
            
            ast_fingerprint_matches = matcher.match_by_call_chains_data(
                call_chains_data=call_chains_data,
                repo_root=repo_root_for_match,  # 可选，如果不提供则只使用函数名匹配
            )
            
            # 打印匹配摘要
            summary = ast_fingerprint_matches.get("summary", {})
            print("\n" + "=" * 80)
            print("AST指纹精准匹配结果")
            print("=" * 80)
            print(f"匹配的方法用例: {summary.get('matched_method_cases', 0)}")
            print(f"匹配的场景用例: {summary.get('matched_scenario_cases', 0)}")
            print(f"匹配的异常用例: {summary.get('matched_exception_cases', 0)}")
            print(f"匹配的链路用例: {summary.get('matched_chain_cases', 0)}")
            print(f"匹配的Entry ID数: {len(summary.get('matched_entry_ids', []))}")
            print(f"匹配的代码块ID数: {len(summary.get('matched_block_ids', []))}")
            print("=" * 80)
            
            # 打印方法级用例详情
            method_cases = ast_fingerprint_matches.get("method_level", [])
            if method_cases:
                print("\n【方法级用例（原子层）】")
                print("-" * 80)
                for i, case in enumerate(method_cases[:10], 1):
                    print(f"{i}. {case['component_name']} ({case['file_path']})")
                    print(f"   摘要: {case['summary'][:100]}...")
                    print(f"   风险标签: {', '.join(case.get('risk_tags', []))}")
                    print(f"   原子场景数: {len(case.get('atomic_scenarios', []))}")
                    print(f"   代码块数: {len(case.get('code_blocks', []))}")
                if len(method_cases) > 10:
                    print(f"  ... 还有 {len(method_cases) - 10} 个方法用例")
            
            # 打印场景级用例详情
            scenario_cases = ast_fingerprint_matches.get("scenario_level", [])
            if scenario_cases:
                print("\n【场景级用例（业务场景层）】")
                print("-" * 80)
                for i, case in enumerate(scenario_cases[:5], 1):
                    print(f"{i}. {case['title']}")
                    print(f"   优先级: {case['priority']}, 类别: {case['category']}")
                    print(f"   描述: {case['description'][:100]}...")
                    print(f"   关联原子用例数: {len(case.get('related_atomic_case_ids', []))}")
                if len(scenario_cases) > 5:
                    print(f"  ... 还有 {len(scenario_cases) - 5} 个场景用例")
        
        # 多层次推荐或单层次推荐
        elif args.multi_level:
            if not args.kb_path:
                logger.error("多层次推荐需要指定知识库路径: --kb-path")
                sys.exit(1)
            
            kb_path = Path(args.kb_path)
            if not kb_path.exists():
                logger.error("知识库文件不存在: %s", kb_path)
                sys.exit(1)
            
            logger.info("=" * 80)
            logger.info("使用多层次推荐模式")
            logger.info("=" * 80)
            
            # 创建多层次推荐器
            multi_recommender = MultiLevelTestCaseRecommender(
                kb_path=kb_path,
                vector_store_path=vector_store_path,
                embedding_config=embedding_config,
            )
            
            # 加载向量库
            try:
                logger.info("加载向量库: %s", vector_store_path)
                multi_recommender.load_vector_store()
            except Exception as e:
                logger.error("加载向量库失败: %s", e)
                sys.exit(1)
            
            # 多层次推荐
            logger.info("开始多层次推荐测试用例...")
            multi_level_recommendations = multi_recommender.recommend_multi_level(
                call_chains_data=call_chains_data,
                top_k_per_level={
                    "function": args.top_k,
                    "api": max(3, args.top_k // 2),
                    "scenario": max(3, args.top_k // 2),
                    "chain": max(2, args.top_k // 3),
                }
            )
            
            # 打印多层次推荐摘要
            summary = multi_level_recommendations.get("summary", {})
            print("\n" + "=" * 80)
            print("多层次测试用例推荐摘要")
            print("=" * 80)
            print(f"总函数数: {summary.get('total_functions', 0)}")
            print(f"函数级别推荐: {summary.get('function_recommendations', 0)}")
            print(f"API接口级别推荐: {summary.get('api_recommendations', 0)}")
            print(f"业务场景级别推荐: {summary.get('scenario_recommendations', 0)}")
            print(f"跨模块链路级别推荐: {summary.get('chain_recommendations', 0)}")
            print("=" * 80)
        else:
            # 单层次推荐（原有逻辑）
            recommender = TestCaseRecommender(
                vector_store_path=vector_store_path,
                embedding_config=embedding_config,
            )
            
            # 加载向量库
            try:
                logger.info("加载向量库: %s", vector_store_path)
                recommender.load_vector_store()
            except Exception as e:
                logger.error("加载向量库失败: %s", e)
                sys.exit(1)
            
            # 推荐测试用例
            logger.info("开始推荐测试用例...")
            logger.info(f"基础推荐数量: {args.top_k}")
            if args.max_total:
                logger.info(f"总推荐数量上限: {args.max_total}")
            logger.info(f"基于影响级别调整: {not args.no_impact_based}")
            
            recommendations = recommender.recommend_test_cases(
                call_chains_data=call_chains_data,
                top_k=args.top_k,
                impact_based=not args.no_impact_based,
                max_total=args.max_total,
            )
            
            # 打印推荐摘要
            summary = recommendations.get("summary", {})
            print("\n" + "=" * 80)
            print("测试用例推荐摘要")
            print("=" * 80)
            print(f"总函数数: {summary.get('total_functions', 0)}")
            print(f"推荐数: {summary.get('total_recommendations', 0)}")
            print(f"  - 修改的函数: {summary.get('write_list_functions', 0)}")
            print(f"  - 受影响的函数: {summary.get('read_list_functions', 0)}")
            print("=" * 80)
    
    # 3. 保存结果
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    result = {
        "impact_analysis": impact_analysis,
        "impact_report": impact_report,
    }
    
    if recommendations:
        result["test_recommendations"] = recommendations
    
    if multi_level_recommendations:
        result["multi_level_recommendations"] = multi_level_recommendations
    
    if ast_fingerprint_matches:
        result["ast_fingerprint_matches"] = ast_fingerprint_matches
    
    # 保存JSON格式
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    
    # 保存文本格式
    text_path = output_path.with_suffix(".txt")
    with open(text_path, "w", encoding="utf-8") as f:
        f.write(impact_report)
        
        if ast_fingerprint_matches:
            f.write("\n\n")
            f.write("=" * 80)
            f.write("\nAST指纹精准匹配结果（代码与用例联动）\n")
            f.write("=" * 80)
            f.write("\n\n")
            
            summary = ast_fingerprint_matches.get("summary", {})
            f.write(f"匹配的方法用例: {summary.get('matched_method_cases', 0)}\n")
            f.write(f"匹配的场景用例: {summary.get('matched_scenario_cases', 0)}\n")
            f.write(f"匹配的异常用例: {summary.get('matched_exception_cases', 0)}\n")
            f.write(f"匹配的链路用例: {summary.get('matched_chain_cases', 0)}\n")
            f.write("\n")
            
            # 1. 方法级用例
            f.write("【方法级用例（原子层）】\n")
            f.write("-" * 80)
            f.write("\n")
            for case in ast_fingerprint_matches.get("method_level", []):
                f.write(f"方法: {case['component_name']} ({case['file_path']})\n")
                f.write(f"摘要: {case['summary']}\n")
                f.write(f"风险标签: {', '.join(case.get('risk_tags', []))}\n")
                f.write(f"AST指纹: {case['ast_fingerprint']}\n")
                f.write(f"稳定位置: {case['stable_location']}\n")
                if case.get("atomic_scenarios"):
                    f.write("原子场景:\n")
                    for scenario in case["atomic_scenarios"]:
                        f.write(f"  - {scenario['title']} ({scenario['category']}, {scenario['priority']})\n")
                if case.get("code_blocks"):
                    f.write("代码块:\n")
                    for block in case["code_blocks"][:5]:
                        f.write(f"  - {block['block_id']}: {block['description'][:80]}...\n")
                f.write("\n")
            
            # 2. 场景级用例
            f.write("\n【场景级用例（业务场景层）】\n")
            f.write("-" * 80)
            f.write("\n")
            for case in ast_fingerprint_matches.get("scenario_level", []):
                f.write(f"场景: {case['title']}\n")
                f.write(f"优先级: {case['priority']}, 类别: {case['category']}\n")
                f.write(f"描述: {case['description']}\n")
                if case.get("steps"):
                    f.write("测试步骤:\n")
                    for step in case["steps"][:5]:
                        f.write(f"  - {step}\n")
                if case.get("expected_results"):
                    f.write("预期结果:\n")
                    for result in case["expected_results"][:3]:
                        f.write(f"  - {result}\n")
                f.write("\n")
            
            # 3. 异常级用例
            f.write("\n【异常级用例】\n")
            f.write("-" * 80)
            f.write("\n")
            for case in ast_fingerprint_matches.get("exception_level", []):
                f.write(f"异常类型: {case['exception_type']}\n")
                f.write(f"严重程度: {case['severity']}\n")
                if case.get("trigger_conditions"):
                    f.write("触发条件:\n")
                    for condition in case["trigger_conditions"][:3]:
                        f.write(f"  - {condition}\n")
                if case.get("expected_results"):
                    f.write("预期结果:\n")
                    for result in case["expected_results"][:3]:
                        f.write(f"  - {result}\n")
                f.write("\n")
            
            # 4. 链路级用例
            f.write("\n【链路级用例（跨模块链路层）】\n")
            f.write("-" * 80)
            f.write("\n")
            for case in ast_fingerprint_matches.get("chain_level", []):
                f.write(f"链路: {case['title']}\n")
                f.write(f"风险级别: {case['risk_level']}\n")
                f.write(f"涉及模块: {', '.join(case.get('modules_involved', []))}\n")
                if case.get("chain_flow"):
                    f.write("链路流程:\n")
                    for flow in case["chain_flow"][:3]:
                        f.write(f"  - {flow}\n")
                if case.get("validation_points"):
                    f.write("验证点:\n")
                    for point in case["validation_points"][:3]:
                        f.write(f"  - {point[:100]}...\n")
                f.write("\n")
        
        elif multi_level_recommendations:
            f.write("\n\n")
            f.write("=" * 80)
            f.write("\n多层次测试用例推荐详情\n")
            f.write("=" * 80)
            f.write("\n\n")
            
            # 1. 函数级别推荐
            f.write("【函数级别推荐】\n")
            f.write("-" * 80)
            f.write("\n")
            for rec in multi_level_recommendations.get("function_level", []):
                f.write(f"函数: {rec['function']} ({rec['file']})\n")
                f.write("推荐的测试用例:\n")
                for i, tc in enumerate(rec.get("test_cases", []), 1):
                    f.write(f"  {i}. {tc['component_name']} ({tc['file_path']})\n")
                    f.write(f"     摘要: {tc['summary'][:100]}...\n")
                f.write("\n")
            
            # 2. API接口级别推荐
            f.write("\n【API接口级别推荐】\n")
            f.write("-" * 80)
            f.write("\n")
            for rec in multi_level_recommendations.get("api_level", []):
                f.write(f"API路径: {rec['api_path']}\n")
                f.write(f"相关函数: {', '.join(rec.get('related_functions', []))}\n")
                f.write("推荐的测试用例:\n")
                for i, tc in enumerate(rec.get("test_cases", []), 1):
                    f.write(f"  {i}. {tc['component_name']} ({tc['file_path']})\n")
                    f.write(f"     摘要: {tc['summary'][:100]}...\n")
                    if tc.get("api_paths"):
                        f.write(f"     API路径: {', '.join(tc['api_paths']) if isinstance(tc['api_paths'], list) else tc['api_paths']}\n")
                f.write("\n")
            
            # 3. 业务场景级别推荐
            f.write("\n【业务场景级别推荐】\n")
            f.write("-" * 80)
            f.write("\n")
            for rec in multi_level_recommendations.get("scenario_level", []):
                f.write(f"场景: {rec['title']}\n")
                f.write(f"优先级: {rec['priority']}, 类别: {rec['category']}\n")
                f.write(f"描述: {rec['description'][:200]}...\n")
                if rec.get("steps"):
                    f.write("测试步骤:\n")
                    for step in rec["steps"][:5]:
                        f.write(f"  - {step}\n")
                if rec.get("related_functions"):
                    f.write(f"相关函数: {', '.join(rec['related_functions'])}\n")
                f.write("\n")
            
            # 4. 跨模块链路级别推荐
            f.write("\n【跨模块链路级别推荐】\n")
            f.write("-" * 80)
            f.write("\n")
            for rec in multi_level_recommendations.get("chain_level", []):
                f.write(f"链路: {rec['title']}\n")
                f.write(f"风险级别: {rec['risk_level']}\n")
                f.write(f"涉及模块: {', '.join(rec.get('modules_involved', []))}\n")
                if rec.get("chain_flow"):
                    f.write("链路流程:\n")
                    for flow in rec["chain_flow"][:3]:
                        f.write(f"  - {flow}\n")
                if rec.get("validation_points"):
                    f.write("验证点:\n")
                    for point in rec["validation_points"][:3]:
                        f.write(f"  - {point[:100]}...\n")
                if rec.get("validation_methods"):
                    f.write("验证方法:\n")
                    for method in rec["validation_methods"][:3]:
                        f.write(f"  - {method}\n")
                f.write("\n")
        
        elif recommendations:
            f.write("\n\n")
            f.write("=" * 80)
            f.write("\n测试用例推荐详情\n")
            f.write("=" * 80)
            f.write("\n\n")
            
            # 写入推荐详情
            for rec in recommendations.get("write_list_recommendations", []):
                f.write(f"文件: {rec['file']}\n")
                f.write(f"函数: {rec['function']}\n")
                f.write(f"推荐理由: {rec['recommendation_reason']}\n")
                f.write("推荐的测试用例:\n")
                for i, tc in enumerate(rec.get("recommended_test_cases", []), 1):
                    f.write(f"  {i}. {tc['component_name']} ({tc['file_path']})\n")
                    f.write(f"     摘要: {tc['summary'][:100]}...\n")
                    if tc.get("risk_tags"):
                        f.write(f"     风险标签: {', '.join(tc['risk_tags'])}\n")
                f.write("\n")
    
    logger.info("\n" + "=" * 80)
    logger.info("分析完成！")
    logger.info("=" * 80)
    logger.info(f"📄 输出文件:")
    logger.info(f"  - {output_path}")
    logger.info(f"  - {text_path}")
    logger.info("=" * 80)


if __name__ == "__main__":
    main()

