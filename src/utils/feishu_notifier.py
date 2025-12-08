"""
飞书群组通知模块
支持发送富文本卡片消息到飞书群组
"""

import json
import os
import sys
import logging
from pathlib import Path
import requests
from typing import Dict, List, Optional, Any
from datetime import datetime

# 添加项目根目录到路径（用于导入配置）
PROJECT_ROOT = Path(__file__).parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings

logger = logging.getLogger(__name__)


class FeishuNotifier:
    """飞书群组通知器"""
    
    def __init__(self, webhook_url: Optional[str] = None):
        """
        初始化飞书通知器
        
        Args:
            webhook_url: 飞书机器人Webhook URL，如果为None则从config/settings.py获取
        """
        # 优先使用传入的参数，其次使用配置文件中的设置
        self.webhook_url = webhook_url or settings.FEISHU_WEBHOOK_URL
        
        # 检查是否为默认占位符值
        if not self.webhook_url or self.webhook_url == "https://open.feishu.cn/open-apis/bot/v2/hook/your-webhook-url":
            raise ValueError(
                "飞书Webhook URL未设置，请在 config/settings.py 中配置 FEISHU_WEBHOOK_URL "
                "或通过 webhook_url 参数传入"
            )
    
    def send_card_message(self, card_content: Dict[str, Any]) -> bool:
        """
        发送飞书卡片消息
        
        Args:
            card_content: 卡片内容字典，符合飞书卡片消息格式
            
        Returns:
            是否发送成功
        """
        payload = {
            "msg_type": "interactive",
            "card": card_content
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
            
            if result.get("code") == 0:
                logger.info("飞书消息发送成功")
                return True
            else:
                error_msg = result.get('msg', '未知错误')
                logger.error(f"飞书消息发送失败: {error_msg}, 响应: {result}")
                return False
                
        except requests.exceptions.RequestException as e:
            error_msg = f"飞书消息发送异常: {e}"
            logger.error(error_msg, exc_info=True)
            if hasattr(e, 'response') and e.response is not None:
                try:
                    error_detail = e.response.json()
                    logger.error(f"错误详情: {error_detail}")
                except:
                    logger.error(f"响应状态码: {e.response.status_code}, 响应内容: {e.response.text[:500]}")
            return False
    
    def create_test_application_card(
        self,
        title: str,
        repository: str,
        pr_title: str,
        developer: str,
        change_summary: str,
        test_scopes: List[Dict[str, Any]],
        core_functions: List[str],
        risks: List[str],
        risk_level: str,
        risk_reason: str,
        pr_url: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        创建提测申请卡片消息
        
        Args:
            title: 标题（如：订单模块 - 重构）
            repository: 仓库名称
            pr_title: PR/MR标题
            developer: 开发者邮箱
            change_summary: 变更摘要
            test_scopes: 推荐测试范围列表，格式：[{"type": "正常场景", "items": [...]}, ...]
            core_functions: 核心功能列表
            risks: 关联风险列表
            risk_level: 风险级别（high/medium/low）
            risk_reason: 风险原因说明
            pr_url: PR链接（可选）
            
        Returns:
            飞书卡片消息字典
        """
        # 风险级别颜色映射
        risk_colors = {
            "high": "red",
            "medium": "orange", 
            "low": "green"
        }
        risk_color = risk_colors.get(risk_level.lower(), "blue")
        
        # 风险级别中文
        risk_level_cn = {
            "high": "高风险",
            "medium": "中风险",
            "low": "低风险"
        }
        risk_level_text = risk_level_cn.get(risk_level.lower(), risk_level)
        
        # 构建测试范围内容
        test_scope_elements = []
        for scope in test_scopes:
            scope_type = scope.get("type", "")
            items = scope.get("items", [])
            
            if items:
                test_scope_elements.append({
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": f"**{scope_type}**\n" + "\n".join([f"- {item}" for item in items])
                    }
                })
        
        # 构建卡片内容
        card = {
            "config": {
                "wide_screen_mode": True,
                "enable_forward": True
            },
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"[提测申请]{title}"
                },
                "template": risk_color
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": "**变更影响评估**\n请审查以下变更影响，决定是否接受提测"
                    }
                },
                {
                    "tag": "hr"
                },
                {
                    "tag": "div",
                    "fields": [
                        {
                            "is_short": True,
                            "text": {
                                "tag": "lark_md",
                                "content": f"**仓库**\n{repository}"
                            }
                        },
                        {
                            "is_short": True,
                            "text": {
                                "tag": "lark_md",
                                "content": f"**PR/MR**\n{pr_title}"
                            }
                        },
                        {
                            "is_short": True,
                            "text": {
                                "tag": "lark_md",
                                "content": f"**开发者**\n{developer}"
                            }
                        }
                    ]
                },
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": f"**变更摘要**\n{change_summary}"
                    }
                },
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": "**推荐测试范围 (AI生成)**"
                    }
                }
            ]
        }
        
        # 添加测试范围
        if test_scope_elements:
            card["elements"].extend(test_scope_elements)
        
        # 添加核心功能
        if core_functions:
            card["elements"].append({
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**核心功能**\n" + "\n".join([f"- {func}" for func in core_functions])
                }
            })
        
            # 添加业务影响范围
            if risks:
                card["elements"].append({
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": f"**业务影响范围**\n" + "\n".join([f"- {risk}" for risk in risks])
                    }
                })
            
            # 添加变更影响评估（原"变更风险评估"，现改为"变更影响评估"）
            card["elements"].append({
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**变更影响评估**\n**{risk_level_text}**\n{risk_reason}"
                }
            })
        
        # 添加操作按钮
        actions = []
        
        # 确认接单按钮（支持交互式回调）
        accept_button = {
            "tag": "button",
            "text": {
                "tag": "plain_text",
                "content": "确认接单(生成用例)"
            },
            "type": "primary",
            "value": {
                "action": "accept",
                "repository": repository,
                "pr_title": pr_title
            }
        }
        
        # 如果提供了回调URL，使用交互式回调
        callback_url = os.getenv("FEISHU_CALLBACK_URL", "")
        if callback_url:
            accept_button["url"] = f"{callback_url}?action=accept&repository={repository}&pr_title={pr_title}"
        
        actions.append(accept_button)
        
        # 驳回按钮
        actions.append({
            "tag": "button",
            "text": {
                "tag": "plain_text",
                "content": "驳回(风险过高/描述不清)"
            },
            "type": "danger",
            "value": {
                "action": "reject",
                "repository": repository,
                "pr_title": pr_title
            }
        })
        
        # 进入 QA 模式按钮（链接到 QA 页面）
        if pr_url:
            actions.append({
                "tag": "button",
                "text": {
                    "tag": "plain_text",
                    "content": "进入 QA 模式"
                },
                "type": "primary",
                "url": pr_url
            })
        
        card["elements"].append({
            "tag": "action",
            "actions": actions
        })
        
        return card
    
    def send_test_application(
        self,
        title: str,
        repository: str,
        pr_title: str,
        developer: str,
        change_summary: str,
        test_scopes: List[Dict[str, Any]],
        core_functions: List[str],
        risks: List[str],
        risk_level: str,
        risk_reason: str,
        pr_url: Optional[str] = None
    ) -> bool:
        """
        发送提测申请消息
        
        Args:
            参数同 create_test_application_card
            
        Returns:
            是否发送成功
        """
        card = self.create_test_application_card(
            title=title,
            repository=repository,
            pr_title=pr_title,
            developer=developer,
            change_summary=change_summary,
            test_scopes=test_scopes,
            core_functions=core_functions,
            risks=risks,
            risk_level=risk_level,
            risk_reason=risk_reason,
            pr_url=pr_url
        )
        
        return self.send_card_message(card)

