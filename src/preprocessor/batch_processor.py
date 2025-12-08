"""
批量处理器 - 遍历代码库，为每个文件生成摘要并保存
"""

import os
import json
import sys
import logging
from pathlib import Path
from typing import List, Optional
from tqdm import tqdm

logger = logging.getLogger(__name__)

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from .ast_extractor import ASTExtractor
from .summarizer import CodeSummarizer
from models.schemas import FileSummary


class BatchProcessor:
    """批量代码摘要处理器"""
    
    def __init__(
        self,
        output_dir: str = "./summaries",
        model_name: str = "doubao-seed-1-6-lite-251015",
        supported_extensions: Optional[List[str]] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None
    ):
        """
        初始化批量处理器
        
        Args:
            output_dir: 摘要文件输出目录
            model_name: LLM模型名称
            supported_extensions: 支持的文件扩展名列表
        """
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        self.ast_extractor = ASTExtractor()
        self.summarizer = CodeSummarizer(
            model_name=model_name,
            base_url=base_url,
            api_key=api_key
        )
        
        if supported_extensions:
            self.supported_extensions = set(supported_extensions)
        else:
            self.supported_extensions = {'.py'}  # 默认只处理Python
    
    def process_repository(
        self,
        repo_path: str,
        exclude_dirs: Optional[List[str]] = None,
        exclude_files: Optional[List[str]] = None
    ) -> List[str]:
        """
        处理整个代码库
        
        Args:
            repo_path: 代码库根路径
            exclude_dirs: 要排除的目录列表（如 ['node_modules', '.git']）
            exclude_files: 要排除的文件列表
            
        Returns:
            处理失败的文件列表
        """
        repo_path = Path(repo_path)
        if not repo_path.exists():
            raise ValueError(f"代码库路径不存在: {repo_path}")
        
        if exclude_dirs is None:
            exclude_dirs = ['.git', '__pycache__', 'node_modules', '.venv', 'venv', '.pytest_cache']
        
        if exclude_files is None:
            exclude_files = []
        
        # 收集所有需要处理的文件
        code_files = self._collect_code_files(repo_path, exclude_dirs, exclude_files)
        
        print(f"找到 {len(code_files)} 个代码文件需要处理")
        
        failed_files = []
        successful_files = []
        
        # 批量处理文件
        for file_path in tqdm(code_files, desc="生成摘要"):
            try:
                summary = self.process_file(str(file_path))
                if summary:
                    saved_path = self.save_summary(summary, file_path, repo_path)
                    successful_files.append(str(file_path))
                    logger.debug(f"摘要已保存: {saved_path}")
                else:
                    failed_files.append(str(file_path))
            except Exception as e:
                print(f"\n处理文件失败 {file_path}: {e}")
                failed_files.append(str(file_path))
        
        print(f"\n处理完成:")
        print(f"  成功: {len(successful_files)} 个文件")
        print(f"  失败: {len(failed_files)} 个文件")
        print(f"  摘要保存目录: {self.output_dir}")
        
        # 验证保存的文件
        saved_summaries = list(self.output_dir.rglob("*.summary.json"))
        if saved_summaries:
            print(f"  已保存的摘要文件数: {len(saved_summaries)}")
            print(f"  示例文件: {saved_summaries[0]}")
        
        if failed_files:
            print(f"\n失败的文件列表:")
            for f in failed_files:
                print(f"  - {f}")
        
        return failed_files
    
    def process_file(self, file_path: str) -> Optional[FileSummary]:
        """
        处理单个文件
        
        Args:
            file_path: 文件路径
            
        Returns:
            FileSummary对象，如果处理失败返回None
        """
        try:
            # 读取文件内容
            with open(file_path, 'r', encoding='utf-8') as f:
                code = f.read()
            
            # 提取AST结构
            file_structure = self.ast_extractor.extract_file_structure(file_path, code)
            
            # 生成摘要
            summary = self.summarizer.summarize_file(file_structure)
            
            return summary
            
        except Exception as e:
            print(f"处理文件 {file_path} 时出错: {e}")
            return None
    
    def save_summary(self, summary: FileSummary, file_path: Path, repo_root: Path) -> Path:
        """
        保存摘要到文件
        
        Args:
            summary: FileSummary对象
            file_path: 原始文件路径
            repo_root: 代码库根路径
        
        Returns:
            保存的摘要文件路径
        """
        # 计算相对路径
        try:
            relative_path = file_path.relative_to(repo_root)
        except ValueError:
            # 如果文件不在repo_root下，使用绝对路径
            relative_path = Path(file_path)
        
        # 创建对应的摘要文件路径
        # 例如: src/main.py -> summaries/src/main.py.summary.json
        summary_file = self.output_dir / relative_path.with_suffix('.summary.json')
        
        # 创建目录
        summary_file.parent.mkdir(parents=True, exist_ok=True)
        
        # 保存为JSON
        with open(summary_file, 'w', encoding='utf-8') as f:
            json.dump(summary.model_dump(), f, ensure_ascii=False, indent=2)
        
        return summary_file
    
    def _collect_code_files(
        self,
        repo_path: Path,
        exclude_dirs: List[str],
        exclude_files: List[str]
    ) -> List[Path]:
        """收集所有需要处理的代码文件"""
        code_files = []
        
        for root, dirs, files in os.walk(repo_path):
            # 排除指定目录
            dirs[:] = [d for d in dirs if d not in exclude_dirs]
            
            for file in files:
                file_path = Path(root) / file
                
                # 检查文件扩展名
                if file_path.suffix not in self.supported_extensions:
                    continue
                
                # 检查是否在排除列表中
                if file in exclude_files:
                    continue
                
                code_files.append(file_path)
        
        return sorted(code_files)
    
    def load_summary(self, summary_file_path: str) -> FileSummary:
        """加载摘要文件"""
        with open(summary_file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return FileSummary(**data)
    
    def get_summary_for_file(self, file_path: str, repo_root: str) -> Optional[FileSummary]:
        """
        获取指定文件的摘要
        
        Args:
            file_path: 文件路径（绝对或相对）
            repo_root: 代码库根路径
            
        Returns:
            FileSummary对象，如果不存在返回None
        """
        repo_root = Path(repo_root)
        file_path = Path(file_path)
        
        # 计算相对路径
        try:
            relative_path = file_path.relative_to(repo_root)
        except ValueError:
            relative_path = file_path
        
        # 查找摘要文件
        summary_file = self.output_dir / relative_path.with_suffix('.summary.json')
        
        if summary_file.exists():
            return self.load_summary(str(summary_file))
        return None

