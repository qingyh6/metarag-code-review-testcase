#!/usr/bin/env python3
"""
分析PR变更并生成read_list、write_list和new_list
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

from config.settings import settings
from src.pr_analyzer import PRChangeAnalyzer
from src.pr_analyzer.vcs_services import get_github_pr_changes
from src.utils.github_repo import GitHubRepoHandler, resolve_repo_path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="分析PR变更并生成read_list、write_list和new_list",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 从PR URL分析（自动从PR URL解析仓库）
  python scripts/analyze_pr.py --pr-url https://github.com/owner/repo/pull/123

  # 从PR URL分析（指定本地仓库路径）
  python scripts/analyze_pr.py --pr-url https://github.com/owner/repo/pull/123 --repo-path /path/to/repo

  # 从分支对比分析（需要指定仓库路径）
  python scripts/analyze_pr.py --base-branch main --feature-branch feature/new-feature --repo-path /path/to/repo

  # 指定输出目录
  python scripts/analyze_pr.py --pr-url https://github.com/owner/repo/pull/123 --output-dir ./output
        """,
    )
    
    # PR分析方式（二选一）
    pr_group = parser.add_mutually_exclusive_group(required=True)
    pr_group.add_argument(
        "--pr-url",
        type=str,
        help="PR链接，例如 https://github.com/owner/repo/pull/123",
    )
    pr_group.add_argument(
        "--base-branch",
        type=str,
        help="基础分支（与--feature-branch一起使用）",
    )
    
    parser.add_argument(
        "--feature-branch",
        type=str,
        help="功能分支（与--base-branch一起使用）",
    )
    
    # 仓库路径（如果提供PR URL则自动从PR URL解析，否则必需）
    parser.add_argument(
        "--repo-path",
        type=str,
        required=False,
        help="仓库本地路径或GitHub URL（如果提供--pr-url则可选，会自动从PR URL解析）",
    )
    
    # 输出目录
    parser.add_argument(
        "--output-dir",
        type=str,
        default="./pr_analysis_output",
        help="输出目录（默认: ./pr_analysis_output）",
    )
    
    # 排除选项
    parser.add_argument(
        "--exclude-dirs",
        type=str,
        nargs="+",
        default=[".git", "__pycache__", "node_modules", ".venv", "venv"],
        help="排除的目录列表",
    )
    
    parser.add_argument(
        "--exclude-files",
        type=str,
        nargs="+",
        default=[],
        help="排除的文件列表",
    )
    
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    
    # 解析仓库路径
    repo_path_str = args.repo_path
    
    # 如果提供了PR URL但没有提供repo-path，从PR URL解析
    if args.pr_url and not repo_path_str:
        try:
            # 从PR URL解析仓库信息
            owner, repo_name, _ = PRChangeAnalyzer._parse_pr_url_static(args.pr_url)
            repo_path_str = f"https://github.com/{owner}/{repo_name}"
            logger.info("从PR URL自动解析仓库: %s", repo_path_str)
        except Exception as e:
            logger.error("无法从PR URL解析仓库信息: %s", e)
            logger.error("请提供--repo-path参数")
            sys.exit(1)
    elif not repo_path_str:
        # 如果使用分支对比但没有提供repo-path，报错
        logger.error("使用--base-branch和--feature-branch时必须提供--repo-path参数")
        sys.exit(1)
    
    # 解析仓库路径
    try:
        repo_path, is_cloned = resolve_repo_path(repo_path_str, cleanup=False)
        repo_path = Path(repo_path).resolve()
        logger.info("使用仓库路径: %s", repo_path)
    except Exception as e:
        logger.error("解析仓库路径失败: %s", e)
        sys.exit(1)
    
    # 创建输出目录
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    logger.info("输出目录: %s", output_dir)
    
    try:
        # 创建分析器
        analyzer = PRChangeAnalyzer(
            repo_path=repo_path,
            exclude_dirs=args.exclude_dirs,
            exclude_files=args.exclude_files,
        )
        
        # 分析PR
        if args.pr_url:
            result = analyzer.analyze_pr_from_url(args.pr_url, output_dir)
        elif args.base_branch and args.feature_branch:
            result = analyzer.analyze_pr_from_branch(args.base_branch, args.feature_branch, output_dir)
        else:
            logger.error("必须提供--pr-url或--base-branch和--feature-branch")
            sys.exit(1)

        # 如果是通过 PR URL 分析，并且是 GitHub 仓库，尝试额外生成「变更上下文」文件
        context_file_path = None
        if args.pr_url:
            try:
                owner, repo_name, pr_number = PRChangeAnalyzer._parse_pr_url_static(args.pr_url)
                github_token = getattr(settings, "GITHUB_TOKEN", "") or None
                if not github_token:
                    logger.warning("未在 settings.GITHUB_TOKEN 中检测到令牌，将无法通过 GitHub API 生成变更上下文文件。")
                else:
                    logger.info("通过 GitHub API 获取 PR 变更的结构化上下文数据...")
                    structured_changes = get_github_pr_changes(owner, repo_name, int(pr_number), github_token)
                    if structured_changes is not None:
                        context_file_path = output_dir / "pr_change_context.json"
                        with context_file_path.open("w", encoding="utf-8") as f:
                            json.dump(structured_changes, f, ensure_ascii=False, indent=2)
                        logger.info("已生成变更上下文文件: %s", context_file_path)
                    else:
                        logger.warning("GitHub API 未返回有效的变更上下文数据，跳过生成上下文文件。")
            except Exception as e:
                logger.warning("生成变更上下文文件失败（不影响主分析流程）: %s", e, exc_info=True)

        # 输出结果
        print("\n" + "=" * 60)
        print("PR分析完成")
        print("=" * 60)
        print(f"\n📁 输出目录: {output_dir}")
        print(f"\n📊 分析结果:")
        print(f"  - read_list:  {len(result['read_list'])} 个文件")
        print(f"  - write_list: {len(result['write_list'])} 个文件")
        print(f"  - new_list:   {len(result['new_list'])} 个文件")
        print(f"\n📄 生成的文件:")
        print(f"  - {output_dir / 'read_list.txt'}")
        print(f"  - {output_dir / 'write_list.txt'}")
        print(f"  - {output_dir / 'new_list.txt'}")
        print(f"  - {output_dir / 'pr_change_lists.json'}")
        print(f"  - {output_dir / 'pr_change_lists_with_chains.json'} ⭐ (用于下一步分析)")
        if args.pr_url:
            if context_file_path:
                print(f"  - {context_file_path} ⭐ (PR 变更代码的具体上下文)")
            else:
                print("  - (未生成 pr_change_context.json：可能缺少 GITHUB_TOKEN 或 GitHub API 调用失败)")
        
        if result['read_list']:
            print(f"\n📖 read_list (前10个):")
            for file_path in result['read_list'][:10]:
                print(f"    - {file_path}")
            if len(result['read_list']) > 10:
                print(f"    ... 还有 {len(result['read_list']) - 10} 个文件")
        
        if result['write_list']:
            print(f"\n✏️  write_list (前10个):")
            for file_path in result['write_list'][:10]:
                print(f"    - {file_path}")
            if len(result['write_list']) > 10:
                print(f"    ... 还有 {len(result['write_list']) - 10} 个文件")
        
        if result['new_list']:
            print(f"\n🆕 new_list (前10个):")
            for file_path in result['new_list'][:10]:
                print(f"    - {file_path}")
            if len(result['new_list']) > 10:
                print(f"    ... 还有 {len(result['new_list']) - 10} 个文件")
        
        print("\n" + "=" * 60)
        print("\n💡 下一步操作:")
        print("  使用以下命令进行变更影响分析和测试用例推荐:")
        print(f"  python scripts/analyze_change_impact.py \\")
        print(f"      --call-chains {output_dir / 'pr_change_lists_with_chains.json'} \\")
        print(f"      --kb-path ./test_case_kb/your_repo_test_case_kb.json \\")
        print(f"      --repo-root {args.pr_url if args.pr_url else repo_path} \\")
        print(f"      --output ./change_impact_analysis.json \\")
        print(f"      --ast-fingerprint-match")
        print("=" * 60)
        
    except Exception as e:
        logger.error("分析PR失败: %s", e, exc_info=True)
        sys.exit(1)
    finally:
        # 如果是克隆的仓库，可以选择清理
        # 这里不自动清理，让用户决定
        pass


if __name__ == "__main__":
    main()

