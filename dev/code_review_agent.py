import difflib
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Literal, Optional, TypedDict

from langgraph.constants import END
from langgraph.graph import StateGraph

from .code_analyzer import (
    CodeAnalyzer,
    CodeIssues,
    CodeVulnerabilities,
    CodePerformance,
    FileChangeContext,
)
try:
    # 真实环境下可提供 CodeUp 客户端；本地 demo 允许缺失
    from codeup_client import AliyunCodeupClient, MergeRequestModal  # type: ignore
except Exception:  # pragma: no cover
    AliyunCodeupClient = None  # type: ignore
    MergeRequestModal = None  # type: ignore

logger = logging.getLogger(__name__)


class AgentState(TypedDict, total=False):
    pr_id: str
    pr_info: Optional[MergeRequestModal]
    file_changes: List[FileChangeContext]
    quality_issues: CodeIssues
    vulnerabilities: CodeVulnerabilities
    performance: CodePerformance
    avg_score: int
    approval_status: Literal["APPROVED", "REJECTED", "NEEDS_WORK"]
    suggestions: List[str]
    test_coverage: float
    review_payload: str


class CodeReviewAgent:
    """AI代码审核工作流"""

    def __init__(
        self,
        codeup_client: Optional[AliyunCodeupClient],
        code_analyzer: CodeAnalyzer,
        change_list_path: Optional[str] = None,
        summary_dir: Optional[str] = None,
        main_branch_dir: Optional[str] = None,
        pr_branch_dir: Optional[str] = None,
    ):
        self.codeup_client = codeup_client
        self.code_analyzer = code_analyzer
        self.change_list_path = Path(
            change_list_path
            or "/root/ai/metarag-code-review/pr_analysis_output/pr_change_lists_with_chains.json"
        )
        self.summary_dir = Path(
            summary_dir or "/root/ai/metarag-code-review/summaries/pr_test"
        )
        self.main_branch_dir = Path(
            main_branch_dir or "/root/ai/metarag-code-review/repo/pr_request/main_branch"
        )
        self.pr_branch_dir = Path(
            pr_branch_dir or "/root/ai/metarag-code-review/repo/pr_request/pr_branch"
        )
        self._file_changes_cache: Optional[List[FileChangeContext]] = None
        self.workflow = self._create_workflow()

    def _create_workflow(self):
        """创建LangGraph工作流"""
        workflow = StateGraph(AgentState)

        # 定义节点
        workflow.add_node("fetch_pr", self.fetch_pr_node)
        workflow.add_node("analyze_changes", self.analyze_changes_node)
        workflow.add_node("code_quality_check", self.code_quality_check_node)
        workflow.add_node("security_scan", self.security_scan_node)
        workflow.add_node("performance_analysis", self.performance_analysis_node)
        workflow.add_node("generate_report", self.generate_report_node)
        workflow.add_node("post_comments", self.post_comments_node)

        # 定义边
        workflow.add_edge("fetch_pr", "analyze_changes")
        workflow.add_edge("analyze_changes", "code_quality_check")
        workflow.add_edge("code_quality_check", "security_scan")
        workflow.add_edge("security_scan", "performance_analysis")
        workflow.add_edge("performance_analysis", "generate_report")
        workflow.add_edge("generate_report", "post_comments")
        workflow.add_edge("post_comments", END)

        # 设置入口点
        workflow.set_entry_point("fetch_pr")
        return workflow.compile()

    async def fetch_pr_node(self, state: AgentState):
        """获取PR信息节点"""
        pr_id = state.get("pr_id")
        if self.codeup_client and pr_id:
            logger.info(f"获取PR信息: {pr_id}")
            pr_info = self.codeup_client.get_change_reuqest(pr_id)
        else:
            logger.info("未配置CodeUp客户端，直接使用本地分析数据")
            pr_info = None

        file_changes = self._load_file_changes()
        return {"pr_info": pr_info, "file_changes": file_changes}

    async def analyze_changes_node(self, state: AgentState):
        """分析变更节点"""
        # 变更信息已通过离线分析获得，此处直接跳过
        logger.info("使用预处理的变更列表，无需重新diff")
        return {}

    async def code_quality_check_node(self, state: AgentState):
        """代码质量检查节点"""
        logger.info("执行代码质量检查")
        file_changes = state.get("file_changes") or self._load_file_changes()
        review_payload = state.get("review_payload") or self.code_analyzer.build_review_payload(file_changes)
        quality_issues = await self.code_analyzer.analyze_code_quality(review_payload)
        return {"quality_issues": quality_issues, "review_payload": review_payload}

    async def security_scan_node(self, state: AgentState):
        """安全扫描节点"""
        logger.info("执行安全扫描")
        file_changes = state.get("file_changes") or self._load_file_changes()
        review_payload = state.get("review_payload") or self.code_analyzer.build_review_payload(file_changes)
        vulnerabilities = await self.code_analyzer.detect_security_vulnerabilities(review_payload)
        return {"vulnerabilities": vulnerabilities, "review_payload": review_payload}

    async def performance_analysis_node(self, state: Dict[str, Any]):
        """性能分析节点"""
        logger.info("执行性能分析")
        file_changes = state.get("file_changes") or self._load_file_changes()
        review_payload = state.get("review_payload") or self.code_analyzer.build_review_payload(file_changes)
        performance = await self.code_analyzer.analyze_performance(review_payload)
        return {"performance": performance, "review_payload": review_payload}

    async def generate_report_node(self, state: AgentState) -> Dict[str, Any]:
        """生成报告节点"""
        logger.info("生成审核报告")
        # 汇总所有分析结果
        quality_issues: CodeIssues = state["quality_issues"]
        code_risks: CodeVulnerabilities = state["vulnerabilities"]
        code_performance: CodePerformance = state["performance"]

        # 计算总体评分
        avg_quality_score = (quality_issues.score + code_risks.score + code_performance.score) / 3

        # 确定审核状态
        critical_issues = len([r for r in code_risks.vulnerabilities if r.severity == 'high'])
        # 如果存在严重风险问题，则拒绝PR
        if critical_issues > 0:
            approval_status = "REJECTED"
        # 如果平均分数小于60分，则认为需要修正
        elif avg_quality_score < 60:
            approval_status = "NEEDS_WORK"
        else:
            approval_status = "APPROVED"

        # 生成建议
        suggestions = self._generate_suggestions(quality_issues, code_risks, code_performance)

        return {
            "approval_status": approval_status,
            "avg_score": int(avg_quality_score),
            "suggestions": suggestions,
            "test_coverage": 0.0,  # 可以集成测试覆盖率工具
        }

    async def post_comments_node(self, state: AgentState):
        """发布评论节点"""
        logger.info("发布审核评论")

        if not self.codeup_client:
            logger.info("未配置CodeUp客户端，跳过在线评论发布。")
            return state

        pr_id = state.get('pr_id')
        if not pr_id:
            logger.warning("缺少PR ID，无法发布评论。")
            return state

        # 生成主评论
        main_comment = self._generate_main_comment(state)

        quality_issues: CodeIssues = state['quality_issues']
        vulnerabilities: CodeVulnerabilities = state['vulnerabilities']
        performance_issues: CodePerformance = state['performance']

        # 发布主评论
        self.codeup_client.mr_comment(pr_id, main_comment)

        # 发布具体文件的评论
        for issue in quality_issues.issues:
            if issue.line_number:
                self.codeup_client.mr_comment(
                    pr_id,
                    f"文件名：{issue.filename} \n问题描述：{issue.description} \n行号：{issue.line_number}",
                )
        # 发布安全风险评论
        for risk in vulnerabilities.vulnerabilities:
            if risk.line_number:
                severity_emoji = "🚨" if risk.severity == 'high' else "⚠️"
                self.codeup_client.mr_comment(
                    pr_id,
                    f"{severity_emoji} 安全风险：{risk.description} \n文件名：{risk.filename} \n行号：{risk.line_number}",
                )
        for performance in performance_issues.performance_issues:
            if performance.line_number:
                self.codeup_client.mr_comment(
                    pr_id,
                    f"性能问题：{performance.description} \n文件名：{performance.filename} \n行号：{performance.line_number}",
                )

        return state

    def _should_review_file(self, file_path: str) -> bool:
        """判断是否需要审核文件"""
        # 排除不需要审核的文件
        exclude_patterns = [
            '.git/',
            'node_modules/',
            '.DS_Store',
            '*.log',
            '*.tmp',
            '*.cache'
        ]

        for pattern in exclude_patterns:
            if pattern in file_path:
                return False

        # 只审核代码文件
        code_extensions = ['.py', '.js']
        return any(file_path.endswith(ext) for ext in code_extensions)

    def _generate_suggestions(self, quality_issues: CodeIssues, code_risks: CodeVulnerabilities, code_performance: CodePerformance) -> List[str]:
        """生成改进建议"""
        suggestions = []
        if quality_issues.issues:
            suggestions.append("建议优化代码质量，提高可读性和维护性")

        if code_risks.vulnerabilities:
            high_risk_count = len([r for r in code_risks.vulnerabilities if r.severity == 'high'])
            if high_risk_count > 0:
                suggestions.append(f"发现{high_risk_count}个高风险安全问题，建议立即修复")

        if code_performance.performance_issues:
            suggestions.append("建议优化性能相关代码，提高执行效率")

        return suggestions

    def _generate_main_comment(self, state: AgentState) -> str:
        """生成主评论"""
        status_emoji = {
            "APPROVED": "✅",
            "NEEDS_WORK": "⚠️",
            "REJECTED": "❌"
        }

        approval_status = state['approval_status']
        score = state['avg_score']
        quality_issues: CodeIssues = state['quality_issues']
        vulnerabilities: CodeVulnerabilities = state['vulnerabilities']
        performance: CodePerformance = state['performance']
        suggestions = state['suggestions']
        emoji = status_emoji.get(approval_status, "ℹ️")

        comment = f"""
                ## {emoji} AI代码审核报告
            
                **审核状态**: {approval_status}  
                **总体评分**: {score}/100  
            
                ### 📊 审核统计
                - 质量问题: {len(quality_issues.issues)}个
                - 安全风险: {len(vulnerabilities.vulnerabilities)}个
                - 性能问题: {len(performance.performance_issues)}个
            
                ### 🔍 主要问题
                """
        # 添加主要问题
        for i, issue in enumerate(quality_issues.issues[:5]):  # 只显示前5个问题
            comment += f"{i + 1}. **{issue.filename}**: {issue.description}\n"

        if len(quality_issues.issues) > 5:
            comment += f"...还有{len(quality_issues.issues) - 5}个问题，请查看详细评论\n"

        # 添加安全风险
        if vulnerabilities.vulnerabilities:
            comment += "\n### 🚨 安全风险\n"
            for risk in vulnerabilities.vulnerabilities[:5]:
                comment += f"- **{risk.filename}**: {risk.description} (严重程度: {risk.severity})\n"

        # 添加改进建议
        if suggestions:
            comment += "\n### 💡 改进建议\n"
            for suggestion in suggestions:
                comment += f"- {suggestion}\n"

        comment += f"\n---\n*本报告由AI代码审核系统生成于 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*"

        return comment

    def _load_file_changes(self) -> List[FileChangeContext]:
        """读取离线分析结果并补充代码Diff与摘要"""
        if self._file_changes_cache is not None:
            return self._file_changes_cache

        changes_metadata = self._read_change_metadata()
        file_changes: List[FileChangeContext] = []
        for meta in changes_metadata:
            relative_path = meta.get("file")
            if not relative_path:
                continue

            summary_doc = self._load_summary_document(relative_path)
            summary_text = self._compose_summary_text(summary_doc)
            functions = self._augment_function_descriptions(meta.get("modified_functions", []), summary_doc)
            diff_text = self._build_diff(relative_path)

            file_changes.append(
                {
                    "file": relative_path,
                    "summary": summary_text,
                    "modified_functions": functions,
                    "diff": diff_text,
                }
            )

        self._file_changes_cache = file_changes
        return file_changes

    def _read_change_metadata(self) -> List[Dict[str, Any]]:
        if not self.change_list_path.exists():
            logger.warning("未找到变更列表文件：%s", self.change_list_path)
            return []
        with self.change_list_path.open("r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data.get("write_list_with_chains", [])

    def _load_summary_document(self, relative_path: str) -> Dict[str, Any]:
        summary_file = self.summary_dir / f"{Path(relative_path).stem}.summary.json"
        if not summary_file.exists():
            logger.warning("未找到摘要文件：%s", summary_file)
            return {}
        with summary_file.open("r", encoding="utf-8") as fp:
            return json.load(fp)

    def _compose_summary_text(self, summary_doc: Dict[str, Any]) -> str:
        summaries = []
        if summary_doc.get("file_summary"):
            summaries.append(summary_doc["file_summary"])
        if summary_doc.get("main_code_summary"):
            summaries.append(summary_doc["main_code_summary"])
        return "\n".join(summaries)

    def _augment_function_descriptions(
        self, functions: List[Dict[str, Any]], summary_doc: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        summary_map = {}
        for item in summary_doc.get("items", []):
            func_summary = item.get("function_summary")
            if func_summary and func_summary.get("name"):
                summary_map[func_summary["name"]] = func_summary.get("summary")

        enriched: List[Dict[str, Any]] = []
        for func in functions:
            func_copy = dict(func)
            name = func_copy.get("function")
            if name and summary_map.get(name):
                func_copy["description"] = summary_map[name]
            enriched.append(func_copy)
        return enriched

    def _build_diff(self, relative_path: str) -> str:
        main_file = self.main_branch_dir / relative_path
        pr_file = self.pr_branch_dir / relative_path

        if not pr_file.exists():
            logger.warning("PR分支缺少文件：%s", pr_file)
            return ""

        main_lines = []
        if main_file.exists():
            main_lines = main_file.read_text(encoding="utf-8").splitlines()
        pr_lines = pr_file.read_text(encoding="utf-8").splitlines()

        diff_lines = difflib.unified_diff(
            main_lines,
            pr_lines,
            fromfile=f"main/{relative_path}",
            tofile=f"pr/{relative_path}",
            lineterm="",
        )
        return "\n".join(diff_lines)
