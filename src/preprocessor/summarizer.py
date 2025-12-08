"""
摘要生成器 - 使用LangChain和LLM生成代码摘要
"""

from typing import Dict, Any, List, Optional
import os
import sys
from pathlib import Path

# 尝试导入LangChain组件（兼容不同版本）
try:
    from langchain_core.prompts import PromptTemplate
except ImportError:
    try:
        from langchain.prompts import PromptTemplate
    except ImportError:
        raise ImportError("无法导入PromptTemplate，请确保已安装langchain-core或langchain")

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from models.schemas import FileSummary, CodeItemSummary, ClassSummary, FunctionSummary
from src.llm.doubao_llm import DoubaoChatLLM


class CodeSummarizer:
    """代码摘要生成器"""
    
    def __init__(
        self, 
        model_name: str = "gpt-4.1-nano-2025-04-14", 
        temperature: float = 0.0,
        base_url: str = "https://api.openai-proxy.org/v1",
        api_key: Optional[str] = None
    ):
        """
        初始化摘要生成器
        
        Args:
            model_name: 模型名称
            temperature: 温度参数
            base_url: API基础URL
            api_key: API密钥（如果不提供，从环境变量OPENAI_API_KEY读取）
        """
        self.llm = DoubaoChatLLM(
            model_name=model_name,
            temperature=temperature,
            base_url=base_url,
            api_key=api_key or os.getenv("OPENAI_API_KEY", "")
        )
        
        # 初始化提示词模板
        self._init_prompts()
    
    def _init_prompts(self):
        """初始化提示词模板"""
        # 文件摘要提示词
        self.file_prompt = PromptTemplate(
            input_variables=["file_name", "file_path", "code"],
            template="""请为以下代码文件生成一个简短的功能摘要（2-3句话）。

文件路径: {file_path}
文件名: {file_name}

代码内容:
{code}

请用中文简洁地描述这个文件的主要功能和支持的特性。摘要："""
        )
        
        # 类摘要提示词
        self.class_prompt = PromptTemplate(
            input_variables=["class_name", "attributes", "bases", "code"],
            template="""请为以下类生成一个简短的功能摘要（1-2句话）。

类名: {class_name}
基类: {bases}
属性: {attributes}

类代码:
{code}

请用中文简洁地描述这个类的功能和用途。摘要："""
        )
        
        # 函数摘要提示词
        self.function_prompt = PromptTemplate(
            input_variables=["function_name", "signature", "code"],
            template="""请为以下函数生成一个简短的功能摘要（1-2句话）。

函数名: {function_name}
函数签名: {signature}

函数代码:
{code}

请用中文简洁地描述这个函数的功能、参数和返回值。摘要："""
        )
        
        # Main代码摘要提示词
        self.main_prompt = PromptTemplate(
            input_variables=["code"],
            template="""以下代码不是类或函数定义，而是文件级别的执行代码。请生成一个简短的功能摘要（1-2句话）。

代码:
{code}

请用中文简洁地描述这段代码的功能。摘要："""
        )
    
    def summarize_file(self, file_structure: Dict[str, Any]) -> FileSummary:
        """
        生成文件摘要
        
        Args:
            file_structure: AST提取器返回的文件结构
            
        Returns:
            FileSummary对象
        """
        file_path = file_structure['file_path']
        file_name = file_structure['file_name']
        
        # 生成文件整体摘要
        # 使用文件的主要类和函数来生成摘要
        main_code = file_structure.get('main_code', '')
        items = file_structure.get('items', [])
        
        # 构建文件代码预览（用于生成摘要）
        code_preview = self._build_code_preview(file_structure)
        
        # 使用LLM直接调用（兼容LangChain 1.x）
        file_summary_text = self.llm.invoke(
            self.file_prompt.format(
                file_name=file_name,
                file_path=file_path,
                code=code_preview[:2000]  # 限制长度
            )
        )
        # 如果返回的是对象，提取content
        if hasattr(file_summary_text, 'content'):
            file_summary_text = file_summary_text.content
        elif isinstance(file_summary_text, dict) and 'content' in file_summary_text:
            file_summary_text = file_summary_text['content']
        
        # 生成Main代码摘要（如果有）
        main_code_summary = None
        if main_code and main_code.strip():
            main_result = self.llm.invoke(
                self.main_prompt.format(code=main_code[:1000])
            )
            # 如果返回的是对象，提取content
            if hasattr(main_result, 'content'):
                main_code_summary = main_result.content
            elif isinstance(main_result, dict) and 'content' in main_result:
                main_code_summary = main_result['content']
            else:
                main_code_summary = str(main_result)
        
        # 生成类和函数的摘要
        code_items = []
        for item_type, item_data in file_structure.get('items', []):
            if item_type == 'class':
                class_summary = self._summarize_class(item_data)
                code_items.append(CodeItemSummary(
                    item_type='class',
                    class_summary=class_summary
                ))
            elif item_type == 'function':
                function_summary = self._summarize_function(item_data)
                code_items.append(CodeItemSummary(
                    item_type='function',
                    function_summary=function_summary
                ))
        
        return FileSummary(
            file_path=file_path,
            file_name=file_name,
            file_summary=file_summary_text.strip(),
            main_code_summary=main_code_summary.strip() if main_code_summary else None,
            items=code_items
        )
    
    def _summarize_class(self, class_data: Dict[str, Any]) -> ClassSummary:
        """生成类摘要（递归处理嵌套类和方法）"""
        attributes_str = ', '.join(class_data.get('attributes', []))
        bases_str = ', '.join(class_data.get('bases', [])) or '无'
        
        class_result = self.llm.invoke(
            self.class_prompt.format(
                class_name=class_data['name'],
                attributes=attributes_str or '无',
                bases=bases_str,
                code=class_data['code'][:1500]  # 限制长度
            )
        )
        # 如果返回的是对象，提取content
        if hasattr(class_result, 'content'):
            class_summary_text = class_result.content
        elif isinstance(class_result, dict) and 'content' in class_result:
            class_summary_text = class_result['content']
        else:
            class_summary_text = str(class_result)
        
        # 递归处理嵌套项
        nested_items = []
        
        # 处理嵌套类
        for nested_class in class_data.get('nested_classes', []):
            nested_class_summary = self._summarize_class(nested_class)
            nested_items.append(CodeItemSummary(
                item_type='class',
                class_summary=nested_class_summary
            ))
        
        # 处理方法
        for method in class_data.get('methods', []):
            nested_func_summary = self._summarize_function(method)
            nested_items.append(CodeItemSummary(
                item_type='function',
                function_summary=nested_func_summary
            ))
        
        return ClassSummary(
            name=class_data['name'],
            attributes=class_data.get('attributes', []),
            summary=class_summary_text.strip(),
            line_start=class_data['line_start'],
            line_end=class_data['line_end'],
            nested_items=nested_items
        )
    
    def _summarize_function(self, function_data: Dict[str, Any]) -> FunctionSummary:
        """生成函数摘要（递归处理嵌套函数）"""
        function_result = self.llm.invoke(
            self.function_prompt.format(
                function_name=function_data['name'],
                signature=function_data['signature'],
                code=function_data['code'][:1500]  # 限制长度
            )
        )
        # 如果返回的是对象，提取content
        if hasattr(function_result, 'content'):
            function_summary_text = function_result.content
        elif isinstance(function_result, dict) and 'content' in function_result:
            function_summary_text = function_result['content']
        else:
            function_summary_text = str(function_result)
        
        # 递归处理嵌套项
        nested_items = []
        
        # 处理嵌套函数
        for nested_func in function_data.get('nested_functions', []):
            nested_func_summary = self._summarize_function(nested_func)
            nested_items.append(CodeItemSummary(
                item_type='function',
                function_summary=nested_func_summary
            ))
        
        # 处理嵌套类
        for nested_class in function_data.get('nested_classes', []):
            nested_class_summary = self._summarize_class(nested_class)
            nested_items.append(CodeItemSummary(
                item_type='class',
                class_summary=nested_class_summary
            ))
        
        return FunctionSummary(
            name=function_data['name'],
            signature=function_data['signature'],
            summary=function_summary_text.strip(),
            line_start=function_data['line_start'],
            line_end=function_data['line_end'],
            nested_items=nested_items
        )
    
    def _build_code_preview(self, file_structure: Dict[str, Any]) -> str:
        """构建代码预览（用于生成文件摘要）"""
        preview_parts = []
        
        # 添加主要类和函数的签名
        for item_type, item_data in file_structure.get('items', []):
            if item_type == 'class':
                preview_parts.append(f"class {item_data['name']}({', '.join(item_data.get('bases', []))})")
            elif item_type == 'function':
                preview_parts.append(f"def {item_data['name']}{item_data['signature']}")
        
        return '\n'.join(preview_parts)

