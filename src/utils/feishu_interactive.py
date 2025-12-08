"""
飞书交互事件处理模块
处理飞书卡片的交互事件（按钮点击等）
"""

import json
import hmac
import hashlib
import base64
import time
from typing import Dict, Any, Optional
from pathlib import Path

import requests
from config.settings import settings


class FeishuInteractiveHandler:
    """飞书交互事件处理器"""
    
    def __init__(self, webhook_url: Optional[str] = None):
        """
        初始化处理器
        
        Args:
            webhook_url: 飞书机器人Webhook URL
        """
        self.webhook_url = webhook_url or settings.FEISHU_WEBHOOK_URL
    
    def verify_signature(self, timestamp: str, nonce: str, body: str, signature: str) -> bool:
        """
        验证飞书请求签名
        
        Args:
            timestamp: 时间戳
            nonce: 随机字符串
            body: 请求体
            signature: 签名
            
        Returns:
            是否验证通过
        """
        # 注意：这里需要配置飞书的加密密钥
        # 如果使用Webhook方式，可能不需要签名验证
        # 如果使用交互式卡片，需要配置encrypt_key
        return True  # 简化处理，实际使用时需要实现签名验证
    
    def parse_interactive_event(self, event_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        解析交互事件数据
        
        Args:
            event_data: 飞书事件数据
            
        Returns:
            解析后的事件信息
        """
        action = event_data.get("action", {})
        value = action.get("value", {})
        
        return {
            "action": value.get("action", ""),
            "repository": value.get("repository", ""),
            "pr_title": value.get("pr_title", ""),
            "user_id": event_data.get("user_id", ""),
            "open_id": event_data.get("open_id", ""),
            "timestamp": event_data.get("timestamp", "")
        }
    
    def handle_accept_action(
        self,
        repository: str,
        pr_title: str,
        analysis_file: str,
        output_dir: str = "./test_cases_output"
    ) -> Dict[str, Any]:
        """
        处理"确认接单"操作
        
        Args:
            repository: 仓库名称
            pr_title: PR标题
            analysis_file: 变更影响分析文件路径
            output_dir: 测试用例输出目录
            
        Returns:
            处理结果
        """
        from .test_case_generator import TestCaseGenerator
        
        try:
            # 生成测试用例
            generator = TestCaseGenerator(analysis_file)
            test_cases = generator.generate_test_cases()
            
            # 保存测试用例
            output_dir_path = Path(output_dir)
            output_dir_path.mkdir(parents=True, exist_ok=True)
            
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            output_file = output_dir_path / f"test_cases_{repository}_{timestamp}.json"
            generator.save_test_cases(str(output_file), test_cases)
            
            return {
                "success": True,
                "message": "测试用例生成成功",
                "output_file": str(output_file),
                "summary": test_cases["summary"]
            }
        except Exception as e:
            return {
                "success": False,
                "message": f"测试用例生成失败: {str(e)}",
                "error": str(e)
            }
    
    def send_test_cases_notification(
        self,
        test_cases_result: Dict[str, Any],
        repository: str,
        pr_title: str
    ) -> bool:
        """
        发送测试用例生成结果通知
        
        Args:
            test_cases_result: 测试用例生成结果
            repository: 仓库名称
            pr_title: PR标题
            
        Returns:
            是否发送成功
        """
        if test_cases_result["success"]:
            summary = test_cases_result["summary"]
            content = f"""✅ **测试用例生成成功**

📊 **统计摘要**
- 单元测试用例: {summary['total_unit_tests']} 个
- 集成测试用例: {summary['total_integration_tests']} 个
- 异常测试用例: {summary['total_exception_tests']} 个
- 场景测试用例: {summary['total_scenario_tests']} 个

📁 **输出文件**: `{test_cases_result['output_file']}`

请查看生成的测试用例文件，并根据实际情况进行调整。
"""
        else:
            content = f"""❌ **测试用例生成失败**

**错误信息**: {test_cases_result['message']}

请检查变更影响分析文件是否正确。
"""
        
        # 发送通知
        payload = {
            "msg_type": "interactive",
            "card": {
                "config": {
                    "wide_screen_mode": True
                },
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": f"测试用例生成结果 - {repository}"
                    },
                    "template": "green" if test_cases_result["success"] else "red"
                },
                "elements": [
                    {
                        "tag": "div",
                        "text": {
                            "tag": "lark_md",
                            "content": content
                        }
                    }
                ]
            }
        }
        
        try:
            response = requests.post(
                self.webhook_url,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=10
            )
            response.raise_for_status()
            result = response.json()
            return result.get("code") == 0
        except Exception as e:
            print(f"发送通知失败: {e}")
            return False




























