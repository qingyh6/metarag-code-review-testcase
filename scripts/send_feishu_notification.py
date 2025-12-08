#!/usr/bin/env python3
"""
发送飞书提测申请通知
读取变更影响分析文件，使用LLM优化后发送到飞书群组
"""

import argparse
import json
import sys
from pathlib import Path

# 添加项目根目录到路径
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.utils.feishu_notifier import FeishuNotifier
from src.utils.change_impact_parser import ChangeImpactParser
from src.utils.llm_optimizer import LLMOptimizer
from config.settings import settings


def main():
    parser = argparse.ArgumentParser(
        description="发送飞书提测申请通知",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 使用默认配置发送通知（Webhook URL从config/settings.py读取）
  python scripts/send_feishu_notification.py \\
      --analysis-file ./change_impact_analysis.txt \\
      --repository ai-code-review-helper \\
      --pr-title "功能优化:改进代码审查流程" \\
      --developer developer@example.com

  # 通过命令行参数指定飞书Webhook URL（覆盖配置文件）
  python scripts/send_feishu_notification.py \\
      --analysis-file ./change_impact_analysis.json \\
      --repository ai-code-review-helper \\
      --pr-title "订单模块重构" \\
      --developer developer@example.com \\
      --webhook-url https://open.feishu.cn/open-apis/bot/v2/hook/xxx

  # 禁用LLM优化（使用原始数据）
  python scripts/send_feishu_notification.py \\
      --analysis-file ./change_impact_analysis.txt \\
      --repository ai-code-review-helper \\
      --pr-title "功能优化" \\
      --developer developer@example.com \\
      --no-optimize
        """
    )
    
    parser.add_argument(
        "--analysis-file",
        type=str,
        required=True,
        help="变更影响分析文件路径（.txt 或 .json）"
    )
    
    parser.add_argument(
        "--repository",
        type=str,
        required=True,
        help="仓库名称"
    )
    
    parser.add_argument(
        "--pr-title",
        type=str,
        required=True,
        help="PR/MR标题"
    )
    
    parser.add_argument(
        "--developer",
        type=str,
        required=True,
        help="开发者邮箱"
    )
    
    parser.add_argument(
        "--webhook-url",
        type=str,
        default=None,
        help="飞书机器人Webhook URL（可选，默认从config/settings.py获取）"
    )
    
    parser.add_argument(
        "--pr-url",
        type=str,
        default=None,
        help="PR链接（可选）"
    )
    
    parser.add_argument(
        "--no-optimize",
        action="store_true",
        help="禁用LLM优化，直接使用原始数据"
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
    print("飞书提测申请通知发送工具")
    print("=" * 80)
    print()
    
    try:
        # 步骤1: 解析变更影响分析文件
        print("📖 步骤 1/4: 解析变更影响分析文件...")
        parser = ChangeImpactParser(str(analysis_file))
        summary = parser.get_summary()
        test_scopes = parser.get_test_scopes()
        core_functions = parser.get_core_functions()
        risks = parser.get_risks()
        risk_level, risk_reason = parser.calculate_risk_level()
        
        print(f"  ✅ 解析完成")
        print(f"  - 修改文件数: {summary.get('total_modified_files', 0)}")
        print(f"  - 修改函数数: {summary.get('total_modified_functions', 0)}")
        print(f"  - 测试场景数: {len(test_scopes)}")
        print(f"  - 风险级别: {risk_level}")
        print()
        
        # 步骤2: LLM优化（可选）
        change_summary = f"本次变更涉及 {summary.get('total_modified_files', 0)} 个文件，{summary.get('total_modified_functions', 0)} 个函数的修改。"
        title = f"{args.repository} - {args.pr_title[:20]}"
        
        if not args.no_optimize:
            print("🤖 步骤 2/4: 使用LLM优化内容...")
            try:
                optimizer = LLMOptimizer(model_name=args.model)
                
                # 获取修改的函数列表
                if "impact_analysis" in parser.data:
                    modified_functions = parser.data["impact_analysis"].get("modified_functions", [])
                else:
                    modified_functions = []
                
                # 优化变更摘要
                print("  - 优化变更摘要...")
                change_summary = optimizer.optimize_change_summary(
                    change_summary,
                    modified_functions,
                    test_scopes
                )
                
                # 优化测试范围
                print("  - 优化测试范围...")
                test_scopes = optimizer.optimize_test_scopes(
                    test_scopes,
                    core_functions
                )
                
                # 优化风险描述
                print("  - 优化风险描述...")
                risks = optimizer.optimize_risks(risks, risk_level)
                
                # 生成标题
                print("  - 生成标题...")
                modified_files = [f.get("file", "") for f in modified_functions[:5]]
                title = optimizer.generate_title(
                    args.repository,
                    args.pr_title,
                    modified_files
                )
                
                print(f"  ✅ LLM优化完成")
                print()
            except Exception as e:
                print(f"  ⚠️  LLM优化失败: {e}，使用原始数据")
                print()
        else:
            print("⏭️  步骤 2/4: 跳过LLM优化（使用原始数据）")
            print()
        
        # 步骤3: 准备飞书消息
        print("📝 步骤 3/4: 准备飞书消息...")
        print(f"  - 标题: {title}")
        print(f"  - 仓库: {args.repository}")
        print(f"  - PR标题: {args.pr_title}")
        print(f"  - 开发者: {args.developer}")
        print(f"  - 风险级别: {risk_level}")
        print()
        
        # 步骤4: 发送飞书通知
        print("📤 步骤 4/4: 发送飞书通知...")
        notifier = FeishuNotifier(webhook_url=args.webhook_url)
        
        success = notifier.send_test_application(
            title=title,
            repository=args.repository,
            pr_title=args.pr_title,
            developer=args.developer,
            change_summary=change_summary,
            test_scopes=test_scopes,
            core_functions=core_functions,
            risks=risks,
            risk_level=risk_level,
            risk_reason=risk_reason,
            pr_url=args.pr_url
        )
        
        if success:
            print("  ✅ 飞书通知发送成功！")
            print()
            print("=" * 80)
            print("完成")
            print("=" * 80)
        else:
            print("  ❌ 飞书通知发送失败")
            sys.exit(1)
            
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

