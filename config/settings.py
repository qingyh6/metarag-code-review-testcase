"""
配置管理
"""
import json
import os
from pathlib import Path
from typing import Dict, List, Optional
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()


class Settings:
    """应用配置"""

    # OpenAI / 兼容接口配置（用于代码评审、风险分析等）
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    OPENAI_BASE_URL: str = os.getenv("OPENAI_BASE_URL", "https://api.openai-proxy.org/v1")
    DEFAULT_MODEL: str = os.getenv("DEFAULT_MODEL", "gpt-4.1-nano-2025-04-14")
 
    TEMPERATURE: float = float(os.getenv("TEMPERATURE", "0.0"))
    
    # 摘要生成配置
    SUMMARY_OUTPUT_DIR: str = os.getenv("SUMMARY_OUTPUT_DIR", "./summaries")
    MAX_CODE_LENGTH: int = int(os.getenv("MAX_CODE_LENGTH", "2000"))
    
    # PR分析输出配置
    PR_ANALYSIS_OUTPUT_DIR: str = os.getenv("PR_ANALYSIS_OUTPUT_DIR", "./pr_analysis_output")
    
    # 用例知识库配置（供 QA 界面和脚本统一使用）
    # - TESTCASE_KB_REPO: 用例知识库对应的代码仓库（本地路径或 GitHub 仓库地址）
    # - TESTCASE_KB_BRANCH: 远程仓库分支（如果是 GitHub 仓库）
    # - TESTCASE_KB_OUTPUT_DIR: 用例知识库 JSON 输出目录，默认 ./test_case_kb
    # - TESTCASE_KB_JSON_PATH: 已生成的用例知识库 JSON 文件路径（如果直接使用现有文件）
    TESTCASE_KB_REPO: str = os.getenv("TESTCASE_KB_REPO", "")
    TESTCASE_KB_BRANCH: str = os.getenv("TESTCASE_KB_BRANCH", "main")
    TESTCASE_KB_OUTPUT_DIR: str = os.getenv("TESTCASE_KB_OUTPUT_DIR", "./test_case_kb")
    TESTCASE_KB_JSON_PATH: str = os.getenv("TESTCASE_KB_JSON_PATH", "")
    
    # 向量库配置
    VECTOR_STORE_TYPE: str = os.getenv("VECTOR_STORE_TYPE", "chroma")
    VECTOR_STORE_PATH: str = os.getenv("VECTOR_STORE_PATH", "./chroma_db")
    
    # 代码库处理配置
    DEFAULT_EXCLUDE_DIRS: List[str] = [
        '.git',
        '__pycache__',
        'node_modules',
        '.venv',
        'venv',
        '.pytest_cache',
        '.mypy_cache',
        '.tox',
        'dist',
        'build',
        '*.egg-info'
    ]
    
    DEFAULT_EXCLUDE_FILES: List[str] = [
        '__init__.py',  # 可选：排除__init__.py
    ]
    
    # 支持的文件扩展名
    SUPPORTED_EXTENSIONS: List[str] = ['.py', '.cpp', '.c', '.h', '.hpp', '.cc', '.cxx']  # 支持Python和C++

    # VCS / PR 服务配置
    GITHUB_TOKEN: str = os.getenv("GITHUB_TOKEN", "")
    GITHUB_API_URL: str = os.getenv("GITHUB_API_URL", "https://api.github.com")
    _GITLAB_PROJECT_CONFIGS_RAW: str = os.getenv("GITLAB_PROJECT_CONFIGS", "{}")
    try:
        GITLAB_PROJECT_CONFIGS: Dict[str, Dict[str, str]] = json.loads(_GITLAB_PROJECT_CONFIGS_RAW)
    except json.JSONDecodeError:
        GITLAB_PROJECT_CONFIGS = {}
    
    # 飞书集成配置
    # 请在此处配置您的飞书机器人Webhook URL
    FEISHU_WEBHOOK_URL: str = os.getenv("FEISHU_WEBHOOK_URL", "")
    
    # Redis 缓存配置（用于缓存风险分析结果）
    REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
    REDIS_DB: int = int(os.getenv("REDIS_DB", "0"))
    REDIS_PASSWORD: Optional[str] = os.getenv("REDIS_PASSWORD", None)
    # 风险分析结果缓存过期时间（秒），默认 1 小时
    RISK_ASSESSMENT_CACHE_EXPIRE: int = int(os.getenv("RISK_ASSESSMENT_CACHE_EXPIRE", "3600"))
    
    @classmethod
    def validate(cls):
        """验证配置"""
        if not cls.OPENAI_API_KEY:
            raise ValueError("OPENAI_API_KEY环境变量未设置")
        
        if not Path(cls.SUMMARY_OUTPUT_DIR).parent.exists():
            raise ValueError(f"摘要输出目录的父目录不存在: {cls.SUMMARY_OUTPUT_DIR}")


# 全局配置实例
settings = Settings()

