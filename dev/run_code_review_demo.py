"""
简单脚本：在本地环境下验证 CodeReviewAgent/CodeAnalyzer 代码审查流程是否工作正常。

运行方式（在项目根目录）:
    python -m dev.run_code_review_demo

依赖前提：
    - 已安装 requirements.txt 中依赖
    - 环境变量 DASHSCOPE_APIKEY 已配置（用于调用 Qwen 模型）
    - pr_analysis_output/pr_change_lists_with_chains.json 与 summaries/pr_test/*.summary.json 已由上游流程生成
"""

import asyncio
import json
from pprint import pprint

from dev.code_analyzer import CodeAnalyzer
from dev.code_review_agent import CodeReviewAgent


async def run_review() -> None:
    """执行一次完整代码审查并打印关键结果"""
    analyzer = CodeAnalyzer()

    # 不依赖线上 CodeUp，全部走本地 JSON + 摘要
    agent = CodeReviewAgent(
        codeup_client=None,
        code_analyzer=analyzer,
    )

    # 初始状态：只需要一个虚拟 pr_id，实际不会用于网络请求
    init_state = {
        "pr_id": "local_demo",
    }

    print(">> 开始执行 AI 代码审查工作流 ...")
    final_state = await agent.workflow.ainvoke(init_state)

    print("\n>> 审查完成，核心结果：")
    print(f"- 审核状态: {final_state.get('approval_status')}")
    print(f"- 综合评分: {final_state.get('avg_score')}/100")
    print(f"- 质量问题数: {len(final_state['quality_issues'].issues)}")
    print(f"- 安全风险数: {len(final_state['vulnerabilities'].vulnerabilities)}")
    print(f"- 性能问题数: {len(final_state['performance'].performance_issues)}")

    print("\n>> 主要建议：")
    for s in final_state.get("suggestions", []):
        print(f"- {s}")

    # 打印一个示例问题，便于快速检查模型输出结构
    if final_state["quality_issues"].issues:
        print("\n>> 示例质量问题（第一个）：")
        sample_issue = final_state["quality_issues"].issues[0]
        pprint(json.loads(sample_issue.model_dump_json(ensure_ascii=False)))

    # 如需查看完整 review payload，可取消下面的注释
    # print("\n>> 审查上下文（截断显示前 2000 字符）：")
    # payload = final_state.get("review_payload", "")
    # print(payload[:2000])


def main() -> None:
    asyncio.run(run_review())


if __name__ == "__main__":
    main()


