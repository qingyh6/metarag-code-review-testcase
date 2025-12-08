#!/usr/bin/env python3
"""
根据PR调用链分析推荐测试用例
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.testcase_kb.testcase_recommender import TestCaseRecommender

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="根据PR调用链分析推荐测试用例",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 构建向量库并推荐测试用例
  python scripts/recommend_test_cases.py \\
      --kb-path ./test_case_kb/kb.json \\
      --call-chains ./pr_analysis_output/pr_change_lists_with_chains.json \\
      --output ./test_recommendations.json

  # 使用已存在的向量库
  python scripts/recommend_test_cases.py \\
      --kb-path ./test_case_kb/kb.json \\
      --call-chains ./pr_analysis_output/pr_change_lists_with_chains.json \\
      --vector-store ./chroma_db_testcase \\
      --load-vector-store \\
      --output ./test_recommendations.json
        """,
    )

    parser.add_argument(
        "--kb-path",
        type=str,
        required=True,
        help="测试用例知识库JSON文件路径",
    )

    parser.add_argument(
        "--call-chains",
        type=str,
        required=True,
        help="调用链分析结果JSON文件路径（pr_change_lists_with_chains.json）",
    )

    parser.add_argument(
        "--output",
        type=str,
        default="./test_recommendations.json",
        help="输出文件路径（默认: ./test_recommendations.json）",
    )

    parser.add_argument(
        "--vector-store",
        type=str,
        default="./chroma_db_testcase",
        help="向量库路径（默认: ./chroma_db_testcase）",
    )

    parser.add_argument(
        "--load-vector-store",
        action="store_true",
        help="加载已存在的向量库（不重新构建）",
    )

    parser.add_argument(
        "--build-vector-store",
        action="store_true",
        help="构建向量库（如果不存在）",
    )

    parser.add_argument(
        "--clear-vector-store",
        action="store_true",
        help="清除现有向量库后重新构建",
    )

    parser.add_argument(
        "--top-k",
        type=int,
        default=10,
        help="每个函数推荐的最大测试用例数（默认: 10）",
    )

    parser.add_argument(
        "--embedding-type",
        type=str,
        default="auto",
        choices=["auto", "openai", "huggingface"],
        help="Embedding类型（默认: auto）",
    )

    return parser.parse_args()


def main() -> None:
    args = parse_args()

    # 检查文件是否存在
    kb_path = Path(args.kb_path)
    if not kb_path.exists():
        logger.error("知识库文件不存在: %s", kb_path)
        sys.exit(1)

    call_chains_path = Path(args.call_chains)
    if not call_chains_path.exists():
        logger.error("调用链文件不存在: %s", call_chains_path)
        sys.exit(1)

    # 加载调用链数据
    logger.info("加载调用链数据: %s", call_chains_path)
    with open(call_chains_path, "r", encoding="utf-8") as f:
        call_chains_data = json.load(f)

    # 创建推荐器
    recommender = TestCaseRecommender(
        kb_path=kb_path,
        vector_store_path=Path(args.vector_store),
        embedding_type=args.embedding_type,
    )

    # 处理向量库
    vector_store_path = Path(args.vector_store)
    if args.load_vector_store:
        # 加载已存在的向量库
        logger.info("加载向量库: %s", vector_store_path)
        recommender.load_vector_store()
    elif args.build_vector_store or not vector_store_path.exists():
        # 构建向量库
        logger.info("构建向量库: %s", vector_store_path)
        recommender.build_vector_store(clear_existing=args.clear_vector_store)
    else:
        # 尝试加载，如果不存在则构建
        try:
            logger.info("尝试加载向量库: %s", vector_store_path)
            recommender.load_vector_store()
        except ValueError:
            logger.info("向量库不存在，开始构建...")
            recommender.build_vector_store(clear_existing=args.clear_vector_store)

    # 推荐测试用例
    logger.info("开始推荐测试用例...")
    recommendations = recommender.recommend_test_cases(
        call_chains_data=call_chains_data,
        top_k=args.top_k,
    )

    # 保存结果
    output_path = Path(args.output)
    recommender.save_recommendations(recommendations, output_path)

    # 输出摘要
    summary = recommendations.get("summary", {})
    print("\n" + "=" * 80)
    print("测试用例推荐完成")
    print("=" * 80)
    print(f"\n📊 统计信息:")
    print(f"  总函数数: {summary.get('total_functions', 0)}")
    print(f"  推荐数: {summary.get('total_recommendations', 0)}")
    print(f"    - 修改的函数: {summary.get('write_list_functions', 0)}")
    print(f"    - 受影响的函数: {summary.get('read_list_functions', 0)}")
    print(f"\n📄 输出文件:")
    print(f"  - {output_path}")
    print(f"  - {output_path.with_suffix('.txt')}")
    print("\n" + "=" * 80)


if __name__ == "__main__":
    main()






























