"""
测试用例生成器
基于变更影响分析数据生成详细的测试用例（单元测试、链路测试、异常场景测试等）
"""

import json
from typing import Dict, List, Any, Optional, Tuple
from pathlib import Path
from datetime import datetime

from openai import OpenAI

from .change_impact_parser import ChangeImpactParser
from ..llm import DoubaoLLM
from config.settings import settings


class TestCaseGenerator:
    """测试用例生成器"""
    
    def __init__(self, analysis_file: str, model_name: Optional[str] = None):
        """
        初始化测试用例生成器
        
        Args:
            analysis_file: 变更影响分析文件路径
            model_name: LLM模型名称（可选）
        """
        self.parser = ChangeImpactParser(analysis_file)
        self.llm = DoubaoLLM(
            model_name=model_name or settings.DEFAULT_MODEL,
            base_url=settings.OPENAI_BASE_URL,
            api_key=settings.OPENAI_API_KEY,
            temperature=0.3
        )
    
    def generate_test_cases(self) -> Dict[str, Any]:
        """
        生成完整的测试用例
        
        Returns:
            包含各类测试用例的字典
        """
        data = self.parser.data
        
        test_cases = {
            "unit_tests": [],  # 单元测试
            "integration_tests": [],  # 集成测试/链路测试
            "exception_tests": [],  # 异常场景测试
            "scenario_tests": [],  # 场景测试
            "summary": {
                "total_unit_tests": 0,
                "total_integration_tests": 0,
                "total_exception_tests": 0,
                "total_scenario_tests": 0,
                "generated_at": datetime.now().isoformat()
            }
        }
        
        # 1. 生成单元测试（基于method_level）
        if "ast_fingerprint_matches" in data and "method_level" in data["ast_fingerprint_matches"]:
            test_cases["unit_tests"] = self._generate_unit_tests(
                data["ast_fingerprint_matches"]["method_level"]
            )
            test_cases["summary"]["total_unit_tests"] = len(test_cases["unit_tests"])
        
        # 2. 生成链路测试（基于chain_level）
        if "ast_fingerprint_matches" in data and "chain_level" in data["ast_fingerprint_matches"]:
            test_cases["integration_tests"] = self._generate_integration_tests(
                data["ast_fingerprint_matches"]["chain_level"]
            )
            test_cases["summary"]["total_integration_tests"] = len(test_cases["integration_tests"])
        
        # 3. 生成异常场景测试（基于exception_level）
        if "ast_fingerprint_matches" in data and "exception_level" in data["ast_fingerprint_matches"]:
            test_cases["exception_tests"] = self._generate_exception_tests(
                data["ast_fingerprint_matches"]["exception_level"]
            )
            test_cases["summary"]["total_exception_tests"] = len(test_cases["exception_tests"])
        
        # 4. 生成场景测试（基于scenario_level）
        if "ast_fingerprint_matches" in data and "scenario_level" in data["ast_fingerprint_matches"]:
            test_cases["scenario_tests"] = self._generate_scenario_tests(
                data["ast_fingerprint_matches"]["scenario_level"]
            )
            test_cases["summary"]["total_scenario_tests"] = len(test_cases["scenario_tests"])
        
        return test_cases
    
    def _generate_unit_tests(self, method_level_cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """生成单元测试用例"""
        unit_tests = []
        
        for method_case in method_level_cases:
            function_name = method_case.get("component_name", "")
            file_path = method_case.get("file_path", "")
            summary = method_case.get("summary", "")
            atomic_scenarios = method_case.get("atomic_scenarios", [])
            
            # 为每个原子场景生成测试用例
            for scenario in atomic_scenarios:
                # 调用 OpenAI 生成步骤/预期（若失败则退回简单抽取）
                gen_steps, gen_expected = self._llm_generate_steps_and_expected(
                    function_name=function_name,
                    summary=summary,
                    scenario=scenario,
                    file_path=file_path,
                )
                test_case = {
                    "test_name": f"test_{function_name}_{scenario.get('title', 'default')}",
                    "function": function_name,
                    "file_path": file_path,
                    "scenario": scenario.get("title", ""),
                    "category": scenario.get("category", "functional"),
                    "priority": scenario.get("priority", "medium"),
                    "description": scenario.get("description", ""),
                    "test_code": self._generate_test_code(function_name, summary, scenario),
                    "test_steps": gen_steps or self._extract_test_steps(scenario.get("description", "")),
                    "expected_result": "; ".join(gen_expected) if gen_expected else self._extract_expected_result(scenario.get("description", "")),
                    "expected_results": gen_expected or [self._extract_expected_result(scenario.get("description", ""))],
                }
                unit_tests.append(test_case)
        
        return unit_tests
    
    def _generate_integration_tests(self, chain_level_cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """生成集成测试/链路测试用例"""
        integration_tests = []
        
        for chain_case in chain_level_cases:
            chain_title = chain_case.get("title", "")
            chain_flow = chain_case.get("chain_flow", [])
            validation_points = chain_case.get("validation_points", [])
            risk_level = chain_case.get("risk_level", "medium")
            
            test_case = {
                "test_name": f"test_chain_{chain_title.replace(' ', '_').replace('/', '_')}",
                "chain_title": chain_title,
                "modules_involved": chain_case.get("modules_involved", []),
                "chain_flow": chain_flow,
                "risk_level": risk_level,
                "validation_points": validation_points,
                "test_code": self._generate_chain_test_code(chain_case),
                "test_steps": self._extract_chain_test_steps(chain_case),
                "expected_result": "链路整体业务数据与数据库状态保持一致，无异常抛出"
            }
            integration_tests.append(test_case)
        
        return integration_tests
    
    def _generate_exception_tests(self, exception_level_cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """生成异常场景测试用例"""
        exception_tests = []
        
        for exception_case in exception_level_cases:
            exception_type = exception_case.get("exception_type", "")
            severity = exception_case.get("severity", "minor")
            trigger_conditions = exception_case.get("trigger_conditions", [])
            expected_results = exception_case.get("expected_results", [])
            
            test_case = {
                "test_name": f"test_exception_{exception_type}",
                "exception_type": exception_type,
                "severity": severity,
                "trigger_conditions": trigger_conditions,
                "expected_results": expected_results,
                "test_code": self._generate_exception_test_code(exception_case),
                "test_steps": trigger_conditions,
                "expected_result": "; ".join(expected_results)
            }
            exception_tests.append(test_case)
        
        return exception_tests
    
    def _generate_scenario_tests(self, scenario_level_cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """生成场景测试用例"""
        scenario_tests = []
        
        for scenario_case in scenario_level_cases:
            title = scenario_case.get("title", "")
            category = scenario_case.get("category", "functional")
            priority = scenario_case.get("priority", "medium")
            steps = scenario_case.get("steps", [])
            expected_results = scenario_case.get("expected_results", [])
            
            test_case = {
                "test_name": f"test_scenario_{title.replace(' ', '_')}",
                "scenario_title": title,
                "category": category,
                "priority": priority,
                "description": scenario_case.get("description", ""),
                "pre_conditions": scenario_case.get("pre_conditions", []),
                "test_steps": steps,
                "expected_results": expected_results,
                "test_code": self._generate_scenario_test_code(scenario_case),
                "verification_methods": scenario_case.get("verification_methods", [])
            }
            scenario_tests.append(test_case)
        
        return scenario_tests

    def _llm_generate_steps_and_expected(
        self,
        function_name: str,
        summary: str,
        scenario: Dict[str, Any],
        file_path: str,
    ) -> Tuple[List[str], List[str]]:
        """
        调用 OpenAI 模型生成 Given-When-Then 风格的步骤与预期结果。
        失败时返回空列表，调用方会回退到简单抽取。
        """
        try:
            client = OpenAI(
                base_url=getattr(settings, "OPENAI_BASE_URL", ""),
                api_key=getattr(settings, "OPENAI_API_KEY", ""),
            )
            model = getattr(settings, "OPENAI_MODEL", None) or getattr(settings, "DEFAULT_MODEL", "gpt-4.1-nano-2025-04-14")

            prompt = f"""你是测试专家，请为函数生成结构化测试步骤与预期结果。

函数: {function_name}
文件: {file_path}
摘要: {summary}
场景标题: {scenario.get('title', '')}
场景描述: {scenario.get('description', '')}
类别: {scenario.get('category', 'functional')}
优先级: {scenario.get('priority', 'medium')}

请输出 JSON，格式如下（steps 和 expected_results 均为 3-6 条的数组，使用简洁句子，包含关键断言点）：
{{
  "steps": ["Given ...", "When ...", "Then ..."],
  "expected_results": ["..."]
}}
只输出 JSON。"""

            resp = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.4,
            )
            content = resp.choices[0].message.content if resp.choices else ""
            if not content:
                return [], []
            start = content.find("{")
            end = content.rfind("}")
            if start == -1 or end == -1 or end <= start:
                return [], []
            import json

            obj = json.loads(content[start : end + 1])
            steps = obj.get("steps") or []
            expected = obj.get("expected_results") or []
            # 只保留非空字符串
            steps = [s for s in steps if isinstance(s, str) and s.strip()]
            expected = [e for e in expected if isinstance(e, str) and e.strip()]
            return steps, expected
        except Exception:
            return [], []
    
    def _generate_test_code(self, function_name: str, summary: str, scenario: Dict[str, Any]) -> str:
        """使用LLM生成测试代码"""
        prompt = f"""请为以下函数生成Python pytest单元测试代码。

函数名: {function_name}
函数摘要: {summary}
测试场景: {scenario.get('title', '')}
场景描述: {scenario.get('description', '')}
测试类别: {scenario.get('category', 'functional')}
优先级: {scenario.get('priority', 'medium')}

要求:
1. 使用pytest框架
2. 测试函数名以test_开头
3. 包含完整的测试步骤和断言
4. 包含必要的mock和fixture
5. 代码要可以直接运行

请只返回Python测试代码，不要包含其他说明："""
        
        try:
            code = self.llm.invoke(prompt)
            return code.strip()
        except Exception as e:
            return f"# LLM生成失败: {e}\n# 请手动编写测试用例"
    
    def _generate_chain_test_code(self, chain_case: Dict[str, Any]) -> str:
        """生成链路测试代码"""
        prompt = f"""请为以下跨模块链路生成Python pytest集成测试代码。

链路标题: {chain_case.get('title', '')}
涉及模块: {', '.join(chain_case.get('modules_involved', []))}
链路流程: {chain_case.get('chain_flow', [])}
验证点: {chr(10).join(chain_case.get('validation_points', [])[:5])}
风险级别: {chain_case.get('risk_level', 'medium')}

要求:
1. 使用pytest框架
2. 测试完整的调用链路
3. 验证每个模块间的数据传递
4. 包含异常处理测试
5. 代码要可以直接运行

请只返回Python测试代码，不要包含其他说明："""
        
        try:
            code = self.llm.invoke(prompt)
            return code.strip()
        except Exception as e:
            return f"# LLM生成失败: {e}\n# 请手动编写测试用例"
    
    def _generate_exception_test_code(self, exception_case: Dict[str, Any]) -> str:
        """生成异常测试代码"""
        prompt = f"""请为以下异常场景生成Python pytest异常测试代码。

异常类型: {exception_case.get('exception_type', '')}
严重程度: {exception_case.get('severity', 'minor')}
触发条件: {chr(10).join(exception_case.get('trigger_conditions', [])[:3])}
预期结果: {chr(10).join(exception_case.get('expected_results', [])[:3])}

要求:
1. 使用pytest框架
2. 测试异常触发条件
3. 验证异常处理逻辑
4. 包含异常恢复测试
5. 代码要可以直接运行

请只返回Python测试代码，不要包含其他说明："""
        
        try:
            code = self.llm.invoke(prompt)
            return code.strip()
        except Exception as e:
            return f"# LLM生成失败: {e}\n# 请手动编写测试用例"
    
    def _generate_scenario_test_code(self, scenario_case: Dict[str, Any]) -> str:
        """生成场景测试代码"""
        prompt = f"""请为以下业务场景生成Python pytest场景测试代码。

场景标题: {scenario_case.get('title', '')}
场景描述: {scenario_case.get('description', '')}
测试类别: {scenario_case.get('category', 'functional')}
优先级: {scenario_case.get('priority', 'medium')}
前置条件: {chr(10).join(scenario_case.get('pre_conditions', [])[:5])}
测试步骤: {chr(10).join(scenario_case.get('steps', [])[:10])}
预期结果: {chr(10).join(scenario_case.get('expected_results', []))}

要求:
1. 使用pytest框架
2. 完整的业务场景测试
3. 包含前置条件设置
4. 验证所有测试步骤
5. 代码要可以直接运行

请只返回Python测试代码，不要包含其他说明："""
        
        try:
            code = self.llm.invoke(prompt)
            return code.strip()
        except Exception as e:
            return f"# LLM生成失败: {e}\n# 请手动编写测试用例"
    
    def _extract_test_steps(self, description: str) -> List[str]:
        """从描述中提取测试步骤"""
        # 简单的步骤提取逻辑
        steps = []
        lines = description.split('\n')
        for line in lines:
            if '调用' in line or '输入' in line or '断言' in line:
                steps.append(line.strip())
        return steps if steps else ["1. 准备测试数据", "2. 执行函数", "3. 验证结果"]
    
    def _extract_expected_result(self, description: str) -> str:
        """从描述中提取预期结果"""
        if "断言" in description:
            # 提取断言部分
            parts = description.split("断言")
            if len(parts) > 1:
                return parts[1].strip()
        return "函数返回预期结果，无异常抛出"
    
    def _extract_chain_test_steps(self, chain_case: Dict[str, Any]) -> List[str]:
        """提取链路测试步骤"""
        steps = []
        validation_points = chain_case.get("validation_points", [])
        for i, point in enumerate(validation_points[:10], 1):
            steps.append(f"{i}. {point}")
        return steps if steps else ["1. 初始化链路", "2. 执行链路调用", "3. 验证链路结果"]
    
    def save_test_cases(self, output_file: str, test_cases: Dict[str, Any]):
        """
        保存测试用例到文件
        
        Args:
            output_file: 输出文件路径
            test_cases: 测试用例字典
        """
        output_path = Path(output_file)
        
        # 保存JSON格式
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(test_cases, f, ensure_ascii=False, indent=2)
        
        # 同时生成可读的文本格式
        txt_path = output_path.with_suffix(".txt")
        self._save_text_format(txt_path, test_cases)
    
    def _save_text_format(self, txt_path: Path, test_cases: Dict[str, Any]):
        """保存文本格式的测试用例"""
        lines = []
        lines.append("=" * 80)
        lines.append("测试用例生成报告")
        lines.append("=" * 80)
        lines.append("")
        
        summary = test_cases["summary"]
        lines.append("📊 统计摘要")
        lines.append("-" * 80)
        lines.append(f"生成时间: {summary['generated_at']}")
        lines.append(f"单元测试用例数: {summary['total_unit_tests']}")
        lines.append(f"集成测试用例数: {summary['total_integration_tests']}")
        lines.append(f"异常测试用例数: {summary['total_exception_tests']}")
        lines.append(f"场景测试用例数: {summary['total_scenario_tests']}")
        lines.append("")
        
        # 单元测试
        if test_cases["unit_tests"]:
            lines.append("=" * 80)
            lines.append("单元测试用例")
            lines.append("=" * 80)
            for i, test in enumerate(test_cases["unit_tests"], 1):
                lines.append(f"\n【测试用例 {i}】")
                lines.append(f"测试名称: {test['test_name']}")
                lines.append(f"函数: {test['function']}")
                lines.append(f"文件: {test['file_path']}")
                lines.append(f"场景: {test['scenario']}")
                lines.append(f"类别: {test['category']}")
                lines.append(f"优先级: {test['priority']}")
                lines.append(f"描述: {test['description']}")
                lines.append(f"\n测试步骤:")
                for step in test['test_steps']:
                    lines.append(f"  - {step}")
                lines.append(f"\n预期结果: {test['expected_result']}")
                lines.append(f"\n测试代码:\n{test['test_code']}")
                lines.append("\n" + "-" * 80)
        
        # 集成测试
        if test_cases["integration_tests"]:
            lines.append("\n" + "=" * 80)
            lines.append("集成测试/链路测试用例")
            lines.append("=" * 80)
            for i, test in enumerate(test_cases["integration_tests"], 1):
                lines.append(f"\n【测试用例 {i}】")
                lines.append(f"测试名称: {test['test_name']}")
                lines.append(f"链路标题: {test['chain_title']}")
                lines.append(f"涉及模块: {', '.join(test['modules_involved'])}")
                lines.append(f"风险级别: {test['risk_level']}")
                lines.append(f"\n链路流程: {test['chain_flow']}")
                lines.append(f"\n验证点:")
                for point in test['validation_points'][:5]:
                    lines.append(f"  - {point}")
                lines.append(f"\n测试代码:\n{test['test_code']}")
                lines.append("\n" + "-" * 80)
        
        # 异常测试
        if test_cases["exception_tests"]:
            lines.append("\n" + "=" * 80)
            lines.append("异常场景测试用例")
            lines.append("=" * 80)
            for i, test in enumerate(test_cases["exception_tests"], 1):
                lines.append(f"\n【测试用例 {i}】")
                lines.append(f"测试名称: {test['test_name']}")
                lines.append(f"异常类型: {test['exception_type']}")
                lines.append(f"严重程度: {test['severity']}")
                lines.append(f"\n触发条件:")
                for condition in test['trigger_conditions'][:3]:
                    lines.append(f"  - {condition}")
                lines.append(f"\n预期结果: {test['expected_result']}")
                lines.append(f"\n测试代码:\n{test['test_code']}")
                lines.append("\n" + "-" * 80)
        
        # 场景测试
        if test_cases["scenario_tests"]:
            lines.append("\n" + "=" * 80)
            lines.append("场景测试用例")
            lines.append("=" * 80)
            for i, test in enumerate(test_cases["scenario_tests"], 1):
                lines.append(f"\n【测试用例 {i}】")
                lines.append(f"测试名称: {test['test_name']}")
                lines.append(f"场景标题: {test['scenario_title']}")
                lines.append(f"类别: {test['category']}")
                lines.append(f"优先级: {test['priority']}")
                lines.append(f"\n前置条件:")
                for condition in test['pre_conditions'][:5]:
                    lines.append(f"  - {condition}")
                lines.append(f"\n测试步骤:")
                for step in test['test_steps'][:10]:
                    lines.append(f"  - {step}")
                lines.append(f"\n预期结果:")
                for result in test['expected_results']:
                    lines.append(f"  - {result}")
                lines.append(f"\n测试代码:\n{test['test_code']}")
                lines.append("\n" + "-" * 80)
        
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

