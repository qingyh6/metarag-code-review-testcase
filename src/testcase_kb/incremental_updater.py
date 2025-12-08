"""
增量更新模块：基于AST指纹的增量更新（步骤5）

核心功能：
1. 检测代码变更（通过Git diff或文件变更）
2. 匹配变更的AST指纹
3. 仅更新受影响的节点，无需全量重建
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .ast_analyzer import ASTAnalyzer, CodeBlockInfo, CodeNode
from .models import (
    TestCaseEntry,
    TestCaseKnowledgeBase,
)

logger = logging.getLogger(__name__)


class IncrementalUpdater:
    """增量更新器：基于AST指纹的增量更新"""

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self.ast_analyzer = ASTAnalyzer(repo_root=repo_root)

    def update_knowledge_base(
        self,
        kb: TestCaseKnowledgeBase,
        changed_files: List[Path],
    ) -> TestCaseKnowledgeBase:
        """
        增量更新知识库
        
        Args:
            kb: 现有的知识库
            changed_files: 变更的文件列表
        
        Returns:
            更新后的知识库
        """
        logger.info("开始增量更新，变更文件数: %d", len(changed_files))

        # 1. 分析变更文件，提取新的AST节点和代码块
        new_nodes_map: Dict[str, CodeNode] = {}
        new_blocks_map: Dict[str, List[CodeBlockInfo]] = {}
        
        for changed_file in changed_files:
            if not changed_file.exists():
                # 文件被删除，需要移除相关节点
                self._remove_file_nodes(kb, changed_file)
                continue
            
            nodes, blocks = self.ast_analyzer.analyze_file(changed_file)
            for node in nodes:
                key = f"{node.file_path}:{node.name}"
                new_nodes_map[key] = node
            new_blocks_map[str(changed_file)] = blocks

        # 2. 匹配变更的AST指纹
        affected_entry_ids: Set[str] = set()
        affected_block_ids: Set[str] = set()
        
        for entry in kb.entries:
            # 检查Entry是否在变更文件中
            entry_key = f"{entry.file_path}:{entry.component_name}"
            new_node = new_nodes_map.get(entry_key)
            
            if new_node:
                # 节点存在，标记为需要更新（新模型不再使用AST指纹，基于文件路径判断）
                affected_entry_ids.add(entry.entry_id)
                logger.info("检测到Entry变更: %s", entry.entry_id)
                # 可以在这里更新 testing_intent, related_apis, logic_labels 等字段
                # 基于新的AST节点信息重新生成这些字段

        # 3. 更新受影响的Entry和代码块
        for entry_id in affected_entry_ids:
            entry = next((e for e in kb.entries if e.entry_id == entry_id), None)
            if entry:
                self._update_entry(entry, new_nodes_map, new_blocks_map.get(entry.file_path, []))

        # 4. 更新全局索引
        self._update_global_indexes(kb)

        # 5. 更新元信息
        kb.updated_at = datetime.now(timezone.utc)
        kb.version = self._increment_version(kb.version)

        logger.info("增量更新完成，受影响Entry数: %d，受影响代码块数: %d", 
                   len(affected_entry_ids), len(affected_block_ids))
        
        return kb

    def _remove_file_nodes(self, kb: TestCaseKnowledgeBase, deleted_file: Path) -> None:
        """移除被删除文件相关的节点"""
        relative_path = str(deleted_file.relative_to(self.repo_root)) if deleted_file.is_relative_to(self.repo_root) else str(deleted_file)
        
        # 移除相关Entry（AtomicCase 已删除，直接基于 Entry 维护原子层）
        kb.entries = [e for e in kb.entries if e.file_path != relative_path]
        
        logger.info("已移除文件 %s 相关的 %d 个Entry", relative_path, 
                   sum(1 for e in kb.entries if e.file_path == relative_path))

    def _detect_block_changes(
        self, entry: TestCaseEntry, new_blocks: List[CodeBlockInfo]
    ) -> List[str]:
        """检测代码块变更（新模型不再使用代码块，返回空列表）"""
        return []

    def _update_entry(
        self,
        entry: TestCaseEntry,
        new_nodes_map: Dict[str, CodeNode],
        new_blocks: List[CodeBlockInfo],
    ) -> None:
        """更新Entry的信息"""
        entry_key = f"{entry.file_path}:{entry.component_name}"
        new_node = new_nodes_map.get(entry_key)
        
        if new_node:
            # 更新签名（如果变更）
            if hasattr(new_node, 'signature') and new_node.signature and new_node.signature != entry.signature:
                entry.signature = new_node.signature
            
            # 可以在这里基于新的AST节点信息重新生成 testing_intent, related_apis, logic_labels
            # 由于新模型不再使用代码块，这里不再更新代码块

    # 注意：_update_code_blocks 方法已移除，因为新模型不再使用代码块

    def _update_global_indexes(self, kb: TestCaseKnowledgeBase) -> None:
        """更新全局索引（新模型不再需要这些索引）"""
        # 新模型不再使用全局索引，这里可以更新 vector_db_meta 的 last_indexed_at
        if hasattr(kb, 'vector_db_meta'):
            kb.vector_db_meta["last_indexed_at"] = datetime.now(timezone.utc).isoformat()

    def _increment_version(self, current_version: str) -> str:
        """递增版本号"""
        try:
            parts = current_version.split(".")
            if len(parts) >= 3:
                # 递增补丁版本号
                patch = int(parts[2]) + 1
                return f"{parts[0]}.{parts[1]}.{patch}"
        except (ValueError, IndexError):
            pass
        return "1.0.1"

    def detect_changed_files(
        self,
        base_commit: Optional[str] = None,
        head_commit: Optional[str] = None,
    ) -> List[Path]:
        """
        检测变更的文件（通过Git）
        
        Args:
            base_commit: 基准commit（可选）
            head_commit: 目标commit（可选，默认HEAD）
        
        Returns:
            变更的文件路径列表
        """
        try:
            import subprocess
            
            if base_commit:
                cmd = ["git", "diff", "--name-only", base_commit, head_commit or "HEAD"]
            else:
                cmd = ["git", "diff", "--name-only", "HEAD"]
            
            result = subprocess.run(
                cmd,
                cwd=self.repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
            
            if result.returncode == 0:
                changed_files = [
                    self.repo_root / f.strip()
                    for f in result.stdout.split("\n")
                    if f.strip() and f.endswith(".py")
                ]
                logger.info("检测到 %d 个变更的Python文件", len(changed_files))
                return changed_files
        except Exception as exc:  # noqa: BLE001
            logger.warning("Git检测变更文件失败: %s", exc)
        
        return []


def update_knowledge_base_incremental(
    kb_path: Path,
    repo_root: Path,
    changed_files: Optional[List[Path]] = None,
    base_commit: Optional[str] = None,
    head_commit: Optional[str] = None,
) -> Path:
    """
    便捷函数：增量更新知识库
    
    Args:
        kb_path: 知识库JSON文件路径
        repo_root: 代码库根路径
        changed_files: 变更的文件列表（可选，如果不提供则通过Git检测）
        base_commit: 基准commit（可选）
        head_commit: 目标commit（可选）
    
    Returns:
        更新后的知识库文件路径
    """
    # 加载现有知识库
    with open(kb_path, "r", encoding="utf-8") as fp:
        kb_data = json.load(fp)
    kb = TestCaseKnowledgeBase(**kb_data)
    
    # 创建增量更新器
    updater = IncrementalUpdater(repo_root=repo_root)
    
    # 检测变更文件
    if changed_files is None:
        changed_files = updater.detect_changed_files(base_commit, head_commit)
    
    if not changed_files:
        logger.info("未检测到变更文件，知识库无需更新")
        return kb_path
    
    # 执行增量更新
    updated_kb = updater.update_knowledge_base(kb, changed_files)
    
    # 保存更新后的知识库
    output_path = kb_path.parent / f"{kb_path.stem}_updated_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_path, "w", encoding="utf-8") as fp:
        json.dump(updated_kb.model_dump(), fp, ensure_ascii=False, indent=2, default=str)
    
    logger.info("增量更新完成，输出文件: %s", output_path)
    return output_path

