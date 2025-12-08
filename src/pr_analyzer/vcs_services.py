import requests
import json
import traceback
import logging
import base64
import re
from config.settings import settings


logger = logging.getLogger(__name__)

DEFAULT_GITHUB_API_URL = "https://api.github.com"


def _get_github_api_url() -> str:
    """统一读取 GitHub API 地址，以 settings 配置为准。"""
    return getattr(settings, "GITHUB_API_URL", DEFAULT_GITHUB_API_URL) or DEFAULT_GITHUB_API_URL

def parse_single_file_diff(diff_text, file_path, old_file_path=None):
    """
    解析单个文件的 unified diff 格式文本，提取变更信息。
    返回包含该文件变更详情和上下文的字典。
    """
    file_changes = {
        "path": file_path,
        "old_path": old_file_path,
        "changes": [],
        "context": {"old": [], "new": []},
        "lines_changed": 0
    }

    old_line_num_start = 0
    new_line_num_start = 0
    old_line_num_current = 0
    new_line_num_current = 0
    hunk_context_lines = []

    lines = diff_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith('--- ') or line.startswith('+++ '):
            i += 1
            continue
        elif line.startswith('@@ '):
            match = re.match(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', line)
            if match:
                old_line_num_start = int(match.group(1))
                new_line_num_start = int(match.group(3))
                old_line_num_current = old_line_num_start
                new_line_num_current = new_line_num_start
                if hunk_context_lines:  # 将上一个 hunk 的上下文添加到 file_changes
                    file_changes["context"]["old"].extend(hunk_context_lines)
                    file_changes["context"]["new"].extend(hunk_context_lines)
                    hunk_context_lines = []  # 为新的 hunk 重置
            else:
                logger.warning(f"警告: 无法解析 {file_path} 中的 hunk 标头: {line}")
                old_line_num_start = 0  # 重置行号计数器
                new_line_num_start = 0
                old_line_num_current = 0
                new_line_num_current = 0
        elif line.startswith('+'):
            file_changes["changes"].append({
                "type": "add",
                "old_line": None,
                "new_line": new_line_num_current,
                "content": line[1:]
            })
            new_line_num_current += 1
        elif line.startswith('-'):
            file_changes["changes"].append({
                "type": "delete",
                "old_line": old_line_num_current,
                "new_line": None,
                "content": line[1:]
            })
            old_line_num_current += 1
        elif line.startswith(' '):  # Context line
            hunk_context_lines.append(f"{old_line_num_current} -> {new_line_num_current}: {line[1:]}")
            old_line_num_current += 1
            new_line_num_current += 1
        i += 1

    if hunk_context_lines:  # 添加最后一个 hunk 的上下文
        file_changes["context"]["old"].extend(hunk_context_lines)
        file_changes["context"]["new"].extend(hunk_context_lines)

    limit = 20  # 限制上下文行数
    file_changes["context"]["old"] = "\n".join(file_changes["context"]["old"][-limit:])
    file_changes["context"]["new"] = "\n".join(file_changes["context"]["new"][-limit:])
    file_changes["lines_changed"] = len([c for c in file_changes["changes"] if c['type'] in ['add', 'delete']])

    return file_changes


def get_github_pr_changes(owner, repo_name, pull_number, access_token):
    """从 GitHub API 获取 Pull Request 的变更，并为每个文件解析成结构化数据"""
    if not access_token:
        logger.error(f"错误: 仓库 {owner}/{repo_name} 未配置访问令牌。")
        return None

    current_github_api_url = _get_github_api_url()
    files_url = f"{current_github_api_url}/repos/{owner}/{repo_name}/pulls/{pull_number}/files"
    headers = {
        "Authorization": f"token {access_token}",
        "Accept": "application/vnd.github.v3+json"
    }

    structured_changes = {}

    try:
        logger.info(f"从以下地址获取 PR 文件: {files_url}")
        response = requests.get(files_url, headers=headers, timeout=60)
        response.raise_for_status()
        files_data = response.json()

        if not files_data:
            logger.info(f"在 {owner}/{repo_name} 的 Pull Request {pull_number} 中未找到文件。")
            return {}

        logger.info(f"从 API 收到 PR {pull_number} 的 {len(files_data)} 个文件条目。")

        for file_item in files_data:
            file_patch_text = file_item.get('patch')
            new_path = file_item.get('filename')
            old_path = file_item.get('previous_filename')
            status = file_item.get('status')

            if not file_patch_text and status != 'removed':
                logger.warning(
                    f"警告: 因非删除文件缺少补丁文本而跳过文件项。文件: {new_path}, 状态: {status}")
                continue

            if status == 'removed':
                if not file_patch_text:  # Usually removed files might not have a patch, or it's empty
                    file_changes_data = {
                        "path": new_path,  # new_path is the path of the removed file
                        "old_path": None,
                        # No old_path if it's just a removal, unless it was renamed then removed (complex case)
                        "changes": [{"type": "delete", "old_line": 0, "new_line": None, "content": "文件已删除"}],
                        "context": {"old": "", "new": ""},  # No context for a fully removed file via this path
                        "lines_changed": 0  # Or count lines if available from another source
                    }
                    structured_changes[new_path] = file_changes_data
                    logger.info(f"为 {new_path} 合成了 'removed' 状态。")
                    continue

            logger.info(f"解析文件 diff: {new_path} (旧路径: {old_path if old_path else 'N/A'}, 状态: {status})")
            try:
                # 使用通用的 parse_single_file_diff
                file_parsed_changes = parse_single_file_diff(file_patch_text, new_path, old_path)
                if file_parsed_changes and file_parsed_changes.get("changes"):
                    structured_changes[new_path] = file_parsed_changes
                    logger.info(f"成功解析 {new_path} 的 {len(file_parsed_changes['changes'])} 处变更。")
                elif status == 'added' and not file_parsed_changes.get("changes"):  # Empty new file
                    logger.info(
                        f"文件 {new_path} 是新文件但无变更内容被解析 (可能为空文件)。")
                elif status == 'removed' and not file_parsed_changes.get(
                        "changes"):  # File removed, patch might be empty
                    logger.info(f"文件 {new_path} 已删除，无具体 diff 行。")
                else:  # Other statuses or unexpected empty changes
                    logger.info(
                        f"未从 {new_path} 的 diff 中解析出变更。状态: {status}")
            except Exception as parse_e:
                logger.exception(f"解析文件 {new_path} 的 diff 时出错:")

        if not structured_changes:
            logger.info(f"在 {owner}/{repo_name} 的 PR {pull_number} 的所有文件中均未找到可解析的变更。")

    except requests.exceptions.RequestException as e:
        logger.error(f"从 GitHub API ({files_url}) 获取数据时出错: {e}")
        if 'response' in locals() and response is not None:
            logger.error(f"响应状态: {response.status_code}, 响应体: {response.text[:500]}...")
    except json.JSONDecodeError as json_e:
        logger.error(f"解码来自 GitHub API ({files_url}) 的 JSON 响应时出错: {json_e}")
        if 'response' in locals() and response is not None:
            logger.error(f"响应文本: {response.text[:500]}...")
    except Exception as e:
        logger.exception(
            f"获取/解析 {owner}/{repo_name} 中 PR {pull_number} 的 diff 时发生意外错误:")

    return structured_changes



def _fetch_file_content_from_url(url: str, headers: dict, is_github: bool = False, max_size_bytes: int = None):
    """
    通用辅助函数，用于从给定 URL 获取文件内容。
    GitHub raw URL 直接返回文本。GitHub Contents API 和 GitLab Files API 返回 JSON，其中内容为 base64 编码。
    增加了 max_size_bytes 参数用于限制通过 API 获取的文件大小。
    """
    try:
        response = requests.get(url, headers=headers, timeout=30)
        response.raise_for_status()

        if is_github and "application/vnd.github.v3.raw" in headers.get("Accept", ""): # GitHub raw URL
            # Try to decode as UTF-8, fallback to ISO-8859-1 then skip if fails
            try:
                return response.content.decode('utf-8')
            except UnicodeDecodeError:
                try:
                    return response.content.decode('iso-8859-1') # Common fallback
                except UnicodeDecodeError:
                    logger.warning(f"无法将 {url} 的内容解码为 UTF-8 或 ISO-8859-1。可能为二进制文件。")
                    return None
        else: # GitHub Contents API or GitLab Files API
            data = response.json()
            
            # 文件大小检查 (适用于返回 JSON 并包含 size 字段的 API)
            file_size = data.get('size')
            if file_size is not None and max_size_bytes is not None and file_size > max_size_bytes:
                logger.warning(f"文件 {url} 过大 ({file_size} 字节，限制 {max_size_bytes} 字节)。跳过获取内容。")
                return f"[Content not fetched: File size ({file_size} bytes) exceeds limit {max_size_bytes} bytes]"

            if data.get("encoding") == "base64" and data.get("content"):
                content_bytes = base64.b64decode(data["content"])
                # Try to decode as UTF-8, fallback to ISO-8859-1 then skip if fails
                try:
                    return content_bytes.decode('utf-8')
                except UnicodeDecodeError:
                    try:
                        return content_bytes.decode('iso-8859-1')
                    except UnicodeDecodeError:
                        logger.warning(f"无法将 {url} 的 base64 内容解码为 UTF-8 或 ISO-8859-1。可能为二进制文件。")
                        return None
            elif data.get("content") == "": # Empty file
                return ""
            else:
                logger.warning(f"从 {url} 获取文件内容时未找到 base64 内容或编码。响应: {data}")
                return None
    except requests.exceptions.RequestException as e:
        logger.error(f"从 {url} 获取文件内容时出错: {e}")
        return None
    except (json.JSONDecodeError, base64.binascii.Error, UnicodeDecodeError) as e:
        logger.error(f"解码/解析从 {url} 获取的文件内容时出错: {e}")
        return None


def get_github_pr_data_for_general_review(owner: str, repo_name: str, pull_number: int, access_token: str, pr_data: dict):
    """
    为 GitHub PR 获取粗粒度审查所需的数据：文件列表、每个文件的 diff、旧内容和新内容。
    pr_data 是 GitHub PR webhook 负载中的 'pull_request' 对象。
    """
    if not access_token:
        logger.error(f"错误: 仓库 {owner}/{repo_name} 未配置访问令牌。")
        return None

    current_github_api_url = _get_github_api_url()
    files_url = f"{current_github_api_url}/repos/{owner}/{repo_name}/pulls/{pull_number}/files"
    base_sha = pr_data.get('base', {}).get('sha')
    # head_sha = pr_data.get('head', {}).get('sha') # raw_url is already at head

    headers_files_api = {
        "Authorization": f"token {access_token}",
        "Accept": "application/vnd.github.v3+json"
    }
    headers_content_api = { # For fetching specific file content (potentially base_sha)
        "Authorization": f"token {access_token}",
        "Accept": "application/vnd.github.v3+json" # Gets JSON with base64 content
    }
    headers_raw_content_api = { # For fetching raw file content (new_content from raw_url)
        "Authorization": f"token {access_token}",
        "Accept": "application/vnd.github.v3.raw" # Gets raw content directly
    }

    general_review_data = []

    try:
        logger.info(f"从 {files_url} 获取 PR 文件列表 (用于粗粒度审查)。")
        response = requests.get(files_url, headers=headers_files_api, timeout=60)
        response.raise_for_status()
        files_api_data = response.json()

        if not files_api_data:
            logger.info(f"在 {owner}/{repo_name} 的 PR {pull_number} 中未找到文件。")
            return []

        for file_item in files_api_data:
            file_path = file_item.get('filename')
            status = file_item.get('status') # 'added', 'modified', 'removed', 'renamed'
            diff_text = file_item.get('patch', '')
            raw_url = file_item.get('raw_url') # Content at HEAD
            previous_filename = file_item.get('previous_filename')

            file_data_entry = {
                "file_path": file_path,
                "status": status,
                "diff_text": diff_text,
                "old_content": None
            }

            # 获取旧内容 (适用于 'modified', 'removed', 'renamed')
            path_for_old_content = previous_filename if status == 'renamed' and previous_filename else file_path
            if status in ['modified', 'removed', 'renamed'] and base_sha and path_for_old_content:
                # Check size if available (GitHub files API doesn't give old size directly)
                # We'll attempt to fetch and let _fetch_file_content_from_url handle large/binary via its internal JSON parsing if not raw
                old_content_url = f"{current_github_api_url}/repos/{owner}/{repo_name}/contents/{path_for_old_content}?ref={base_sha}"
                logger.info(f"获取旧内容: {path_for_old_content} (ref: {base_sha}) 从 {old_content_url}")
                file_data_entry["old_content"] = _fetch_file_content_from_url(old_content_url, headers_content_api, is_github=False, max_size_bytes=1024*1024) # Not raw, expect JSON, add size limit

            general_review_data.append(file_data_entry)

    except requests.exceptions.RequestException as e:
        logger.error(f"从 GitHub API ({files_url}) 获取粗粒度审查数据时出错: {e}")
        return None # Indicate error
    except Exception as e:
        logger.exception(f"为 {owner}/{repo_name} PR {pull_number} 准备粗粒度审查数据时发生意外错误:")
        return None

    return general_review_data




def add_github_pr_comment(owner, repo_name, pull_number, access_token, review, head_sha):
    """向 GitHub Pull Request 的特定行添加评论"""
    if not access_token:
        logger.error("错误: 无法添加评论，缺少访问令牌。")
        return False
    if not head_sha:
        logger.error("错误: 无法添加评论，缺少 head_sha。")
        return False

    current_github_api_url = _get_github_api_url()
    comment_url = f"{current_github_api_url}/repos/{owner}/{repo_name}/pulls/{pull_number}/comments"
    headers = {
        "Authorization": f"token {access_token}",
        "Accept": "application/vnd.github.v3+json",
        "Content-Type": "application/json"
    }

    body = f"""**AI Review [{review.get('severity', 'N/A').upper()}]**: {review.get('category', 'General')}

**分析**: {review.get('analysis', 'N/A')}

**建议**:
```suggestion
{review.get('suggestion', 'N/A')}
```
"""

    lines_info = review.get("lines", {})
    file_path = review.get("file")

    if not file_path:
        logger.warning("警告: 跳过评论，审查缺少 'file' 路径。")
        return False

    payload = {
        "body": body,
        "commit_id": head_sha,
        "path": file_path,
    }

    line_comment_possible = False
    if lines_info and lines_info.get("new") is not None:
        payload["line"] = lines_info["new"]
        line_comment_possible = True
        target_desc = f"file {file_path} line {lines_info['new']}"

    if not line_comment_possible:
        current_github_api_url = _get_github_api_url()
        general_comment_url = f"{current_github_api_url}/repos/{owner}/{repo_name}/issues/{pull_number}/comments"
        general_payload = {"body": f"**AI Review Comment (File: {file_path})**\n\n{body}"}
        target_desc = f"针对文件 {file_path} 的通用 PR 评论"
        current_url_to_use = general_comment_url
        current_payload_to_use = general_payload
        logger.info(f"{file_path} 上没有特定新行的审查。将作为通用 PR 评论发布。")
    else:
        current_url_to_use = comment_url
        current_payload_to_use = payload
        logger.info(f"尝试向 {target_desc} 添加行评论")

    try:
        response = requests.post(current_url_to_use, headers=headers, json=current_payload_to_use, timeout=30)
        response.raise_for_status()
        logger.info(f"成功向 GitHub PR #{pull_number} ({target_desc}) 添加评论")
        return True
    except requests.exceptions.RequestException as e:
        error_message = f"添加 GitHub 评论 ({target_desc}) 时出错: {e}"
        if 'response' in locals() and response is not None:
            error_message += f" - 状态: {response.status_code} - 响应体: {response.text[:500]}"
        logger.error(error_message)

        if line_comment_possible and current_url_to_use == comment_url:
            logger.warning("由于特定行评论错误，回退到作为通用 PR 评论发布。")
            current_github_api_url = _get_github_api_url()
            general_comment_url = f"{current_github_api_url}/repos/{owner}/{repo_name}/issues/{pull_number}/comments"
            fallback_payload = {"body": f"**(评论原针对 {target_desc})**\n\n{body}"}
            try:
                fallback_response = requests.post(general_comment_url, headers=headers, json=fallback_payload,
                                                  timeout=30)
                fallback_response.raise_for_status()
                logger.info(f"行评论失败后，成功作为通用 PR 讨论添加评论。")
                return True
            except Exception as fallback_e:
                fb_error_message = f"添加回退的通用 GitHub 评论时出错: {fallback_e}"
                if 'fallback_response' in locals() and fallback_response is not None:
                    fb_error_message += f" - 状态: {fallback_response.status_code} - 响应体: {fallback_response.text[:500]}"
                logger.error(fb_error_message)
                return False
        return False
    except Exception as e:
        logger.exception(f"添加 GitHub 评论 ({target_desc}) 时发生意外错误:")
        return False



def add_github_pr_general_comment(owner: str, repo_name: str, pull_number: int, access_token: str, review_text: str):
    """向 GitHub Pull Request 添加一个通用的粗粒度审查评论。"""
    if not access_token:
        logger.error("错误: 无法添加粗粒度评论，缺少访问令牌。")
        return False
    if not review_text.strip():
        logger.info("粗粒度审查文本为空，不添加评论。")
        return True # Technically successful as there's nothing to post

    current_github_api_url = _get_github_api_url()
    # General PR comments are posted as issue comments
    comment_url = f"{current_github_api_url}/repos/{owner}/{repo_name}/issues/{pull_number}/comments"
    headers = {
        "Authorization": f"token {access_token}",
        "Accept": "application/vnd.github.v3+json",
        "Content-Type": "application/json"
    }
    payload = {"body": review_text}

    try:
        response = requests.post(comment_url, headers=headers, json=payload, timeout=30)
        response.raise_for_status()
        logger.info(f"成功向 GitHub PR #{pull_number} 添加粗粒度审查评论。")
        return True
    except requests.exceptions.RequestException as e:
        error_message = f"添加 GitHub 粗粒度审查评论时出错: {e}"
        if 'response' in locals() and response is not None:
            error_message += f" - 状态: {response.status_code} - 响应体: {response.text[:500]}"
        logger.error(error_message)
        return False
    except Exception as e:
        logger.exception(f"添加 GitHub 粗粒度审查评论时发生意外错误:")
        return False

