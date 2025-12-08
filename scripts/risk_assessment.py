"""
轻量级风险评估引擎。

该脚本读取 `pr_analysis_output` 中的变更明细，结合 `summaries` 里的代码摘要，
在无需再次调用大模型的情况下生成可解释的风险列表、影响范围和回归建议。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings
from prompt.prompt_loader import get_prompt
from openai import OpenAI
from src.pr_analyzer.pr_analyzer import PRChangeAnalyzer


@dataclass
class RiskRule:
    label: str
    severity: str
    detail_hint: str
    keywords: Tuple[str, ...]


RISK_RULES: List[RiskRule] = [
    RiskRule(
        label="鉴权风控",
        severity="高",
        detail_hint="涉及令牌、权限或安全态势，需补充越权与token失效用例。",
        keywords=("auth", "token", "permission", "security", "session", "jwt"),
    ),
    RiskRule(
        label="数据一致性",
        severity="中",
        detail_hint="数据库或交易数据更新需验证边界条件、事务与回滚路径。",
        keywords=("database", "db", "storage", "repo", "dao", "model"),
    ),
    RiskRule(
        label="对外接口",
        severity="中",
        detail_hint="API/Controller 变更需验证契约兼容、错误码与限流逻辑。",
        keywords=("api", "controller", "handler", "webhook", "endpoint"),
    ),
    RiskRule(
        label="基础能力",
        severity="低",
        detail_hint="工具函数或公共模块需保持输入校验与缓存回退健壮性。",
        keywords=("util", "helper", "common", "format", "cache"),
    ),
]


logger = logging.getLogger(__name__)


def build_git_diff_review_prompts(diff_text: str) -> Dict[str, str]:
    """
    基于一段 git diff 文本，构造用于大模型审查的多维度提示词。
    模板内容在 prompt/prompt_templates.yaml 的 `risk_review` 中维护。
    """
    code_block = diff_text

    quality_template = get_prompt("risk_review", "quality")
    security_template = get_prompt("risk_review", "security")
    performance_template = get_prompt("risk_review", "performance")

    quality_prompt = quality_template.format(code=code_block)
    security_prompt = security_template.format(code=code_block)
    performance_prompt = performance_template.format(code=code_block)

    combined = (
        quality_prompt
        + "\n\n---\n\n"
        + security_prompt
        + "\n\n---\n\n"
        + performance_prompt
    )

    return {
        "quality_review": quality_prompt,
        "security_review": security_prompt,
        "performance_review": performance_prompt,
        "combined": combined,
    }


class RiskAssessmentEngine:
    """将 PR 变更与摘要数据融合，推演风险."""

    def __init__(
        self,
        pr_output_root: Optional[Path] = None,
        summary_root: Optional[Path] = None,
    ) -> None:
        self.pr_output_root = (pr_output_root or Path(settings.PR_ANALYSIS_OUTPUT_DIR)).resolve()
        self.summary_root = (summary_root or Path(settings.SUMMARY_OUTPUT_DIR)).resolve()

    # --- Public API -----------------------------------------------------
    def analyze_pr(self, pr_url: str) -> Dict[str, Any]:
        """对指定 PR URL 进行静态风险推理。"""
        owner, repo, pr_number = PRChangeAnalyzer._parse_pr_url_static(pr_url)

        change_dir = self._locate_pr_output(owner, repo, pr_number)
        change_data = self._load_change_data(change_dir)
        diff_contexts = self._load_diff_contexts(change_dir)

        summary_dir = self._locate_summary_dir(owner, repo)

        file_contexts = self._build_file_contexts(change_data, summary_dir, diff_contexts)
        if not file_contexts:
            return self._fallback_result("未检测到可用的修改函数，无法生成风险。")

        issues = self._compose_issues(file_contexts)
        impacts = self._compose_impacts(file_contexts)
        cases = self._compose_cases(file_contexts)
        #change_intent = self._compose_change_intent(owner, repo, pr_number, file_contexts)
        llm_risk_prompts = self._compose_llm_risk_prompts(change_data, diff_contexts)
        overall_issues = self._run_llm_risk_overview(llm_risk_prompts)

        return {
            "issues": issues,
            "overall_issues": overall_issues,
            "impacts": impacts,
            "cases": cases,
            #"change_intent": change_intent,
            "impact_analysis": None,
            "llm_risk_prompts": llm_risk_prompts,
        }

    # --- Internal helpers ----------------------------------------------
    def _locate_pr_output(self, owner: str, repo: str, pr_number: str) -> Path:
        candidates = [
            self.pr_output_root / f"{owner}_{repo}_pr{pr_number}",
            self.pr_output_root,
        ]
        for directory in candidates:
            change_file = directory / "pr_change_lists_with_chains.json"
            if change_file.exists():
                return directory
        raise FileNotFoundError("未找到 PR 变更结果，请先执行 `获取变更信息`。")

    def _load_change_data(self, directory: Path) -> Dict[str, Any]:
        change_file = directory / "pr_change_lists_with_chains.json"
        with change_file.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _load_diff_contexts(self, directory: Path) -> Dict[str, Any]:
        """
        读取基于 Git diff 解析出来的变更上下文信息（pr_change_context.json）。
        如果文件不存在，则返回空字典。
        """
        context_file = directory / "pr_change_context.json"
        if not context_file.exists():
            logger.warning("未找到变更上下文文件: %s", context_file)
            return {}
        try:
            with context_file.open("r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception as exc:  # noqa: BLE001
            logger.warning("加载变更上下文文件失败: %s", exc, exc_info=True)
            return {}

    def _locate_summary_dir(self, owner: str, repo: str) -> Optional[Path]:
        owner_repo_dir = self.summary_root / f"{owner}__{repo}"
        if owner_repo_dir.exists():
            return owner_repo_dir
        if self.summary_root.exists():
            return self.summary_root
        return None

    def _run_llm_risk_overview(
        self,
        llm_risk_prompts: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        调用豆包 LLM，基于已拼装好的 per-file combined prompt，
        生成结构化的整体风险总览（质量 / 安全 / 性能），期望返回 JSON 数组。
        """
        if not llm_risk_prompts:
            return []

        # 选取前若干个文件的 combined 内容，避免 prompt 过长
        max_files = 5
        snippets: List[str] = []
        file_function_snippets: Dict[str, Dict[str, Dict[str, Any]]] = {}  # file -> function -> snippet
        
        for item in llm_risk_prompts[:max_files]:
            file_path = item.get("file")
            combined = item.get("combined") or ""
            if not combined:
                continue
            snippets.append(f"### File: {file_path}\n{combined}")
            
            # 保存该文件的函数代码片段，用于后续填充到 affected_functions
            func_snippets = item.get("function_code_snippets", {})
            if func_snippets:
                file_function_snippets[file_path] = func_snippets

        if not snippets:
            return []

        combined_changes = "\n\n".join(snippets)
        template = get_prompt("risk_overall", "system_prompt")
        prompt = template.format(changes=combined_changes)

        try:
            client = OpenAI(
                base_url=getattr(settings, "OPENAI_BASE_URL", ""),
                api_key=getattr(settings, "OPENAI_API_KEY", ""),
            )
            response = client.chat.completions.create(
                model=getattr(settings, "OPENAI_MODEL", "gpt-4.1-nano-2025-04-14"),
                messages=[
                    {
                        "role": "user",
                        "content": prompt,
                    }
                ],
                temperature=settings.TEMPERATURE,
            )
            raw_output = (
                response.choices[0].message.content if response.choices else ""
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM 风险总览生成失败(OpenAI): %s", exc, exc_info=True)
            # 对于 UI 来说，没有总览不算致命错误，返回空列表即可
            return []

        raw_stripped = (raw_output or "").strip()
        if not raw_stripped:
            logger.warning("LLM 风险总览输出为空。")
            return []
        
        # 记录原始输出（前500字符）用于调试
        logger.debug("LLM 原始输出（前500字符）: %s", raw_stripped[:500])

        # 期望 LLM 返回一个 JSON 数组，尽量容错处理常见的包裹/噪声
        cleaned = raw_stripped
        # 去掉可能的 ```json / ``` 包裹
        if cleaned.startswith("```"):
            parts = cleaned.splitlines()
            if len(parts) >= 2:
                if parts[0].startswith("```"):
                    parts = parts[1:]
                if parts and parts[-1].startswith("```"):
                    parts = parts[:-1]
                cleaned = "\n".join(parts).strip()
        # 截取第一个 '[' 到最后一个 ']' 之间的内容
        if "[" in cleaned and "]" in cleaned:
            start = cleaned.find("[")
            end = cleaned.rfind("]") + 1
            cleaned = cleaned[start:end]

        # 修正非法反斜杠转义（如 \s、\w 等），统一转为 \\s、\\w，避免 JSON 解析失败
        def _escape_invalid_backslashes(s: str) -> str:
            pattern = r'(?<!\\)\\(?!["\\/bfnrtu])'
            return re.sub(pattern, r'\\\\', s)

        cleaned_safe = _escape_invalid_backslashes(cleaned)

        try:
            parsed = json.loads(cleaned_safe)
        except Exception as exc:  # noqa: BLE001
            snippet = raw_stripped[:300].replace("\n", "\\n")
            logger.warning("解析 LLM 风险总览结果失败，原始输出片段: %s", snippet)
            # 对 UI 来说，没有总体卡片不算致命错误，退回规则型 issues
            return []

        if not isinstance(parsed, list):
            logger.warning("LLM 风险总览结果不是 JSON 数组。")
            return []

        issues: List[Dict[str, Any]] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            dim = item.get("dimension") or ""
            title = item.get("title") or ""
            severity = item.get("severity") or "中"
            detail = item.get("detail") or ""
            # 确保 affected_functions 是一个列表
            affected_functions = item.get("affected_functions")
            if not isinstance(affected_functions, list):
                affected_functions = []
            
            # 为每个 affected_function 补充代码片段
            enriched_functions: List[Dict[str, Any]] = []
            for func in affected_functions:
                func_file = func.get("file", "")
                func_name = func.get("function", "")
                
                # 从 file_function_snippets 中查找对应的代码片段
                if func_file in file_function_snippets and func_name in file_function_snippets[func_file]:
                    snippet_info = file_function_snippets[func_file][func_name]
                    func["code_snippet"] = snippet_info.get("code_snippet", "")
                
                enriched_functions.append(func)
            
            logger.debug(
                "解析风险项: dimension=%s, title=%s, severity=%s, affected_functions数量=%d",
                dim, title, severity, len(enriched_functions)
            )
            if enriched_functions:
                logger.debug("受影响函数示例: %s", enriched_functions[0] if enriched_functions else "无")

            if not title:
                if dim == "quality":
                    title = "代码质量风险总览"
                elif dim == "security":
                    title = "安全风险总览"
                elif dim == "performance":
                    title = "性能风险总览"
                else:
                    title = "风险总览"

            issues.append(
                {
                    "title": title,
                    "severity": severity,
                    "detail": detail,
                    "affected_functions": enriched_functions,
                }
            )
        
        logger.info("解析完成，共生成 %d 个风险卡片，每个卡片包含 affected_functions 字段", len(issues))

        return issues

    def _compose_llm_risk_prompts(
        self,
        change_data: Dict[str, Any],
        diff_contexts: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        基于调用链信息 (pr_change_lists_with_chains.json) 和 Git diff 上下文
        (pr_change_context.json)，为每个修改文件生成质量/安全/性能三合一检查提示词。
        """
        prompts: List[Dict[str, Any]] = []
        write_with_chains = change_data.get("write_list_with_chains", [])

        for entry in write_with_chains:
            rel_path = entry.get("file")
            if not rel_path:
                continue

            diff_info = diff_contexts.get(rel_path)
            if not diff_info:
                # 有调用链信息但没有对应的 diff 上下文，跳过该文件的 LLM 提示
                continue

            # 构造一个包含函数调用链 + 主要 diff 片段的文本，作为 {code} 的实际内容
            header_lines: List[str] = [f"# File: {rel_path}"]

            modified_functions = entry.get("modified_functions", [])
            if modified_functions:
                header_lines.append("## Modified functions and call chains")
                for func in modified_functions:
                    fname = func.get("function")
                    line = func.get("line")
                    call_chains = func.get("call_chains") or []
                    header_lines.append(f"- function: {fname} (line {line})")
                    if call_chains:
                        header_lines.append("  call_chains:")
                        # 只展示前几条调用链，避免过长
                        for chain in call_chains[:3]:
                            header_lines.append(f"    - {' -> '.join(chain)}")

            # 组装简化版 diff 内容（基于 changes 列表）
            header_lines.append("## Diff hunks (simplified)")
            changes = diff_info.get("changes", [])
            max_changes = 200  # 避免极端大 diff
            for change in changes[:max_changes]:
                ctype = change.get("type")
                content = change.get("content", "")
                if ctype == "add":
                    prefix = "+"
                elif ctype == "delete":
                    prefix = "-"
                else:
                    prefix = " "
                header_lines.append(f"{prefix}{content}")

            # 附带少量上下文，帮助模型理解前后逻辑
            context = diff_info.get("context", {}) or {}
            old_ctx = context.get("old") or ""
            new_ctx = context.get("new") or ""
            if old_ctx or new_ctx:
                header_lines.append("## Context (old)")
                if old_ctx:
                    header_lines.append(old_ctx)
                header_lines.append("## Context (new)")
                if new_ctx:
                    header_lines.append(new_ctx)

            diff_text = "\n".join(header_lines)
            prompt_bundle = build_git_diff_review_prompts(diff_text)

            # 为每个修改的函数提取相关的变更代码片段
            function_code_snippets: Dict[str, Dict[str, Any]] = {}
            modified_functions = entry.get("modified_functions", [])
            changes = diff_info.get("changes", [])
            
            for func in modified_functions:
                func_name = func.get("function", "")
                func_line = func.get("line", 0)
                if not func_name:
                    continue
                
                # 提取该函数相关的变更代码（函数所在行附近的变化）
                func_changes: List[Dict[str, Any]] = []
                context_lines = 30  # 函数行号前后各30行的上下文，扩大范围以包含更多变更
                
                for change in changes:
                    change_line = change.get("line", 0)
                    # 如果变更在函数行号附近，则包含该变更
                    if change_line and abs(change_line - func_line) <= context_lines:
                        func_changes.append(change)
                
                # 构建该函数的 diff 代码片段
                func_diff_lines: List[str] = []
                # 按行号排序，保持代码顺序
                sorted_changes = sorted(func_changes, key=lambda x: x.get("line", 0))
                for change in sorted_changes[:50]:  # 最多50行变更
                    ctype = change.get("type")
                    content = change.get("content", "")
                    line_num = change.get("line", 0)
                    if ctype == "add":
                        prefix = f"+{line_num}:"
                    elif ctype == "delete":
                        prefix = f"-{line_num}:"
                    else:
                        prefix = f" {line_num}:"
                    func_diff_lines.append(f"{prefix} {content}")
                
                if func_diff_lines:
                    function_code_snippets[func_name] = {
                        "file": rel_path,
                        "function": func_name,
                        "line": func_line,
                        "code_snippet": "\n".join(func_diff_lines),
                    }
            
            prompts.append(
                {
                    "file": rel_path,
                    "quality_review": prompt_bundle["quality_review"],
                    "security_review": prompt_bundle["security_review"],
                    "performance_review": prompt_bundle["performance_review"],
                    "combined": prompt_bundle["combined"],
                    "function_code_snippets": function_code_snippets,  # 新增：每个函数的代码片段
                }
            )

        return prompts

    def _build_file_contexts(
        self,
        change_data: Dict[str, Any],
        summary_dir: Optional[Path],
        diff_contexts: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        contexts: List[Dict[str, Any]] = []
        write_list_with_chains = change_data.get("write_list_with_chains", [])
        
        # 如果 write_list_with_chains 不为空，使用原有逻辑
        if write_list_with_chains:
            for entry in write_list_with_chains:
                rel_path = entry.get("file")
                if not rel_path:
                    continue
                summary_payload = self._load_summary(summary_dir, rel_path)
                functions = self._enrich_functions(entry.get("modified_functions", []), summary_payload)
                rule = self._classify_rule(rel_path)
                contexts.append(
                    {
                        "file": rel_path,
                        "file_summary": summary_payload.get("file_summary") if summary_payload else None,
                        "functions": functions,
                        "rule": rule,
                    }
                )
        # 如果 write_list_with_chains 为空，尝试从 diff_contexts 中提取文件信息
        elif diff_contexts:
            for rel_path, diff_info in diff_contexts.items():
                if not rel_path:
                    continue
                summary_payload = self._load_summary(summary_dir, rel_path)
                # 从 diff 中提取修改的行号，作为函数信息的替代
                changes = diff_info.get("changes", [])
                modified_lines = sorted(set([
                    change.get("new_line") or change.get("old_line") 
                    for change in changes 
                    if change.get("new_line") or change.get("old_line")
                ]))[:10]  # 最多取前10个修改行，并去重排序
                # 创建简化的函数信息（基于修改的行号）
                functions = []
                if modified_lines:
                    # 如果有修改行，创建一个汇总的函数信息
                    line_range = f"{min(modified_lines)}-{max(modified_lines)}" if len(modified_lines) > 1 else str(modified_lines[0])
                    functions.append({
                        "name": f"修改区域（行 {line_range}）",
                        "line": min(modified_lines),
                        "summary": f"文件 {Path(rel_path).name} 在行 {line_range} 处有修改",
                    })
                rule = self._classify_rule(rel_path)
                contexts.append(
                    {
                        "file": rel_path,
                        "file_summary": summary_payload.get("file_summary") if summary_payload else None,
                        "functions": functions,
                        "rule": rule,
                    }
                )
        
        return contexts

    def _load_summary(self, summary_dir: Optional[Path], rel_path: str) -> Dict[str, Any]:
        if not summary_dir:
            return {}
        path_obj = Path(rel_path)
        summary_file = summary_dir / path_obj.parent / f"{path_obj.stem}.summary.json"
        if not summary_file.exists():
            return {}
        with summary_file.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _enrich_functions(
        self,
        modified_functions: List[Dict[str, Any]],
        summary_payload: Optional[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        summary_items = summary_payload.get("items", []) if summary_payload else []
        result: List[Dict[str, Any]] = []
        for func in modified_functions:
            name = func.get("function")
            summary_text = self._find_function_summary(summary_items, name)
            result.append(
                {
                    "name": name,
                    "line": func.get("line"),
                    "summary": summary_text,
                }
            )
        return result

    @staticmethod
    def _find_function_summary(summary_items: List[Dict[str, Any]], target: Optional[str]) -> Optional[str]:
        if not target:
            return None
        for item in summary_items:
            func_meta = item.get("function_summary") or {}
            if func_meta.get("name") == target:
                return func_meta.get("summary")
        return None

    def _classify_rule(self, file_path: str) -> RiskRule:
        lowered = file_path.lower()
        for rule in RISK_RULES:
            if any(keyword in lowered for keyword in rule.keywords):
                return rule
        return RiskRule(
            label="通用风险",
            severity="低",
            detail_hint="通用模块改动需保证基础入参校验、日志与异常可观测。",
            keywords=(),
        )

    def _compose_issues(self, contexts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        issues: List[Dict[str, Any]] = []
        for ctx in contexts:
            fn_names = [fn["name"] for fn in ctx["functions"] if fn.get("name")]
            headline = f"{ctx['rule'].label} · {Path(ctx['file']).name}"
            detail_parts = []
            if ctx.get("file_summary"):
                detail_parts.append(ctx["file_summary"])
            if fn_names:
                detail_parts.append(f"本次改动覆盖函数：{', '.join(fn_names[:4])}")
            detail_parts.append(ctx["rule"].detail_hint)
            issues.append(
                {
                    "title": headline,
                    "severity": ctx["rule"].severity,
                    "detail": "；".join(detail_parts),
                }
            )
        return issues or [
            {
                "title": "未检测到风险",
                "severity": "低",
                "detail": "没有识别出可分析的函数变更，请确认 PR 是否完成差分解析。",
            }
        ]

    def _compose_impacts(self, contexts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        impacts: List[Dict[str, Any]] = []
        for ctx in contexts:
            fn_names = [fn["name"] for fn in ctx["functions"] if fn.get("name")]
            scope = ctx["file"]
            if fn_names:
                scope = f"{scope} → {', '.join(fn_names[:3])}"
            impacts.append(
                {
                    "module": f"{ctx['rule'].label}",
                    "scope": scope,
                }
            )
        return impacts

    def _compose_cases(self, contexts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        cases: List[Dict[str, Any]] = []
        for idx, ctx in enumerate(contexts):
            fn_names = [fn["name"] for fn in ctx["functions"] if fn.get("name")]
            focus = fn_names[:2] or [Path(ctx["file"]).stem]
            cases.append(
                {
                    "id": f"CASE-{idx + 1:03}",
                    "title": f"{ctx['rule'].label}回归",
                    "detail": f"围绕 {', '.join(focus)} 编写正反向用例，验证 {ctx['rule'].detail_hint}",
                }
            )
        return cases[:5]

    @staticmethod
    def _compose_change_intent(
        owner: str,
        repo: str,
        pr_number: str,
        contexts: List[Dict[str, Any]],
    ) -> str:
        highlights = [ctx["file_summary"] for ctx in contexts if ctx.get("file_summary")]
        if highlights:
            return "；".join(highlights[:2])
        return f"{owner}/{repo} 的 PR #{pr_number} 涉及 {len(contexts)} 个核心模块变更，请结合摘要目录复核。"

    @staticmethod
    def _fallback_result(message: str) -> Dict[str, Any]:
        return {
            "issues": [
                {
                    "title": "无法生成风险",
                    "severity": "低",
                    "detail": message,
                }
            ],
            "impacts": [],
            "cases": [],
            "change_intent": message,
            "impact_analysis": None,
        }


default_engine = RiskAssessmentEngine()


def analyze_risk(pr_url: str) -> Dict[str, Any]:
    """
    提供给 Flask 视图调用的便捷函数。

    Parameters
    ----------
    pr_url: str
        GitHub PR 链接。
    """
    return default_engine.analyze_pr(pr_url)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="静态风险评估脚本")
    parser.add_argument(
        "--pr-url",
        required=True,
        help="GitHub PR 链接，例如 https://github.com/org/repo/pull/1",
    )
    parser.add_argument(
        "--output",
        required=False,
        help="风险评估结果输出路径（默认写入对应 pr_analysis_output 目录下 risk_assessment.json）",
    )
    args = parser.parse_args()

    # 执行风险评估
    result = analyze_risk(args.pr_url)

    # 优先写入到 pr_analysis_output 对应目录（owner_repo_prX 约定）
    try:
        owner, repo, pr_number = PRChangeAnalyzer._parse_pr_url_static(args.pr_url)
        pr_dir = Path(settings.PR_ANALYSIS_OUTPUT_DIR).resolve() / f"{owner}_{repo}_pr{pr_number}"
        default_output_path = pr_dir / "risk_assessment.json"
    except Exception:
        # 兜底：如果无法解析 PR URL，则仅使用用户指定路径或当前目录
        default_output_path = Path(args.output) if args.output else Path("risk_assessment.json")

    output_path = Path(args.output) if args.output else default_output_path
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        print(f"风险评估结果已写入: {output_path}")
    except Exception as exc:  # noqa: BLE001
        logger.error("写入风险评估结果失败: %s", exc, exc_info=True)

    # 同时将结果打印到标准输出，方便调试或管道处理
    print(json.dumps(result, ensure_ascii=False, indent=2))

