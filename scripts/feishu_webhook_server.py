#!/usr/bin/env python3
"""
飞书Webhook服务器
接收飞书交互事件并处理（按钮点击等）
"""

import argparse
import json
import sys
from pathlib import Path
from flask import Flask, request, jsonify

# 添加项目根目录到路径
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.utils.feishu_interactive import FeishuInteractiveHandler
from config.settings import settings

app = Flask(__name__)


@app.route('/feishu/webhook', methods=['POST'])
def handle_webhook():
    """处理飞书Webhook请求"""
    try:
        data = request.json
        
        # 飞书交互式卡片事件
        if data.get("type") == "interactive":
            return handle_interactive_event(data)
        
        # 其他类型的事件
        return jsonify({"code": 0, "msg": "success"})
    
    except Exception as e:
        print(f"处理Webhook请求失败: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "msg": str(e)}), 500


def handle_interactive_event(data: dict):
    """处理交互式卡片事件"""
    handler = FeishuInteractiveHandler()
    
    # 解析事件
    event_info = handler.parse_interactive_event(data)
    action = event_info["action"]
    
    if action == "accept":
        # 确认接单 - 生成测试用例
        repository = event_info["repository"]
        pr_title = event_info["pr_title"]
        
        # 查找对应的变更影响分析文件
        # 这里可以根据repository和pr_title查找，或者从事件中传递文件路径
        analysis_file = Path("./change_impact_analysis.json")
        
        if not analysis_file.exists():
            return jsonify({
                "code": 1,
                "msg": f"变更影响分析文件不存在: {analysis_file}"
            })
        
        # 生成测试用例
        result = handler.handle_accept_action(
            repository=repository,
            pr_title=pr_title,
            analysis_file=str(analysis_file)
        )
        
        # 发送通知
        handler.send_test_cases_notification(
            result,
            repository,
            pr_title
        )
        
        return jsonify({
            "code": 0,
            "msg": "测试用例生成成功",
            "data": result
        })
    
    elif action == "reject":
        # 驳回操作
        return jsonify({
            "code": 0,
            "msg": "已记录驳回操作"
        })
    
    else:
        return jsonify({
            "code": 0,
            "msg": "未知操作"
        })


@app.route('/health', methods=['GET'])
def health():
    """健康检查"""
    return jsonify({"status": "ok"})


def main():
    parser = argparse.ArgumentParser(description="飞书Webhook服务器")
    parser.add_argument(
        "--host",
        type=str,
        default="0.0.0.0",
        help="服务器地址（默认: 0.0.0.0）"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=5000,
        help="服务器端口（默认: 5000）"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="启用调试模式"
    )
    
    args = parser.parse_args()
    
    print("=" * 80)
    print("飞书Webhook服务器")
    print("=" * 80)
    print(f"服务器地址: http://{args.host}:{args.port}")
    print(f"Webhook路径: http://{args.host}:{args.port}/feishu/webhook")
    print(f"健康检查: http://{args.host}:{args.port}/health")
    print()
    print("⚠️  注意: 请确保飞书机器人已配置回调URL")
    print("=" * 80)
    print()
    
    app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()




























