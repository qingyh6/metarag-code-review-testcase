#!/usr/bin/env python3
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.testcase_kb import generate_test_case_knowledge_base

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成分层测试用例知识库。")
    parser.add_argument("repo", help="本地路径或 GitHub 仓库地址，如 https://github.com/user/project")
    parser.add_argument("--branch", default='main', help="远程仓库分支")
    parser.add_argument("--keep-clone", action="store_true", help="对远程仓库生成知识库后保留临时克隆目录")
    parser.add_argument(
        "--reuse-summaries",
        action="store_true",
        help="复用已有摘要文件，避免重复调用模型（默认重新生成）",
    )
    parser.add_argument("--summary-root", default=None, help="摘要存储根目录，默认读取配置（./summaries）")
    parser.add_argument(
        "--pr-analysis-dir",
        default=None,
        help="PR分析结果目录，如果提供会复用其中的调用链和AST分析结果（默认读取配置 ./pr_analysis_output）",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="知识库 JSON 输出目录，默认写入 ./test_case_kb",
    )
    parser.add_argument(
        "--rule-config",
        default=None,
        help="自定义场景/标签/异常规则的 YAML 文件路径（默认读取 config/testcase_rules.yaml）",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    logger = logging.getLogger(__name__)
    logger.info("开始生成测试用例知识库...")
    logger.info("  仓库路径: %s", args.repo)
    logger.info("  摘要根目录: %s", args.summary_root or "使用默认配置")
    logger.info("  PR分析目录: %s", args.pr_analysis_dir or "使用默认配置或重新分析")
    logger.info("  复用摘要: %s", args.reuse_summaries)
    
    kb_path = generate_test_case_knowledge_base(
        args.repo,
        branch=args.branch,
        keep_clone=args.keep_clone,
        regenerate_summaries=not args.reuse_summaries,
        summary_root=args.summary_root,
        kb_output_dir=args.output_dir,
        rule_config_path=args.rule_config,
        pr_analysis_dir=args.pr_analysis_dir,
    )
    print(f"✅ 知识库已生成：{kb_path}")
    if Path(kb_path).exists():
        print("提示：可使用 examples/verify_testcase_kb.py 进行结构校验。")


if __name__ == "__main__":
    main()
