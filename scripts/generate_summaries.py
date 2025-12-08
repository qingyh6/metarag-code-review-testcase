#!/usr/bin/env python3
"""
批量生成代码库摘要的命令行工具
"""

import sys
import argparse
from pathlib import Path

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from src.preprocessor.batch_processor import BatchProcessor
from src.utils.github_repo import resolve_repo_path
from config.settings import settings


def main():
    parser = argparse.ArgumentParser(
        description="为代码库生成摘要文件（离线预处理）"
    )
    
    parser.add_argument(
        "repo_path",
        type=str,
        help="代码库根路径或GitHub仓库URL（如: https://github.com/owner/repo）"
    )
    
    parser.add_argument(
        "--branch",
        type=str,
        default=None,
        help="GitHub仓库分支（仅当使用GitHub URL时有效）"
    )
    
    parser.add_argument(
        "--keep-clone",
        action="store_true",
        help="保留克隆的GitHub仓库（默认处理完成后会清理）"
    )
    
    parser.add_argument(
        "--output-dir",
        type=str,
        default=settings.SUMMARY_OUTPUT_DIR,
        help=f"摘要文件输出目录（默认: {settings.SUMMARY_OUTPUT_DIR}）"
    )
    
    parser.add_argument(
        "--model",
        type=str,
        default=settings.DEFAULT_MODEL,
        help=f"豆包模型名称/推理接入点ID（默认: {settings.DEFAULT_MODEL}）"
    )
    
    parser.add_argument(
        "--base-url",
        type=str,
        default=settings.OPENAI_BASE_URL,
        help=f"API基础URL（默认: {settings.OPENAI_BASE_URL}）"
    )
    
    parser.add_argument(
        "--api-key",
        type=str,
        default=None,
        help="API密钥（如果不提供，从环境变量OPENAI_API_KEY读取）"
    )
    
    parser.add_argument(
        "--exclude-dirs",
        type=str,
        nargs="+",
        default=settings.DEFAULT_EXCLUDE_DIRS,
        help="要排除的目录列表"
    )
    
    parser.add_argument(
        "--exclude-files",
        type=str,
        nargs="+",
        default=settings.DEFAULT_EXCLUDE_FILES,
        help="要排除的文件列表"
    )
    
    parser.add_argument(
        "--extensions",
        type=str,
        nargs="+",
        default=settings.SUPPORTED_EXTENSIONS,
        help=f"支持的文件扩展名（默认: {settings.SUPPORTED_EXTENSIONS}）"
    )
    
    args = parser.parse_args()
    
    # 验证配置
    try:
        settings.validate()
    except ValueError as e:
        print(f"配置错误: {e}")
        print("\n请设置环境变量:")
        print("  export OPENAI_API_KEY='your-openai-api-key'")
        sys.exit(1)
    
    # 解析仓库路径或URL
    print(f"解析仓库路径: {args.repo_path}")
    try:
        actual_repo_path, is_cloned = resolve_repo_path(
            args.repo_path,
            cleanup=not args.keep_clone,
            branch=args.branch
        )
        
        if is_cloned:
            print(f"✓ 已从GitHub克隆仓库到: {actual_repo_path}")
            if args.keep_clone:
                print(f"  注意: 仓库将保留在 {actual_repo_path}")
            else:
                print(f"  注意: 处理完成后将自动清理临时仓库")
    except Exception as e:
        print(f"✗ 解析仓库路径失败: {e}")
        sys.exit(1)
    
    # 创建批量处理器
    processor = BatchProcessor(
        output_dir=args.output_dir,
        model_name=args.model,
        supported_extensions=args.extensions,
        base_url=args.base_url,
        api_key=args.api_key
    )
    
    # 处理代码库
    print(f"\n开始处理代码库: {actual_repo_path}")
    print(f"输出目录: {args.output_dir}")
    print(f"使用模型（豆包）: {args.model}")
    print(f"API基础URL: {args.base_url}")
    print(f"排除目录: {args.exclude_dirs}")
    print(f"排除文件: {args.exclude_files}")
    print(f"支持扩展名: {args.extensions}")
    print("-" * 60)
    
    try:
        failed_files = processor.process_repository(
            repo_path=str(actual_repo_path),
            exclude_dirs=args.exclude_dirs,
            exclude_files=args.exclude_files
        )
        
        if failed_files:
            print(f"\n警告: {len(failed_files)} 个文件处理失败")
            sys.exit(1)
        else:
            print("\n所有文件处理成功！")
            if is_cloned and not args.keep_clone:
                print("正在清理临时仓库...")
            sys.exit(0)
            
    except KeyboardInterrupt:
        print("\n\n用户中断处理")
        if is_cloned and not args.keep_clone:
            print("正在清理临时仓库...")
        sys.exit(130)
    except Exception as e:
        print(f"\n处理过程中出错: {e}")
        import traceback
        traceback.print_exc()
        if is_cloned and not args.keep_clone:
            print("正在清理临时仓库...")
        sys.exit(1)


if __name__ == "__main__":
    main()

