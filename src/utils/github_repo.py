"""
GitHub仓库处理工具 - 支持从GitHub URL克隆仓库
"""

import os
import re
import tempfile
import shutil
import time
from pathlib import Path
from typing import Optional, Tuple
from git import Repo
from git.exc import GitCommandError


class GitHubRepoHandler:
    """GitHub仓库处理器"""
    
    GITHUB_URL_PATTERNS = [
        r'^https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$',
        r'^git@github\.com:([^/]+)/([^/]+?)(?:\.git)?/?$',
        r'^github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$',
    ]
    
    def __init__(self, temp_dir: Optional[str] = None, cleanup: bool = True):
        """
        初始化GitHub仓库处理器
        
        Args:
            temp_dir: 临时目录路径（如果不提供，使用系统临时目录）
            cleanup: 处理完成后是否清理临时目录
        """
        self.temp_dir = temp_dir
        self.cleanup = cleanup
        self.cloned_path: Optional[Path] = None
    
    @classmethod
    def is_github_url(cls, url: str) -> bool:
        """
        判断是否为GitHub URL
        
        Args:
            url: 待检查的URL或路径
            
        Returns:
            是否为GitHub URL
        """
        for pattern in cls.GITHUB_URL_PATTERNS:
            if re.match(pattern, url.strip()):
                return True
        return False
    
    @classmethod
    def parse_github_url(cls, url: str) -> Optional[Tuple[str, str]]:
        """
        解析GitHub URL，提取owner和repo
        
        Args:
            url: GitHub URL
            
        Returns:
            (owner, repo) 元组，如果解析失败返回None
        """
        url = url.strip()
        for pattern in cls.GITHUB_URL_PATTERNS:
            match = re.match(pattern, url)
            if match:
                owner, repo = match.groups()
                # 移除可能的.git后缀（使用removesuffix而不是rstrip）
                # rstrip('.git')会错误地删除所有在'.git'中的字符
                if repo.endswith('.git'):
                    repo = repo[:-4]  # 移除'.git'
                return (owner, repo)
        return None
    
    def clone_repository(
        self, 
        github_url: str, 
        branch: Optional[str] = None,
        depth: Optional[int] = 1,
        max_retries: int = 3,
        retry_delay: int = 5
    ) -> Path:
        """
        克隆GitHub仓库到临时目录
        
        Args:
            github_url: GitHub仓库URL
            branch: 分支名称（默认使用默认分支）
            depth: 克隆深度（1表示只克隆最新提交，用于节省空间）
            max_retries: 最大重试次数
            retry_delay: 重试延迟（秒）
            
        Returns:
            克隆后的本地路径
        """
        if not self.is_github_url(github_url):
            raise ValueError(f"不是有效的GitHub URL: {github_url}")
        
        # 解析URL
        parsed = self.parse_github_url(github_url)
        if not parsed:
            raise ValueError(f"无法解析GitHub URL: {github_url}")
        
        owner, repo = parsed
        
        # 创建临时目录
        if self.temp_dir:
            temp_base = Path(self.temp_dir)
            temp_base.mkdir(parents=True, exist_ok=True)
        else:
            temp_base = Path(tempfile.gettempdir())
        
        clone_dir = temp_base / f"metarag_repo_{owner}_{repo}"
        
        # 如果目录已存在，先删除
        if clone_dir.exists():
            shutil.rmtree(clone_dir)
        
        # 构建克隆URL
        clone_url = f"https://github.com/{owner}/{repo}.git"
        
        # 配置Git代理（如果环境变量中有设置）
        git_env = os.environ.copy()
        http_proxy = os.environ.get('HTTP_PROXY') or os.environ.get('http_proxy')
        https_proxy = os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy')
        
        if http_proxy:
            git_env['GIT_HTTP_PROXY'] = http_proxy
        if https_proxy:
            git_env['GIT_HTTPS_PROXY'] = https_proxy
        
        # 克隆选项
        clone_kwargs = {'env': git_env}
        if depth:
            clone_kwargs['depth'] = depth
        
        print(f"正在克隆仓库: {clone_url}")
        if branch:
            print(f"分支: {branch}")
            clone_kwargs['branch'] = branch
        
        # 检查代理配置
        if http_proxy or https_proxy:
            print(f"使用代理: HTTP={http_proxy or '未设置'}, HTTPS={https_proxy or '未设置'}")
        else:
            print("提示: 如果网络连接失败，可设置 HTTP_PROXY/HTTPS_PROXY 环境变量")
        
        # 重试机制
        last_error = None
        for attempt in range(1, max_retries + 1):
            try:
                if attempt > 1:
                    print(f"重试克隆 (第 {attempt}/{max_retries} 次)...")
                    time.sleep(retry_delay)
                
                # 克隆仓库
                repo_obj = Repo.clone_from(clone_url, str(clone_dir), **clone_kwargs)
                
                self.cloned_path = clone_dir
                print(f"✓ 仓库已克隆到: {clone_dir}")
                
                return clone_dir
                
            except GitCommandError as e:
                last_error = e
                error_msg = str(e)
                
                # 检查是否是网络连接错误
                if "Connection timed out" in error_msg or "Failed to connect" in error_msg:
                    if attempt < max_retries:
                        print(f"⚠ 网络连接超时，将在 {retry_delay} 秒后重试...")
                        continue
                    else:
                        # 提供详细的错误提示和建议
                        suggestions = [
                            "1. 检查网络连接是否正常",
                            "2. 配置代理: export HTTP_PROXY=http://proxy:port 或 export HTTPS_PROXY=https://proxy:port",
                            "3. 使用本地路径: 先手动克隆仓库，然后使用本地路径作为参数",
                            "4. 使用镜像源: 将 GitHub URL 替换为镜像地址（如 gitee 镜像）"
                        ]
                        raise RuntimeError(
                            f"克隆仓库失败（已重试 {max_retries} 次）: {error_msg}\n\n"
                            f"建议:\n" + "\n".join(suggestions)
                        )
                else:
                    # 其他Git错误直接抛出
                    raise RuntimeError(f"克隆仓库失败: {e}")
                    
            except Exception as e:
                last_error = e
                # 清理失败的克隆
                if clone_dir.exists():
                    shutil.rmtree(clone_dir, ignore_errors=True)
                raise RuntimeError(f"克隆仓库时出错: {e}")
        
        # 如果所有重试都失败
        if clone_dir.exists():
            shutil.rmtree(clone_dir, ignore_errors=True)
        raise RuntimeError(f"克隆仓库失败（已重试 {max_retries} 次）: {last_error}")
    
    def cleanup_clone(self):
        """清理克隆的仓库"""
        if self.cloned_path and self.cloned_path.exists():
            try:
                shutil.rmtree(self.cloned_path)
                print(f"✓ 已清理临时仓库: {self.cloned_path}")
            except Exception as e:
                print(f"⚠ 清理临时仓库失败: {e}")
            finally:
                self.cloned_path = None
    
    def __enter__(self):
        """上下文管理器入口"""
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口 - 自动清理"""
        if self.cleanup:
            self.cleanup_clone()


def resolve_repo_path(
    repo_path_or_url: str, 
    cleanup: bool = True,
    branch: Optional[str] = None
) -> Tuple[Path, bool]:
    """
    解析仓库路径或URL，如果是GitHub URL则克隆，否则返回本地路径
    
    Args:
        repo_path_or_url: 本地路径或GitHub URL
        cleanup: 如果是克隆的仓库，处理完成后是否清理
        branch: GitHub仓库分支（仅当使用GitHub URL时有效）
        
    Returns:
        (实际路径, 是否为临时克隆) 元组
    """
    repo_path = Path(repo_path_or_url)
    
    # 如果是本地路径且存在，直接返回
    if repo_path.exists() and repo_path.is_dir():
        return (repo_path, False)
    
    # 检查是否为GitHub URL
    if GitHubRepoHandler.is_github_url(repo_path_or_url):
        handler = GitHubRepoHandler(cleanup=cleanup)
        cloned_path = handler.clone_repository(repo_path_or_url, branch=branch)
        return (cloned_path, True)
    
    # 既不是存在的路径，也不是GitHub URL
    raise ValueError(
        f"路径不存在且不是有效的GitHub URL: {repo_path_or_url}\n"
        f"支持的格式:\n"
        f"  - 本地路径: /path/to/repo\n"
        f"  - GitHub HTTPS: https://github.com/owner/repo\n"
        f"  - GitHub SSH: git@github.com:owner/repo.git"
    )

