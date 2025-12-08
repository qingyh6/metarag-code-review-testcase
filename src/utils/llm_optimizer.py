"""
使用LLM优化变更影响分析内容
"""

import sys
from pathlib import Path
from typing import Dict, Any, Optional

# 添加项目根目录到路径（用于相对导入）
PROJECT_ROOT = Path(__file__).parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.llm import DoubaoLLM
from config.settings import settings


class LLMOptimizer:
    """LLM内容优化器"""
    
    def __init__(self, model_name: Optional[str] = None):
        """
        初始化优化器
        
        Args:
            model_name: 模型名称，如果为None则使用默认模型
        """
        self.llm = DoubaoLLM(
            model_name=model_name or settings.DEFAULT_MODEL,
            base_url=settings.OPENAI_BASE_URL,
            api_key=settings.OPENAI_API_KEY,
            temperature=0.3  # 稍微提高温度以获得更好的优化效果
        )
    
    def optimize_change_summary(
        self,
        raw_summary: str,
        modified_functions: list,
        test_scopes: list
    ) -> str:
        """
        优化变更摘要
        
        Args:
            raw_summary: 原始变更摘要
            modified_functions: 修改的函数列表
            test_scopes: 测试范围列表
            
        Returns:
            优化后的变更摘要
        """
        prompt = f"""你是一个专业的代码审查助手。请根据以下变更影响分析信息，生成一份简洁、专业的变更摘要，用于提测申请。

要求：
1. 摘要应该清晰说明本次变更的核心内容
2. 突出关键的技术改动点
3. 语言简洁专业，控制在200字以内
4. 如果涉及性能优化、安全改进等，需要明确说明

变更信息：
- 修改的函数数量: {len(modified_functions)}
- 主要修改的函数: {', '.join([f.get('function', '') for f in modified_functions[:5]])}
- 测试范围: {len(test_scopes)}个场景

原始分析内容：
{raw_summary[:1000]}  # 限制长度避免超出token限制

请生成优化后的变更摘要："""
        
        try:
            optimized = self.llm.invoke(prompt)
            return optimized.strip()
        except Exception as e:
            print(f"LLM优化失败: {e}，使用原始摘要")
            return raw_summary
    
    def optimize_test_scopes(
        self,
        test_scopes: list,
        core_functions: list
    ) -> list:
        """
        优化测试范围描述
        
        Args:
            test_scopes: 原始测试范围列表
            core_functions: 核心功能列表
            
        Returns:
            优化后的测试范围列表
        """
        prompt = f"""你是一个专业的测试用例设计专家。请根据以下测试范围信息，优化并精简测试场景描述，使其更加清晰易懂。

要求：
1. 保持原有的场景分类（正常场景、异常场景、回归场景）
2. 每个场景描述控制在20字以内
3. 去除冗余信息，保留核心测试点
4. 确保测试场景覆盖核心功能

核心功能：
{', '.join(core_functions[:10])}

原始测试范围：
{str(test_scopes)[:1500]}

请以JSON格式返回优化后的测试范围，格式：
[
  {{"type": "正常场景", "items": ["场景1", "场景2", ...]}},
  {{"type": "异常场景", "items": ["场景1", "场景2", ...]}},
  {{"type": "回归场景", "items": ["场景1", "场景2", ...]}}
]"""
        
        try:
            optimized_json = self.llm.invoke(prompt)
            # 尝试解析JSON
            import json
            import re
            
            # 提取JSON部分
            json_match = re.search(r'\[.*\]', optimized_json, re.DOTALL)
            if json_match:
                optimized = json.loads(json_match.group())
                return optimized
            else:
                return test_scopes
        except Exception as e:
            print(f"LLM优化测试范围失败: {e}，使用原始范围")
            return test_scopes
    
    def optimize_risks(
        self,
        risks: list,
        risk_level: str
    ) -> list:
        """
        优化风险描述
        
        Args:
            risks: 原始风险列表
            risk_level: 风险级别
            
        Returns:
            优化后的风险列表
        """
        prompt = f"""你是一个专业的风险评估专家。请根据以下风险信息，优化风险描述，使其更加清晰和可操作。

要求：
1. 每个风险描述控制在30字以内
2. 突出风险的影响和可能的后果
3. 语言专业但易懂
4. 如果风险级别为高风险，需要特别强调

风险级别: {risk_level}

原始风险列表：
{chr(10).join(risks[:20])}

请返回优化后的风险列表，每行一个风险描述："""
        
        try:
            optimized_text = self.llm.invoke(prompt)
            # 按行分割
            optimized_risks = [line.strip() for line in optimized_text.split('\n') if line.strip()]
            return optimized_risks if optimized_risks else risks
        except Exception as e:
            print(f"LLM优化风险描述失败: {e}，使用原始风险")
            return risks
    
    def generate_title(
        self,
        repository: str,
        pr_title: str,
        modified_files: list
    ) -> str:
        """
        生成提测申请标题
        
        Args:
            repository: 仓库名称
            pr_title: PR标题
            modified_files: 修改的文件列表
            
        Returns:
            优化后的标题
        """
        prompt = f"""你是一个专业的代码审查助手。请根据以下信息，生成一个简洁的提测申请标题。

要求：
1. 标题应该清晰说明本次变更的模块或功能
2. 如果PR标题中包含模块信息，优先使用
3. 标题格式：模块名 - 变更类型（如：订单模块 - 重构）
4. 控制在20字以内

仓库: {repository}
PR标题: {pr_title}
主要修改文件: {', '.join(modified_files[:3])}

请只返回标题，不要包含其他说明："""
        
        try:
            title = self.llm.invoke(prompt)
            return title.strip().replace('"', '').replace("'", "")
        except Exception as e:
            print(f"LLM生成标题失败: {e}，使用PR标题")
            # 从PR标题中提取模块名
            if "模块" in pr_title or "功能" in pr_title:
                return pr_title[:30]
            return f"{repository} - 代码变更"

