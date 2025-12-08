import asyncio
import os
from typing import Any, Dict, List, Literal, TypedDict

from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field
from config.settings import settings

class FileChangeContext(TypedDict, total=False):
    """经过预分析的文件变更上下文"""

    file: str
    summary: str
    diff: str
    modified_functions: List[Dict[str, Any]]


class QualityIssue(BaseModel):
    """代码问题模型"""
    filename: str = Field(description="文件名")
    description: str = Field(description="代码质量问题描述")
    line_number: int = Field(description="代码行号")


class CodeIssues(BaseModel):
    """代码分析结果模型"""
    score: int = Field(description="代码评分分值，范围从0到100", default=0)
    issues: List[QualityIssue] = Field(
        default_factory=list,
        description="代码中存在的issue列表",
    )


class Vulnerability(BaseModel):
    """安全漏洞模型"""
    filename: str = Field(description="文件名")
    type: str = Field(description="漏洞类型")
    severity: Literal["low", "medium", "high"] = Field(description="漏洞严重性，可选值有 low, medium, high")
    description: str = Field(description="漏洞描述")
    line_number: int = Field(description="代码行号")


class CodeVulnerabilities(BaseModel):
    """代码安全漏洞模型"""
    score: int = Field(description="代码评分分值，范围从0到100", default=0)
    vulnerabilities: List[Vulnerability] = Field(
        default_factory=list,
        description="代码中的安全漏洞列表",
    )


class PerformanceIssue(BaseModel):
    filename: str = Field(description="文件名")
    description: str = Field(description="性能问题描述")
    line_number: int = Field(description="代码行号")


class CodePerformance(BaseModel):
    """代码性能分析结果模型"""
    # 有些模型返回的结构可能不会显式给出 filename，这里提供默认值以避免解析报错
    filename: str = Field(default="unknown", description="文件名，如未提供则为 unknown")
    performance_issues: List[PerformanceIssue] = Field(
        default_factory=list,
        description="代码中的性能问题列表",
    )
    # 同理，如果缺少 score，默认给一个 0 分，后续可以在业务层兜底或重新打分
    score: int = Field(default=0, description="整体性能评分，范围从0到100")


class CodeAnalyzer:
    """代码分析器"""

    def __init__(self):
        self.llm = ChatOpenAI(
            api_key=settings.OPENAI_API_KEY,
            base_url=settings.OPENAI_BASE_URL,
            model=settings.DEFAULT_MODEL,
            temperature=0.2,
            verbose=True,
        )

    def build_review_payload(self, file_changes: List[FileChangeContext]) -> str:
        """将结构化的文件变更信息拼接成审查上下文"""
        if not file_changes:
            return "未检测到任何代码变更，请确认输入是否正确。"

        sections: List[str] = []
        for change in file_changes:
            filename = change.get("file", "unknown")
            section_lines: List[str] = [f"【文件名】\n{filename}"]

            summary = change.get("summary")
            if summary:
                section_lines.append(f"【文件摘要】\n{summary.strip()}")

            modified_functions = change.get("modified_functions") or []
            if modified_functions:
                function_lines = []
                for func in modified_functions:
                    func_line = f"- {func.get('function', '未知函数')}"
                    if "line" in func and func["line"]:
                        func_line += f" (行号: {func['line']})"
                    if "description" in func and func["description"]:
                        func_line += f"：{func['description']}"
                    function_lines.append(func_line)
                section_lines.append("【涉及函数】\n" + "\n".join(function_lines))

            diff = change.get("diff")
            if diff:
                cleaned_diff = diff.strip()
                section_lines.append(f"【代码Diff】\n```diff\n{cleaned_diff}\n```")

            sections.append("\n\n".join(section_lines))

        return "\n\n".join(sections)

    async def analyze_code_quality(self, code: str) -> CodeIssues:
        """分析代码质量"""
        prompt = ChatPromptTemplate.from_template("""
        以下是一份git diff的代码内容，请分析以下代码的质量

        代码内容:
        ```
        {code}
        ```
        请从以下维度进行分析：
        1. 代码规范性
        2. 可读性
        3. 复杂度
        4. 命名规范
        5. 注释质量

        返回JSON格式结果，包含score(0-100)和issues列表以及问题所在的filename。
        """)
        chain = prompt | self.llm.with_structured_output(CodeIssues, method="function_calling")
        return await chain.ainvoke(input={"code": code})

    async def detect_security_vulnerabilities(self, code: str) -> CodeVulnerabilities:
        """检测安全漏洞"""
        prompt = ChatPromptTemplate.from_template("""
        以下是一份git diff的代码内容，请检测以下代码中的安全漏洞

        代码内容:
        ```
        {code}
        ```

        重点检查：
        1. SQL注入
        2. XSS攻击
        3. CSRF攻击
        4. 敏感信息泄露
        5. 不安全的加密
        6. 权限控制问题

        返回JSON格式，包含vulnerabilities列表，每项包含filename、 type、severity、description、line_number。
        """)

        chain = prompt | self.llm.with_structured_output(CodeVulnerabilities, method="function_calling")
        return await chain.ainvoke(input={"code": code})

    async def analyze_performance(self, code: str) -> CodePerformance:
        """性能分析"""
        prompt = ChatPromptTemplate.from_template("""
        以下是一份git diff的代码内容，请分析以下代码的性能问题

        代码内容:
        ```
        {code}
        ```

        检查要点：
        1. 算法复杂度
        2. 内存使用
        3. 数据库查询优化
        4. 循环优化
        5. 缓存使用

        返回JSON格式，包含问题所在的filename，performance_issues、score。
        """)
        chain = prompt | self.llm.with_structured_output(CodePerformance, method="function_calling")
        return await chain.ainvoke(input={"code": code})

    async def analyze_all(self, file_changes: List[FileChangeContext]) -> Dict[str, Any]:
        """针对结构化的文件变更依次执行质量、安全和性能审查"""
        review_payload = self.build_review_payload(file_changes)

        quality, vulnerabilities, performance = await asyncio.gather(
            self.analyze_code_quality(review_payload),
            self.detect_security_vulnerabilities(review_payload),
            self.analyze_performance(review_payload),
        )
        return {
            "quality_issues": quality,
            "vulnerabilities": vulnerabilities,
            "performance": performance,
            "review_payload": review_payload,
        }
