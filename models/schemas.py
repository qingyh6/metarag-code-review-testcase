"""
数据模型定义 - 用于代码摘要的结构化数据
"""

from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field


class FunctionSummary(BaseModel):
    """函数摘要"""
    name: str = Field(description="函数名")
    signature: str = Field(description="函数签名（参数列表）")
    summary: str = Field(description="函数功能摘要")
    line_start: int = Field(description="起始行号")
    line_end: int = Field(description="结束行号")
    nested_items: List['CodeItemSummary'] = Field(
        default_factory=list,
        description="嵌套的内部函数或类"
    )


class ClassSummary(BaseModel):
    """类摘要"""
    name: str = Field(description="类名")
    attributes: List[str] = Field(
        default_factory=list,
        description="类属性列表"
    )
    summary: str = Field(description="类功能摘要")
    line_start: int = Field(description="起始行号")
    line_end: int = Field(description="结束行号")
    nested_items: List['CodeItemSummary'] = Field(
        default_factory=list,
        description="嵌套的内部类或方法"
    )


class CodeItemSummary(BaseModel):
    """代码项摘要（类或函数）"""
    item_type: str = Field(description="类型: 'class' 或 'function'")
    class_summary: Optional[ClassSummary] = Field(default=None, description="类摘要（如果是类）")
    function_summary: Optional[FunctionSummary] = Field(default=None, description="函数摘要（如果是函数）")


class FileSummary(BaseModel):
    """文件摘要"""
    file_path: str = Field(description="文件路径")
    file_name: str = Field(description="文件名")
    file_summary: str = Field(description="文件整体功能摘要")
    main_code_summary: Optional[str] = Field(
        default=None,
        description="非类/函数的代码摘要（__MAIN__）"
    )
    items: List[CodeItemSummary] = Field(
        default_factory=list,
        description="文件中的类和函数（按出现顺序）"
    )


# 更新前向引用
FunctionSummary.model_rebuild()
ClassSummary.model_rebuild()


