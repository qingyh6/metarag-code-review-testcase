"""
变更影响分析文件解析器
用于解析 change_impact_analysis.txt 和 change_impact_analysis.json
"""

import json
import re
from typing import Dict, List, Any, Optional, Tuple
from pathlib import Path


class ChangeImpactParser:
    """变更影响分析解析器"""
    
    def __init__(self, analysis_file: str):
        """
        初始化解析器
        
        Args:
            analysis_file: 变更影响分析文件路径（.txt 或 .json）
        """
        self.analysis_file = Path(analysis_file)
        if not self.analysis_file.exists():
            raise FileNotFoundError(f"变更影响分析文件不存在: {analysis_file}")
        
        self.data = self._load_data()
    
    def _load_data(self) -> Dict[str, Any]:
        """加载分析数据"""
        if self.analysis_file.suffix == ".json":
            with open(self.analysis_file, "r", encoding="utf-8") as f:
                return json.load(f)
        else:
            # 解析文本文件
            return self._parse_text_file()
    
    def _parse_text_file(self) -> Dict[str, Any]:
        """解析文本格式的分析文件"""
        with open(self.analysis_file, "r", encoding="utf-8") as f:
            content = f.read()
        
        data = {
            "summary": {},
            "modified_functions": [],
            "test_scopes": [],
            "core_functions": [],
            "risks": []
        }
        
        # 解析统计摘要
        summary_match = re.search(r"修改的文件数:\s*(\d+)\s*\n修改的函数数:\s*(\d+)", content)
        if summary_match:
            data["summary"] = {
                "total_modified_files": int(summary_match.group(1)),
                "total_modified_functions": int(summary_match.group(2))
            }
        
        # 解析中影响函数
        medium_impact_match = re.search(r"🟡 中影响函数\s*\n-+\s*\n((?:  - .+\n?)+)", content)
        if medium_impact_match:
            medium_functions = re.findall(r"  - (.+)", medium_impact_match.group(1))
            data["medium_impact_functions"] = medium_functions
        
        # 解析场景级用例
        scenario_section = re.search(r"【场景级用例（业务场景层）】\s*\n-+\s*\n(.*?)(?=\n\n【异常级用例】|$)", content, re.DOTALL)
        if scenario_section:
            scenarios = self._parse_scenarios(scenario_section.group(1))
            data["test_scopes"] = scenarios
        
        # 解析异常级用例
        exception_section = re.search(r"【异常级用例】\s*\n-+\s*\n(.*?)(?=\n\n【链路级用例】|$)", content, re.DOTALL)
        if exception_section:
            exceptions = self._parse_exceptions(exception_section.group(1))
            data["risks"].extend(exceptions)
        
        return data
    
    def _parse_scenarios(self, content: str) -> List[Dict[str, Any]]:
        """解析场景用例"""
        scenarios = []
        
        # 按场景分割
        scenario_blocks = re.split(r"\n场景:\s*", content)
        
        for block in scenario_blocks[1:]:  # 跳过第一个空块
            lines = block.strip().split("\n")
            if not lines:
                continue
            
            scenario_name = lines[0].strip()
            
            # 提取优先级和类别
            priority = "medium"
            category = "functional"
            for line in lines:
                if "优先级:" in line:
                    priority_match = re.search(r"优先级:\s*(\w+)", line)
                    if priority_match:
                        priority = priority_match.group(1)
                if "类别:" in line:
                    category_match = re.search(r"类别:\s*(\w+)", line)
                    if category_match:
                        category = category_match.group(1)
            
            # 提取测试步骤
            test_steps = []
            in_steps = False
            for line in lines:
                if "测试步骤:" in line:
                    in_steps = True
                    continue
                if in_steps and line.strip().startswith("-"):
                    test_steps.append(line.strip()[2:])  # 移除 "- "
                elif in_steps and line.strip() and not line.strip().startswith("-"):
                    in_steps = False
            
            # 分类场景
            if "正常" in scenario_name or "主流程" in scenario_name:
                scope_type = "正常场景"
            elif "异常" in scenario_name or "边界" in scenario_name:
                scope_type = "异常场景"
            elif "回归" in scenario_name:
                scope_type = "回归场景"
            else:
                scope_type = "其他场景"
            
            # 添加到对应类型
            found = False
            for scope in scenarios:
                if scope["type"] == scope_type:
                    scope["items"].append(f"{scenario_name} ({priority})")
                    found = True
                    break
            
            if not found:
                scenarios.append({
                    "type": scope_type,
                    "items": [f"{scenario_name} ({priority})"]
                })
        
        return scenarios
    
    def _parse_exceptions(self, content: str) -> List[str]:
        """解析异常用例，提取为风险项"""
        risks = []
        
        # 按异常类型分割
        exception_blocks = re.split(r"\n异常类型:\s*", content)
        
        for block in exception_blocks[1:]:  # 跳过第一个空块
            lines = block.strip().split("\n")
            if not lines:
                continue
            
            exception_type = lines[0].strip()
            
            # 提取严重程度
            severity = "minor"
            for line in lines:
                if "严重程度:" in line:
                    severity_match = re.search(r"严重程度:\s*(\w+)", line)
                    if severity_match:
                        severity = severity_match.group(1)
            
            # 转换为风险描述
            severity_cn = {
                "critical": "严重",
                "major": "重要",
                "minor": "一般"
            }
            severity_text = severity_cn.get(severity, severity)
            
            risks.append(f"{exception_type} ({severity_text})")
        
        return risks
    
    def get_summary(self) -> Dict[str, Any]:
        """获取统计摘要"""
        if "impact_analysis" in self.data:
            return self.data["impact_analysis"].get("summary", {})
        return self.data.get("summary", {})
    
    def get_test_scopes(self) -> List[Dict[str, Any]]:
        """获取推荐测试范围"""
        if "test_scopes" in self.data:
            return self.data["test_scopes"]
        
        # 从JSON格式中提取
        test_scopes = []
        
        # 从场景用例中提取
        if "test_case_recommendations" in self.data:
            scenarios = self.data["test_case_recommendations"].get("scenarios", [])
            for scenario in scenarios:
                scope_type = "正常场景"
                if "异常" in scenario.get("name", "") or "边界" in scenario.get("name", ""):
                    scope_type = "异常场景"
                elif "回归" in scenario.get("name", ""):
                    scope_type = "回归场景"
                
                found = False
                for scope in test_scopes:
                    if scope["type"] == scope_type:
                        scope["items"].append(scenario.get("name", ""))
                        found = True
                        break
                
                if not found:
                    test_scopes.append({
                        "type": scope_type,
                        "items": [scenario.get("name", "")]
                    })
        
        return test_scopes if test_scopes else self.data.get("test_scopes", [])
    
    def get_core_functions(self) -> List[str]:
        """获取核心功能列表"""
        core_functions = []
        
        # 从修改的函数中提取高风险或中风险的功能
        if "impact_analysis" in self.data:
            modified_functions = self.data["impact_analysis"].get("modified_functions", [])
            for func in modified_functions:
                if func.get("impact_level") in ["high", "medium"]:
                    core_functions.append(f"{func.get('function')} ({func.get('file')})")
        
        return core_functions if core_functions else ["待分析"]
    
    def get_risks(self) -> List[str]:
        """获取关联风险列表"""
        risks = self.data.get("risks", [])
        
        # 如果没有风险，从异常用例中提取
        if not risks and "test_case_recommendations" in self.data:
            exceptions = self.data["test_case_recommendations"].get("exceptions", [])
            for exc in exceptions:
                severity = exc.get("severity", "minor")
                severity_cn = {
                    "critical": "严重",
                    "major": "重要",
                    "minor": "一般"
                }
                severity_text = severity_cn.get(severity, severity)
                risks.append(f"{exc.get('type', '未知异常')} ({severity_text})")
        
        return risks if risks else ["待分析"]
    
    def calculate_risk_level(self) -> Tuple[str, str]:
        """
        计算风险级别
        
        Returns:
            (risk_level, risk_reason) 元组
        """
        summary = self.get_summary()
        modified_files = summary.get("total_modified_files", 0)
        modified_functions = summary.get("total_modified_functions", 0)
        
        # 检查是否有高风险函数
        high_risk_functions = 0
        if "impact_analysis" in self.data:
            modified_functions_list = self.data["impact_analysis"].get("modified_functions", [])
            high_risk_functions = sum(1 for f in modified_functions_list if f.get("impact_level") == "high")
        
        # 判断风险级别
        if high_risk_functions > 0 or modified_files > 5 or modified_functions > 20:
            risk_level = "high"
            risk_reason = f"涉及核心交易链路，改动较大（修改文件数: {modified_files}，修改函数数: {modified_functions}，高风险函数数: {high_risk_functions}）"
        elif modified_files > 2 or modified_functions > 10:
            risk_level = "medium"
            risk_reason = f"涉及多个文件或函数修改（修改文件数: {modified_files}，修改函数数: {modified_functions}）"
        else:
            risk_level = "low"
            risk_reason = f"改动较小（修改文件数: {modified_files}，修改函数数: {modified_functions}）"
        
        return risk_level, risk_reason

