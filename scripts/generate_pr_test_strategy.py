#!/usr/bin/env python3
"""
基于 pr_analysis_output + summaries，调用 LLM 生成：
1）本次 PR 的业务变更意图
2）受影响范围（业务视角）
3）核心测试需求与回归策略（Markdown）

提示词风格：高级测试架构师视角，只关注业务与测试，不讲代码细节。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings
from prompt.prompt_loader import get_prompt


def load_json_if_exists(path: Path) -> Any:
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _normalize_function_id(function_id: str) -> str:
    """
    统一 function_id 形式：
    - 去掉可能存在的 'pr_branch/' 前缀
    - 保持 'src/xxx.py:func_name' 形式
    """
    if function_id.startswith("pr_branch/"):
        return function_id[len("pr_branch/") :]
    return function_id


def collect_impacted_functions(impact_call_chain: Any) -> List[str]:
    """
    从 pr_change_lists_with_chains.json 中收集与本次 PR 相关的函数ID：
    - 直接修改的函数（modified_functions.function_id）
    - 调用链上的上下游函数（call_chains 内的所有 function_id）
    """
    if not isinstance(impact_call_chain, dict):
        return []

    impacted: List[str] = []

    write_list = impact_call_chain.get("write_list_with_chains", [])
    for file_info in write_list:
        for func_info in file_info.get("modified_functions", []):
            fid = func_info.get("function_id")
            if fid:
                impacted.append(_normalize_function_id(fid))

            for chain in func_info.get("call_chains", []) or []:
                for cid in chain:
                    if isinstance(cid, str):
                        impacted.append(_normalize_function_id(cid))

    # 去重并只保留 src/ 开头的函数（忽略其它第三方/路径）
    uniq: List[str] = []
    seen = set()
    for fid in impacted:
        if not fid.startswith("src/"):
            continue
        if fid in seen:
            continue
        seen.add(fid)
        uniq.append(fid)
    return uniq


def collect_code_summaries(summaries_root: Path, impacted_functions: List[str]) -> str:
    """
    根据本次 PR 影响的函数列表，从给定 summaries 目录（递归遍历）中
    精确收集相关函数/文件的摘要，作为【代码库现有摘要 (Context)】输入。
    """
    # 在 summaries_root 下递归查找所有 *.summary.json
    summary_files = sorted(summaries_root.rglob("*.summary.json"))
    if not summary_files:
        return "（未找到任何 *.summary.json 摘要文件，请检查 summaries_root 是否正确）"

    if not impacted_functions:
        return "（未检测到与本次 PR 相关的函数，可能缺少 pr_change_lists_with_chains.json）"

    # 将 impacted_functions 拆分为 {file_path: set(func_name)}
    impacted_by_file: Dict[str, set] = {}
    for fid in impacted_functions:
        try:
            file_path, func_name = fid.split(":", 1)
        except ValueError:
            continue
        impacted_by_file.setdefault(file_path, set()).add(func_name)

    pieces: List[str] = []
    for path in summary_files:
        data = load_json_if_exists(path)
        if not data:
            continue
        file_name = data.get("file_name") or path.name
        file_summary = data.get("file_summary") or ""
        items = data.get("items", [])

        # 只保留被本次 PR 涉及到的文件
        repo_file_path = data.get("file_path") or ""
        rel_key = None
        if "src/" in repo_file_path:
            rel_key = repo_file_path.split("src/")[-1]
            rel_key = f"src/{rel_key}"
        else:
            # 回退到 file_name 推断：例如 api.py -> src/api.py
            if file_name.endswith(".py"):
                rel_key = f"src/{file_name}"

        if not rel_key or rel_key not in impacted_by_file:
            continue

        target_funcs = impacted_by_file[rel_key]

        pieces.append(f"### 文件: {file_name}\n")
        if file_summary:
            pieces.append(f"- 文件职责: {file_summary}\n")

        for item in items:
            func = item.get("function_summary")
            if not func:
                continue
            name = func.get("name")
            summary = func.get("summary") or ""
            if not name or not summary:
                continue
            if name not in target_funcs:
                continue
            pieces.append(f"- 函数 `{name}`: {summary}")
        pieces.append("\n")

    return "\n".join(pieces).strip()


def build_prompt(
    code_summaries: str,
    pr_analysis: Any,
    impact_call_chain: Any,
) -> str:
    """
    构造“高级测试架构师”提示词，将三类输入嵌入。
    提示词采用对比式描述（旧逻辑 vs 新逻辑），引导 LLM 产出更具体的测试点。
    """
    pr_analysis_str = json.dumps(pr_analysis, ensure_ascii=False, indent=2) if pr_analysis is not None else "（未提供）"
    impact_str = json.dumps(impact_call_chain, ensure_ascii=False, indent=2) if impact_call_chain is not None else "（未提供）"

    template = get_prompt("pr_test_strategy", "system_prompt")
    return template.format(
        code_summaries=code_summaries,
        pr_analysis=pr_analysis_str,
        impact_call_chain=impact_str,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="结合 LLM，从 pr_analysis_output + summaries 生成 PR 测试策略 (Markdown)",
    )
    parser.add_argument(
        "--summaries-root",
        type=str,
        default="summaries",
        help="summaries 根目录（默认: summaries）",
    )
    parser.add_argument(
        "--pr-output-dir",
        type=str,
        default="pr_analysis_output",
        help="PR 分析输出目录（默认: pr_analysis_output）",
    )
    parser.add_argument(
        "--model-name",
        type=str,
        default=settings.DEFAULT_MODEL,
        help="豆包模型名称（默认: xxxx）",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.1,
        help="采样温度（默认: 0.1）",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="pr_analysis_output/pr_test_strategy.md",
        help="输出 Markdown 文件路径（默认: pr_analysis_output/pr_test_strategy.md）",
    )

    args = parser.parse_args()

    summaries_root = (PROJECT_ROOT / args.summaries_root).resolve()
    pr_output_dir = (PROJECT_ROOT / args.pr_output_dir).resolve()
    output_path = (PROJECT_ROOT / args.output).resolve()

    # 1. 加载 PR 分析和调用链数据
    change_impact_path = pr_output_dir / "change_impact_analysis.json"
    pr_change_chains_path = pr_output_dir / "pr_change_lists_with_chains.json"

    pr_analysis = load_json_if_exists(change_impact_path)
    impact_call_chain = load_json_if_exists(pr_change_chains_path)

    # 2. 基于调用链和变更列表，收集与本次 PR 相关的代码摘要
    impacted_functions = collect_impacted_functions(impact_call_chain)
    code_summaries = collect_code_summaries(summaries_root, impacted_functions)

    # 3. 构造提示词
    prompt = build_prompt(
        code_summaries=code_summaries,
        pr_analysis=pr_analysis,
        impact_call_chain=impact_call_chain,
    )

    # 4. 调用 LLM（复用已有豆包适配器）
    try:
        from src.llm.doubao_llm import DoubaoChatLLM
    except ImportError as e:
        raise SystemExit(f"无法导入 DoubaoChatLLM，请确认依赖已安装: {e}")

    llm = DoubaoChatLLM(
        model_name=args.model_name,
        temperature=args.temperature,
        api_key=settings.OPENAI_API_KEY,
    )

    print("🔄 正在调用 LLM 生成测试策略，请稍候...\n")
    markdown = llm.invoke(prompt)

    # 5. 写入输出文件
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        f.write(markdown)

    print("✅ 已生成 PR 测试策略 (Markdown)")
    print(f"📄 输出文件: {output_path}")


if __name__ == "__main__":
    main()


