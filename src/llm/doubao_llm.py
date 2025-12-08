"""
豆包（Doubao）大模型适配器 - 兼容LangChain接口
"""

import os
from typing import Any, List, Optional, Dict
from openai import OpenAI

# 尝试导入LangChain组件（兼容不同版本）
try:
    from langchain_core.language_models.llms import BaseLLM
    from langchain_core.callbacks.manager import CallbackManagerForLLMRun
    from langchain_core.outputs import LLMResult, Generation
except ImportError:
    try:
        from langchain.llms.base import LLM as BaseLLM
        from langchain.callbacks.manager import CallbackManagerForLLMRun
        from langchain.schema import LLMResult, Generation
    except ImportError:
        raise ImportError("无法导入LangChain LLM基类，请确保已安装langchain-core或langchain")

from pydantic import Field


class DoubaoLLM(BaseLLM):
    """豆包大模型 - LangChain兼容接口"""
    
    model_name: str = Field(default="gpt-4.1-nano-2025-04-14")
    base_url: str = Field(default="https://api.openai-proxy.org/v1")
    api_key: str = Field(default="")
    temperature: float = Field(default=0.0)
    max_tokens: Optional[int] = Field(default=None)
    
    @property
    def _llm_type(self) -> str:
        return "doubao"
    
    def _generate(
        self,
        prompts: List[str],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> LLMResult:
        """
        生成回复（LangChain 1.x 抽象方法）
        
        Args:
            prompts: 提示词列表
            stop: 停止词列表
            run_manager: 回调管理器
            **kwargs: 其他参数
            
        Returns:
            LLMResult对象
        """
        generations = []
        for prompt in prompts:
            text = self._call(prompt, stop=stop, run_manager=run_manager, **kwargs)
            generations.append([Generation(text=text)])
        
        return LLMResult(generations=generations)
    
    def _call(
        self,
        prompt: str,
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> str:
        """调用OpenAI兼容API"""
        # 从环境变量获取API Key（如果未设置）
        api_key = self.api_key or os.getenv("OPENAI_API_KEY", "")
        if not api_key:
            raise ValueError("OPENAI_API_KEY环境变量未设置，或未在初始化时提供api_key")
        
        # 初始化客户端
        client = OpenAI(
            base_url=self.base_url,
            api_key=api_key,
        )
        
        # 构建消息
        messages = [
            {
                "role": "user",
                "content": prompt
            }
        ]
        
        # 调用API
        try:
            response = client.chat.completions.create(
                model=self.model_name,
                messages=messages,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                **kwargs
            )
            
            # 提取回复内容
            if response.choices and len(response.choices) > 0:
                return response.choices[0].message.content
            else:
                return ""
                
        except Exception as e:
            raise RuntimeError(f"OpenAI API调用失败: {e}")
    
    def invoke(self, input: str, **kwargs: Any) -> str:
        """
        调用LLM（LangChain 1.x兼容方法）
        
        Args:
            input: 输入提示词
            **kwargs: 其他参数
            
        Returns:
            LLM响应文本
        """
        return self._call(input, **kwargs)
    
    @property
    def _identifying_params(self) -> Dict[str, Any]:
        """返回识别参数"""
        return {
            "model_name": self.model_name,
            "base_url": self.base_url,
            "temperature": self.temperature,
        }


class DoubaoChatLLM(BaseLLM):
    """豆包聊天模型 - 用于ChatOpenAI接口"""
    
    model_name: str = Field(default="gpt-4.1-nano-2025-04-14")
    base_url: str = Field(default="https://api.openai-proxy.org/v1")
    api_key: str = Field(default="")
    temperature: float = Field(default=0.0)
    max_tokens: Optional[int] = Field(default=None)
    
    @property
    def _llm_type(self) -> str:
        return "doubao-chat"
    
    def _generate(
        self,
        prompts: List[str],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> LLMResult:
        """
        生成回复（LangChain 1.x 抽象方法）
        
        Args:
            prompts: 提示词列表
            stop: 停止词列表
            run_manager: 回调管理器
            **kwargs: 其他参数
            
        Returns:
            LLMResult对象
        """
        generations = []
        for prompt in prompts:
            text = self._call(prompt, stop=stop, run_manager=run_manager, **kwargs)
            generations.append([Generation(text=text)])
        
        return LLMResult(generations=generations)
    
    def _call(
        self,
        prompt: str,
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> str:
        """调用OpenAI兼容API（聊天模式）"""
        api_key = self.api_key or os.getenv("OPENAI_API_KEY", "")
        if not api_key:
            raise ValueError("OPENAI_API_KEY环境变量未设置")
        
        client = OpenAI(
            base_url=self.base_url,
            api_key=api_key,
        )
        
        messages = [
            {
                "role": "user",
                "content": prompt
            }
        ]
        
        try:
            response = client.chat.completions.create(
                model=self.model_name,
                messages=messages,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                **kwargs
            )
            
            if response.choices and len(response.choices) > 0:
                return response.choices[0].message.content
            else:
                return ""
                
        except Exception as e:
            raise RuntimeError(f"OpenAI API调用失败: {e}")
    
    def invoke(self, input: str, **kwargs: Any) -> str:
        """
        调用LLM（LangChain 1.x兼容方法）
        
        Args:
            input: 输入提示词
            **kwargs: 其他参数
            
        Returns:
            LLM响应文本
        """
        return self._call(input, **kwargs)
    
    @property
    def _identifying_params(self) -> Dict[str, Any]:
        return {
            "model_name": self.model_name,
            "base_url": self.base_url,
            "temperature": self.temperature,
        }

