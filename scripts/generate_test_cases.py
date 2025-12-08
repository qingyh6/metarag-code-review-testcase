#!/usr/bin/env python3
"""
生成测试用例脚本
基于变更影响分析文件生成详细的测试用例
"""

import argparse
import sys
from pathlib import Path

# 添加项目根目录到路径
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.utils.test_case_generator import TestCaseGenerator


def main():
    parser = argparse.ArgumentParser(
        description="基于变更影响分析生成测试用例",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 基本用法
  python scripts/generate_test_cases.py \\
      --analysis-file ./change_impact_analysis.json \\
      --output ./test_cases_output/test_cases.json

  # 指定LLM模型
  python scripts/generate_test_cases.py \\
      --analysis-file ./change_impact_analysis.json \\
      --output ./test_cases_output/test_cases.json \\
      --model doubao-seed-1-6-vision-250815
        """
    )
    
    parser.add_argument(
        "--analysis-file",
        type=str,
        required=True,
        help="变更影响分析文件路径（.txt 或 .json）"
    )
    
    parser.add_argument(
        "--output",
        type=str,
        default="./test_cases_output/test_cases.json",
        help="输出文件路径（默认: ./test_cases_output/test_cases.json）"
    )
    
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="LLM模型名称（可选，默认使用配置中的模型）"
    )
    
    args = parser.parse_args()
    
    # 检查分析文件是否存在
    analysis_file = Path(args.analysis_file)
    if not analysis_file.exists():
        print(f"❌ 错误: 分析文件不存在: {analysis_file}")
        sys.exit(1)
    
    print("=" * 80)
    print("测试用例生成工具")
    print("=" * 80)
    print()
    
    try:
        # 创建生成器
        print("📖 步骤 1/3: 加载变更影响分析文件...")
        generator = TestCaseGenerator(str(analysis_file), model_name=args.model)
        print(f"  ✅ 文件加载成功: {analysis_file}")
        print()
        
        # 生成测试用例
        print("🤖 步骤 2/3: 生成测试用例...")
        print("  - 生成单元测试...")
        print("  - 生成集成测试...")
        print("  - 生成异常测试...")
        print("  - 生成场景测试...")
        
        test_cases = generator.generate_test_cases()
        
        summary = test_cases["summary"]
        print(f"  ✅ 测试用例生成完成")
        print(f"  - 单元测试用例: {summary['total_unit_tests']} 个")
        print(f"  - 集成测试用例: {summary['total_integration_tests']} 个")
        print(f"  - 异常测试用例: {summary['total_exception_tests']} 个")
        print(f"  - 场景测试用例: {summary['total_scenario_tests']} 个")
        print()
        
        # 保存测试用例
        print("💾 步骤 3/3: 保存测试用例...")
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        
        generator.save_test_cases(str(output_path), test_cases)
        print(f"  ✅ 测试用例已保存")
        print(f"  - JSON格式: {output_path}")
        print(f"  - 文本格式: {output_path.with_suffix('.txt')}")
        print()
        
        print("=" * 80)
        print("完成")
        print("=" * 80)
        print()
        print(f"📁 输出文件:")
        print(f"  - {output_path}")
        print(f"  - {output_path.with_suffix('.txt')}")
        
    except KeyboardInterrupt:
        print("\n\n⚠️  用户中断")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ 错误: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()

