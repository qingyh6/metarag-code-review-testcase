from flask import send_file

import os

import sys  # 新增导入

import logging

import atexit


# --- Vis Page ---
@app.route('/vis')
def vis_page():
    """提供可视化界面的 HTML 页面"""
    vis_dir = os.path.dirname(os.path.abspath(__file__))
    index_path = os.path.join(vis_dir, 'index.html')
    return send_file(index_path)

