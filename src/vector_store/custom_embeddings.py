"""
自定义 Embeddings 类，使用 OpenAI SDK 进行向量化
"""

from typing import List, Optional
from openai import OpenAI

# 尝试导入 LangChain Embeddings 基类
try:
    from langchain_core.embeddings import Embeddings
except ImportError:
    try:
        from langchain.embeddings.base import Embeddings
    except ImportError:
        raise ImportError("无法导入 LangChain Embeddings 基类，请确保已安装 langchain-core 或 langchain")


class CustomOpenAIEmbeddings(Embeddings):
    """
    自定义 OpenAI Embeddings 类，使用 OpenAI SDK 进行向量化
    兼容 LangChain Embeddings 接口
    """
    
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str = "text-embedding-ada-002",
    ):
        """
        初始化自定义 Embeddings
        
        Args:
            base_url: API 基础 URL（需要包含 /v1 后缀）
            api_key: API 密钥
            model: 嵌入模型名称
        """
        self.client = OpenAI(
            base_url=base_url,
            api_key=api_key,
        )
        self.model = model
    
    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """
        将文档列表转换为向量列表
        
        Args:
            texts: 文档文本列表
            
        Returns:
            向量列表，每个向量是一个浮点数列表
        """
        # 调用 OpenAI Embeddings API
        response = self.client.embeddings.create(
            model=self.model,
            input=texts,
        )
        
        # 提取向量
        embeddings = [item.embedding for item in response.data]
        return embeddings
    
    def embed_query(self, text: str) -> List[float]:
        """
        将查询文本转换为向量
        
        Args:
            text: 查询文本
            
        Returns:
            向量（浮点数列表）
        """
        # 调用 OpenAI Embeddings API
        response = self.client.embeddings.create(
            model=self.model,
            input=[text],
        )
        
        # 返回第一个（也是唯一的）向量
        return response.data[0].embedding






























