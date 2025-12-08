"""
将摘要JSON文件转换为向量库
"""

import json
import os
from pathlib import Path
from typing import List, Dict, Any, Optional
from langchain_core.documents import Document
from tqdm import tqdm

# 尝试导入向量库（兼容不同版本）
try:
    from langchain_community.vectorstores import Chroma
except ImportError:
    try:
        from langchain.vectorstores import Chroma
    except ImportError:
        raise ImportError("无法导入Chroma，请安装langchain-community或langchain")

# 尝试导入embedding（兼容不同版本）
try:
    from langchain_openai import OpenAIEmbeddings
except ImportError:
    try:
        from langchain_community.embeddings import OpenAIEmbeddings
    except ImportError:
        try:
            from langchain.embeddings import OpenAIEmbeddings
        except ImportError:
            pass  # 允许使用其他embedding

# 尝试导入HuggingFace embedding（本地模型，无需API）
try:
    from langchain_community.embeddings import HuggingFaceEmbeddings
except ImportError:
    try:
        from langchain.embeddings import HuggingFaceEmbeddings
    except ImportError:
        HuggingFaceEmbeddings = None


class SummaryToVectorStore:
    """将摘要文件转换为向量库"""
    
    def __init__(
        self,
        vector_store_path: str = "./chroma_db",
        embedding_model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        embedding_type: str = "auto"  # "openai", "huggingface", "auto"
    ):
        """
        初始化向量库转换器
        
        Args:
            vector_store_path: 向量库存储路径
            embedding_model: 嵌入模型名称
                - OpenAI: "text-embedding-ada-002" (默认)
                - HuggingFace: "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
            api_key: API密钥（如果不提供，从环境变量读取）
            base_url: API基础URL（用于豆包等自定义API）
            embedding_type: embedding类型
                - "openai": 使用OpenAI API（需要网络和API Key）
                - "huggingface": 使用本地HuggingFace模型（无需网络）
                - "auto": 自动选择（优先尝试本地模型）
        """
        self.vector_store_path = Path(vector_store_path)
        self.vector_store_path.mkdir(parents=True, exist_ok=True)
        
        # 初始化embedding模型
        self.embeddings = self._init_embeddings(
            embedding_type=embedding_type,
            embedding_model=embedding_model,
            api_key=api_key,
            base_url=base_url
        )
        
        self.vectorstore = None
    
    def _init_embeddings(
        self,
        embedding_type: str,
        embedding_model: Optional[str],
        api_key: Optional[str],
        base_url: Optional[str]
    ):
        """初始化embedding模型"""
        
        # 自动选择：优先使用本地模型
        if embedding_type == "auto":
            if HuggingFaceEmbeddings is not None:
                print("使用本地HuggingFace embedding模型（无需网络）")
                embedding_type = "huggingface"
            else:
                print("尝试使用OpenAI embedding API")
                embedding_type = "openai"
        
        # HuggingFace本地模型（推荐，无需网络）
        if embedding_type == "huggingface":
            if HuggingFaceEmbeddings is None:
                raise ImportError(
                    "HuggingFaceEmbeddings未安装。请运行: pip install sentence-transformers"
                )
            
            model_name = embedding_model or "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
            print(f"加载本地embedding模型: {model_name}")
            
            return HuggingFaceEmbeddings(
                model_name=model_name,
                model_kwargs={'device': 'cpu'}  # 使用CPU，如果有GPU可以改为'cuda'
            )
        
        # OpenAI API（需要网络连接）
        elif embedding_type == "openai":
            if api_key and base_url:
                # 使用自定义API（如豆包）
                print(f"使用自定义embedding API: {base_url}")
                return OpenAIEmbeddings(
                    openai_api_key=api_key or os.getenv("OPENAI_API_KEY", ""),
                    openai_api_base=base_url,
                    model=embedding_model or "text-embedding-ada-002"
                )
            else:
                # 使用OpenAI API
                openai_key = api_key or os.getenv("OPENAI_API_KEY", "")
                if not openai_key:
                    raise ValueError(
                        "OPENAI_API_KEY未设置。\n"
                        "解决方案：\n"
                        "1. 设置环境变量: export OPENAI_API_KEY='your-key'\n"
                        "2. 或使用本地模型: --embedding-type huggingface"
                    )
                
                print("使用OpenAI embedding API")
                return OpenAIEmbeddings(
                    openai_api_key=openai_key,
                    model=embedding_model or "text-embedding-ada-002"
                )
        
        else:
            raise ValueError(f"不支持的embedding类型: {embedding_type}")
    
    def load_summaries_from_dir(self, summaries_dir: str) -> List[Document]:
        """
        从摘要目录加载所有摘要文件并转换为Document对象
        
        Args:
            summaries_dir: 摘要文件目录
            
        Returns:
            Document对象列表
        """
        summaries_dir = Path(summaries_dir)
        if not summaries_dir.exists():
            raise ValueError(f"摘要目录不存在: {summaries_dir}")
        
        documents = []
        summary_files = list(summaries_dir.rglob("*.summary.json"))
        
        print(f"找到 {len(summary_files)} 个摘要文件")
        
        for summary_file in tqdm(summary_files, desc="加载摘要"):
            try:
                with open(summary_file, 'r', encoding='utf-8') as f:
                    summary_data = json.load(f)
                
                # 将摘要转换为Document对象
                docs = self._summary_to_documents(summary_data, summary_file)
                documents.extend(docs)
                
            except Exception as e:
                print(f"⚠ 加载摘要文件失败 {summary_file}: {e}")
        
        print(f"✓ 共加载 {len(documents)} 个文档")
        return documents
    
    def _summary_to_documents(self, summary_data: Dict[str, Any], file_path: Path) -> List[Document]:
        """
        将单个摘要文件转换为Document对象列表
        
        每个函数/类生成一个Document，包含：
        - page_content: 摘要文本
        - metadata: 文件路径、函数名、类名、行号等
        
        Args:
            summary_data: 摘要JSON数据
            file_path: 摘要文件路径
            
        Returns:
            Document对象列表
        """
        documents = []
        file_path_str = summary_data.get('file_path', str(file_path))
        file_name = summary_data.get('file_name', file_path.name)
        
        # 1. 文件级摘要
        file_summary = summary_data.get('file_summary', '')
        if file_summary:
            doc = Document(
                page_content=f"文件: {file_name}\n摘要: {file_summary}",
                metadata={
                    'type': 'file',
                    'file_path': file_path_str,
                    'file_name': file_name,
                    'item_name': file_name,
                    'item_type': 'file'
                }
            )
            documents.append(doc)
        
        # 2. Main代码摘要
        main_code_summary = summary_data.get('main_code_summary')
        if main_code_summary:
            doc = Document(
                page_content=f"文件: {file_name}\nMain代码摘要: {main_code_summary}",
                metadata={
                    'type': 'main_code',
                    'file_path': file_path_str,
                    'file_name': file_name,
                    'item_name': '__MAIN__',
                    'item_type': 'main_code'
                }
            )
            documents.append(doc)
        
        # 3. 遍历所有类和函数
        items = summary_data.get('items', [])
        for item in items:
            if item.get('item_type') == 'class' and item.get('class_summary'):
                class_data = item['class_summary']
                class_name = class_data.get('name', '')
                class_summary = class_data.get('summary', '')
                attributes = ', '.join(class_data.get('attributes', []))
                
                # 类摘要
                content = f"类: {class_name}\n"
                if attributes:
                    content += f"属性: {attributes}\n"
                content += f"摘要: {class_summary}"
                
                doc = Document(
                    page_content=content,
                    metadata={
                        'type': 'class',
                        'file_path': file_path_str,
                        'file_name': file_name,
                        'item_name': class_name,
                        'item_type': 'class',
                        'attributes': attributes,
                        'line_start': class_data.get('line_start'),
                        'line_end': class_data.get('line_end')
                    }
                )
                documents.append(doc)
                
                # 类的嵌套方法
                nested_items = class_data.get('nested_items', [])
                for nested in nested_items:
                    if nested.get('item_type') == 'function' and nested.get('function_summary'):
                        func_data = nested['function_summary']
                        func_name = func_data.get('name', '')
                        func_summary = func_data.get('summary', '')
                        func_signature = func_data.get('signature', '')
                        
                        content = f"类: {class_name}\n方法: {func_name}{func_signature}\n摘要: {func_summary}"
                        
                        doc = Document(
                            page_content=content,
                            metadata={
                                'type': 'method',
                                'file_path': file_path_str,
                                'file_name': file_name,
                                'item_name': func_name,
                                'item_type': 'method',
                                'class_name': class_name,
                                'signature': func_signature,
                                'line_start': func_data.get('line_start'),
                                'line_end': func_data.get('line_end')
                            }
                        )
                        documents.append(doc)
            
            elif item.get('item_type') == 'function' and item.get('function_summary'):
                func_data = item['function_summary']
                func_name = func_data.get('name', '')
                func_summary = func_data.get('summary', '')
                func_signature = func_data.get('signature', '')
                
                content = f"函数: {func_name}{func_signature}\n摘要: {func_summary}"
                
                doc = Document(
                    page_content=content,
                    metadata={
                        'type': 'function',
                        'file_path': file_path_str,
                        'file_name': file_name,
                        'item_name': func_name,
                        'item_type': 'function',
                        'signature': func_signature,
                        'line_start': func_data.get('line_start'),
                        'line_end': func_data.get('line_end')
                    }
                )
                documents.append(doc)
        
        return documents
    
    def build_vector_store(self, summaries_dir: str, clear_existing: bool = False):
        """
        构建向量库
        
        Args:
            summaries_dir: 摘要文件目录
            clear_existing: 是否清除现有向量库
        """
        # 加载摘要文档
        documents = self.load_summaries_from_dir(summaries_dir)
        
        if not documents:
            print("⚠ 没有找到摘要文档")
            return
        
        # 清除现有向量库（如果存在）
        if clear_existing and self.vector_store_path.exists():
            import shutil
            shutil.rmtree(self.vector_store_path)
            print(f"✓ 已清除现有向量库: {self.vector_store_path}")
        
        # 创建向量库
        print(f"\n正在构建向量库...")
        print(f"  文档数量: {len(documents)}")
        print(f"  存储路径: {self.vector_store_path}")
        
        self.vectorstore = Chroma.from_documents(
            documents=documents,
            embedding=self.embeddings,
            persist_directory=str(self.vector_store_path)
        )
        
        print(f"✓ 向量库构建完成！")
        print(f"  存储位置: {self.vector_store_path}")
    
    def load_vector_store(self):
        """加载已存在的向量库"""
        if not self.vector_store_path.exists():
            raise ValueError(f"向量库不存在: {self.vector_store_path}")
        
        self.vectorstore = Chroma(
            persist_directory=str(self.vector_store_path),
            embedding_function=self.embeddings
        )
        print(f"✓ 向量库加载成功: {self.vector_store_path}")
    
    def search(
        self,
        query: str,
        k: int = 5,
        filter_dict: Optional[Dict[str, Any]] = None
    ) -> List[Document]:
        """
        搜索向量库
        
        Args:
            query: 查询文本
            k: 返回结果数量
            filter_dict: 元数据过滤条件
            
        Returns:
            相关文档列表
        """
        if self.vectorstore is None:
            self.load_vector_store()
        
        search_kwargs = {"k": k}
        if filter_dict:
            search_kwargs["filter"] = filter_dict
        
        retriever = self.vectorstore.as_retriever(search_kwargs=search_kwargs)
        results = retriever.get_relevant_documents(query)
        
        return results
    
    def search_by_function_name(self, function_names: List[str], k: int = 10) -> List[Document]:
        """
        根据函数名搜索
        
        Args:
            function_names: 函数名列表
            k: 返回结果数量
            
        Returns:
            相关文档列表
        """
        if self.vectorstore is None:
            self.load_vector_store()
        
        # 使用元数据过滤
        retriever = self.vectorstore.as_retriever(
            search_kwargs={
                "filter": {"item_name": {"$in": function_names}},
                "k": k
            }
        )
        
        # 也可以使用文本搜索
        query = " ".join(function_names)
        results = retriever.get_relevant_documents(query)
        
        return results

