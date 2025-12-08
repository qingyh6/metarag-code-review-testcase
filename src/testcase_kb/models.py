
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

# 注意：需要 Pydantic v2
from pydantic import BaseModel, Field, field_validator, computed_field

# --- 1. 常量与枚举 (保持原有逻辑，新增 TagType) ---
PRIORITY_VALUES = {"high", "medium", "low"}
SCENARIO_CATEGORIES = {
    "functional", "security", "robustness", "integration",
    "performance", "regression", "data_integrity",
}
SCOPES = {"atomic", "business"}
COMPONENT_TYPES = {"function", "class", "method", "decorator", "api_endpoint"} # [修改] 补充了 api_endpoint
AUTOMATION_STATUS = {"automated", "manual", "pending"}
LOGIC_TYPES = {"calculation", "validation", "branch", "exception", "call", "assignment"}

def _normalize_literal(value: str, allowed: set[str], field_name: str) -> str:
    normalized = value.lower()
    if normalized not in allowed:
        raise ValueError(f"{field_name} 必须为 {allowed} 之一，当前为 {value}")
    return normalized

# --- 2. 核心模型：TestCaseEntry (原子/单元用例) ---
# [修改说明] 这是改动最大的类，旨在支持高精度检索
class TestCaseEntry(BaseModel):
    entry_id: str
    
    # --- A. 基础定位信息 ---
    component_name: str
    component_type: Literal[tuple(COMPONENT_TYPES)]
    file_path: str
    signature: Optional[str] = None  # [保留] 用于精确锚定代码位置
    
    # --- B. 语义核心 (RAG 的灵魂) ---
    summary: str = Field(default="", description="[人读] 简短标题，如：用户登录测试")
    description: str = Field(default="", description="[人读] 详细步骤，如：输入用户名密码...")
    
    # [新增] 核心测试意图：由 LLM 从代码/用例中提炼，专用于生成向量
    # 例子："验证在数据库连接超时场景下，系统能正确降级并返回默认缓存数据"
    testing_intent: str = Field(default="", description="[机读] 核心测试意图，语义权重最高")
    
    # [新增] 关联 API/函数 (Sparse Index)：用于关键词过滤
    # 例子：["auth.py:login", "database.py:connect"]
    related_apis: List[str] = Field(default_factory=list)
    
    # [新增] 逻辑/技术标签 (Categorical Index)：用于分类筛选
    # 例子：["#Transaction", "#Concurrency", "#Fallback"]
    logic_labels: List[str] = Field(default_factory=list)

    # --- C. 向量数据 ---
    # [决策] 向量与数据同表存储，便于 filter search
    semantic_vector: Optional[List[float]] = Field(default=None, description="Embedding 向量")
    semantic_vector_id: Optional[str] = None # 对应 Qdrant/Milvus 里的 UUID

    # --- D. 详细测试用例信息 ---
    # [新增] 前置条件：测试执行前需要满足的条件
    pre_conditions: List[str] = Field(default_factory=list, description="前置条件列表")
    
    # [新增] 测试步骤：详细的执行步骤
    test_steps: List[str] = Field(default_factory=list, description="测试执行步骤列表")
    
    # [新增] 预期结果：单个预期结果（兼容旧格式）
    expected_result: Optional[str] = Field(default=None, description="预期结果（单个）")
    
    # [新增] 预期结果列表：多个预期结果
    expected_results: List[str] = Field(default_factory=list, description="预期结果列表")
    
    # [新增] 测试代码：可执行的测试代码
    test_code: Optional[str] = Field(default=None, description="测试代码")
    
    # [新增] 测试场景信息：场景标题、类别、优先级等
    scenario_title: Optional[str] = Field(default=None, description="测试场景标题")
    category: Optional[str] = Field(default=None, description="测试类别")
    priority: Optional[str] = Field(default=None, description="优先级")
    
    # --- E. 状态与元数据 ---
    automation_status: Literal[tuple(AUTOMATION_STATUS)] = Field(default="pending")
    test_code_path: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    
    # ... (原有统计字段，如 pass_rate 等，在此省略以节省篇幅，实际建议保留) ...

    # --- F. [核心新增] 向量生成逻辑 ---
    @computed_field
    @property
    def content_for_embedding(self) -> str:
        """
        定义：什么样的文本最能代表这个用例？
        策略：意图(权重高) + 标签 + 涉及API + 简述 + 测试步骤 + 预期结果
        """
        # 这种组合方式能让 PR 分析中的 "intent" 和 "impact scope" 都能匹配上
        parts = [
            f"Intent: {self.testing_intent}",
            f"Logic Tags: {', '.join(self.logic_labels)}",
            f"Related APIs: {', '.join(self.related_apis)}",
            f"Summary: {self.summary}",
        ]
        
        # 添加测试步骤和预期结果，增强语义匹配
        if self.test_steps:
            parts.append(f"Test Steps: {'; '.join(self.test_steps[:5])}")  # 限制前5个步骤
        if self.expected_results:
            parts.append(f"Expected Results: {'; '.join(self.expected_results[:3])}")  # 限制前3个结果
        elif self.expected_result:
            parts.append(f"Expected Result: {self.expected_result}")
        
        return "\n".join(filter(None, parts))

    # Validators
    @field_validator("component_type", mode="before")
    @classmethod
    def validate_type(cls, v): return _normalize_literal(v, COMPONENT_TYPES, "component_type")


# --- 3. 核心模型：ScenarioCase (业务/集成用例) ---
class ScenarioCase(BaseModel):
    scenario_id: str
    title: str
    
    # [新增] 业务场景也需要意图
    testing_intent: str = Field(default="", description="业务流程的核心验证目标")
    
    # [新增] 涉及模块，用于粗粒度过滤
    involved_modules: List[str] = Field(default_factory=list)
    
    steps: List[str] = Field(default_factory=list)
    related_atomic_case_ids: List[str] = Field(default_factory=list)
    
    semantic_vector: Optional[List[float]] = Field(default=None)

    @computed_field
    @property
    def content_for_embedding(self) -> str:
        return f"Scenario Intent: {self.testing_intent}\nModules: {', '.join(self.involved_modules)}\nTitle: {self.title}"

    # Validators... (省略)


# --- 4. 根模型：TestCaseKnowledgeBase ---
class TestCaseKnowledgeBase(BaseModel):
    repo_identifier: str
    version: str = "2.0.0" # 升级版本号
    
    entries: List[TestCaseEntry] = Field(default_factory=list)
    business_scenarios: List[ScenarioCase] = Field(default_factory=list)
    
    # [新增] 向量配置元数据
    # 既然存了向量，必须记录是用什么模型生成的，否则将来模型换了（如 v2 -> v3），向量就失效了
    vector_db_meta: Dict[str, Any] = Field(default_factory=lambda: {
        "provider": "openai",
        "model": "text-embedding-3-small",
        "dimension": 1536,
        "last_indexed_at": None
    })
    
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))