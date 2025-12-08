from flask import render_template, send_file, request, jsonify
import os
import sys  # 新增导入
import json  # 新增导入
import logging
import atexit
import time
import redis  # 新增导入
from threading import Thread
from pathlib import Path
from scripts.risk_assessment import analyze_risk as run_risk_assessment

# 添加项目根目录到路径
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

# 全局任务状态（用于跟踪代码摘要生成任务）
generation_tasks = {}

# 用例知识库生成任务状态（专用于 TestCase KB）
kb_generation_tasks = {}

# 全局数据共享存储（用于 dev 和 qa 界面之间的数据传递）
shared_data = {}

# 当前配置的仓库信息（代码摘要）
current_repo_config = {}

# 当前配置的用例知识库信息
current_testcase_kb_config = {}

# Redis 客户端（用于缓存风险分析结果）
redis_client = None
# Pipeline 状态内存兜底（当 Redis 不可用时）
pipeline_status_memory: dict = {}
# 每次进程启动一个新的实例 ID，用于隔离旧的 pipeline 状态
RUN_INSTANCE_ID = os.environ.get("PIPELINE_RUN_ID") or f"run_{int(time.time())}"

def init_redis_for_cache():
    """初始化 Redis 客户端用于缓存"""
    global redis_client
    try:
        # 从 settings 获取 Redis 配置
        from config.settings import settings
        
        redis_client = redis.Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            db=settings.REDIS_DB,
            password=settings.REDIS_PASSWORD,
            decode_responses=True,  # 自动解码为字符串
            socket_connect_timeout=2,
            socket_timeout=2
        )
        # 测试连接
        redis_client.ping()
        logging.info(f"Redis 缓存连接成功: {settings.REDIS_HOST}:{settings.REDIS_PORT}/{settings.REDIS_DB}")
        return True
    except (redis.ConnectionError, redis.TimeoutError, Exception) as e:
        logging.warning(f"Redis 缓存连接失败，将不使用缓存: {e}")
        redis_client = None
        return False

# 初始化 Redis（如果可用）
try:
    init_redis_for_cache()
except Exception as e:
    logging.warning(f"初始化 Redis 缓存失败: {e}")

def get_cache_key(pr_url: str) -> str:
    """生成缓存键"""
    import hashlib
    # 使用 PR URL 的哈希值作为缓存键的一部分
    url_hash = hashlib.md5(pr_url.encode('utf-8')).hexdigest()[:12]
    return f"risk_assessment:{url_hash}"

def get_cached_risk_assessment(pr_url: str):
    """从 Redis 获取缓存的风险分析结果"""
    if not redis_client:
        return None
    
    try:
        cache_key = get_cache_key(pr_url)
        cached_data = redis_client.get(cache_key)
        if cached_data:
            import json
            result = json.loads(cached_data)
            logging.info(f"从缓存获取风险分析结果: {pr_url}")
            return result
    except Exception as e:
        logging.warning(f"读取缓存失败: {e}")
    
    return None

def set_cached_risk_assessment(pr_url: str, result: dict, expire_seconds: int = 3600):
    """将风险分析结果缓存到 Redis"""
    if not redis_client:
        return
    
    try:
        cache_key = get_cache_key(pr_url)
        import json
        cached_data = json.dumps(result, ensure_ascii=False)
        redis_client.setex(cache_key, expire_seconds, cached_data)
        logging.info(f"风险分析结果已缓存: {pr_url} (过期时间: {expire_seconds}秒)")
    except Exception as e:
        logging.warning(f"写入缓存失败: {e}")

# -------- Pipeline 状态存取（Redis 优先，内存兜底） --------
PIPELINE_STAGE_IDS = {"static", "risk", "test", "impact", "cases", "execute", "accept"}
PIPELINE_ALLOWED_STATES = {"pending", "running", "done", "failed"}
PIPELINE_EXPIRE_SECONDS = 7 * 24 * 60 * 60  # 7 天


def _pipeline_key(pr_url: str) -> str:
    return f"pipeline:{RUN_INSTANCE_ID}:status:{pr_url}"


def _default_pipeline_status():
    return {sid: {"state": "pending", "note": ""} for sid in PIPELINE_STAGE_IDS}


def load_pipeline_status(pr_url: str) -> dict:
    """从 Redis/内存获取 pipeline 状态，若不存在返回默认结构。"""
    if not pr_url:
        return _default_pipeline_status()
    key = _pipeline_key(pr_url)
    # Redis 优先
    if redis_client:
        try:
            cached = redis_client.get(key)
            if cached:
                return json.loads(cached)
        except Exception as e:
            logging.warning(f"读取 pipeline 状态失败，改用内存: {e}")
    # 内存兜底
    if key in pipeline_status_memory:
        return pipeline_status_memory.get(key, _default_pipeline_status())
    return _default_pipeline_status()


def save_pipeline_status(pr_url: str, status: dict):
    """保存 pipeline 状态到 Redis/内存。"""
    if not pr_url:
        return
    key = _pipeline_key(pr_url)
    status_json = json.dumps(status, ensure_ascii=False)
    if redis_client:
        try:
            redis_client.setex(key, PIPELINE_EXPIRE_SECONDS, status_json)
            return
        except Exception as e:
            logging.warning(f"写入 pipeline 状态失败，写入内存兜底: {e}")
    pipeline_status_memory[key] = status

# 尝试导入 api 模块（如果存在）
try:
    from api.app_factory import app, executor  # 导入 executor
    from api.core_config import (
        SERVER_HOST, SERVER_PORT, app_configs, ADMIN_API_KEY,
        init_redis_client, load_configs_from_redis
    )
    import api.core_config as core_config_module
    from api.services.llm_service import initialize_openai_client
    import api.services.llm_service as llm_service_module
    import api.routes.config_routes
    import api.routes.webhook_routes_detailed  # Changed
    import api.routes.webhook_routes_general  # Changed
    USE_API_MODULE = True
except ImportError:
    # 如果 api 模块不存在，使用 Flask 创建应用
    from flask import Flask
    from concurrent.futures import ThreadPoolExecutor
    
    app = Flask(__name__)
    executor = ThreadPoolExecutor(max_workers=4)
    SERVER_HOST = os.getenv("SERVER_HOST", "0.0.0.0")
    SERVER_PORT = int(os.getenv("SERVER_PORT", "8000"))
    USE_API_MODULE = False
    
    # 初始化大模型（使用项目中的方式）
    from config.settings import settings
    from src.llm.doubao_llm import DoubaoChatLLM
    
    # 全局 LLM 实例
    llm_instance = None
    
    def initialize_openai_client():
        """初始化大模型客户端"""
        global llm_instance
        try:
            llm_instance = DoubaoChatLLM(
                model_name=settings.DEFAULT_MODEL,
                base_url=settings.OPENAI_BASE_URL,
                api_key=settings.OPENAI_API_KEY,
                temperature=settings.TEMPERATURE
            )
            logging.info(f"大模型初始化成功: {settings.DEFAULT_MODEL}")
            logging.info(f"API Base URL: {settings.OPENAI_BASE_URL}")
        except Exception as e:
            logging.error(f"大模型初始化失败: {e}")
            raise


# --- 请求日志中间件 ---
@app.before_request
def log_request_info():
    """记录所有请求信息，用于调试"""
    logging.info("=" * 80)
    logging.info(f"[BEFORE_REQUEST] 收到请求: {request.method} {request.path}")
    logging.info(f"[BEFORE_REQUEST] 请求 URL: {request.url}")
    logging.info(f"[BEFORE_REQUEST] 请求端点: {request.endpoint}")
    if request.method == 'POST' and request.is_json:
        logging.info(f"[BEFORE_REQUEST] 请求体: {request.get_json()}")
    logging.info("=" * 80)


# --- Admin Page ---
@app.route('/admin')
def admin_page():
    """提供管理界面的 HTML 页面"""
    return render_template('admin.html')


# --- Vis Page ---
@app.route('/vis')
def vis_page():
    """提供可视化界面的 HTML 页面"""
    vis_dir = os.path.dirname(os.path.abspath(__file__))
    index_path = os.path.join(vis_dir, 'index.html')
    return send_file(index_path)


# --- Dev Page ---
@app.route('/dev')
def dev_page():
    """提供开发者界面的 HTML 页面"""
    vis_dir = os.path.dirname(os.path.abspath(__file__))
    dev_path = os.path.join(vis_dir, 'dev.html')
    return send_file(dev_path)


# --- QA Page ---
@app.route('/qa')
def qa_page():
    """提供QA界面的 HTML 页面"""
    vis_dir = os.path.dirname(os.path.abspath(__file__))
    qa_path = os.path.join(vis_dir, 'qa.html')
    return send_file(qa_path)


# --- API Routes ---
@app.route('/api/config/repo', methods=['POST'])
def config_repo():
    """配置仓库并生成代码摘要"""
    try:
        # 确保 settings 已导入
        if not USE_API_MODULE:
            from config.settings import settings
        else:
            # 如果使用 api 模块，尝试从那里获取配置
            try:
                from config.settings import settings
            except ImportError:
                return jsonify({'error': '无法加载配置模块'}), 500
        
        data = request.get_json() or {}
        
        # 安全地获取和清理输入
        repo_url = (data.get('repo_url') or '').strip()
        branch_str = data.get('branch')
        branch = branch_str.strip() if branch_str and isinstance(branch_str, str) else None
        output_dir = data.get('output_dir')
        if output_dir and isinstance(output_dir, str):
            output_dir = output_dir.strip() or None
        if not output_dir:
            output_dir = settings.SUMMARY_OUTPUT_DIR
        
        logging.info(f"收到配置请求: repo_url={repo_url}, branch={branch}, output_dir={output_dir}")
        
        if not repo_url:
            return jsonify({'error': '仓库URL不能为空'}), 400
        
        # 生成任务ID
        import uuid
        task_id = str(uuid.uuid4())
        
        # 创建任务状态
        generation_tasks[task_id] = {
            'status': 'running',
            'progress': 0,
            'message': '正在解析仓库路径...',
            'repo_url': repo_url,
            'error': None
        }
        
        # 在后台线程中执行生成任务
        def generate_summaries_task():
            try:
                # 确保 settings 可用
                if not USE_API_MODULE:
                    from config.settings import settings
                else:
                    try:
                        from config.settings import settings
                    except ImportError:
                        generation_tasks[task_id]['status'] = 'failed'
                        generation_tasks[task_id]['error'] = '无法加载配置模块'
                        return
                
                from src.utils.github_repo import resolve_repo_path
                from src.preprocessor.batch_processor import BatchProcessor
                
                # 更新状态
                generation_tasks[task_id]['message'] = '正在解析仓库路径...'
                generation_tasks[task_id]['progress'] = 10
                
                # 解析仓库路径
                actual_repo_path, is_cloned = resolve_repo_path(
                    repo_url,
                    cleanup=False,  # 不自动清理，保留仓库
                    branch=branch
                )
                
                generation_tasks[task_id]['message'] = '正在初始化处理器...'
                generation_tasks[task_id]['progress'] = 20
                
                # 创建批量处理器
                processor = BatchProcessor(
                    output_dir=output_dir,
                    model_name=settings.DEFAULT_MODEL,
                    supported_extensions=settings.SUPPORTED_EXTENSIONS,
                    base_url=settings.OPENAI_BASE_URL,
                    api_key=settings.OPENAI_API_KEY
                )
                
                generation_tasks[task_id]['message'] = '正在生成代码摘要...'
                generation_tasks[task_id]['progress'] = 30
                
                # 处理代码库
                failed_files = processor.process_repository(
                    repo_path=str(actual_repo_path),
                    exclude_dirs=settings.DEFAULT_EXCLUDE_DIRS,
                    exclude_files=settings.DEFAULT_EXCLUDE_FILES
                )
                
                if failed_files:
                    generation_tasks[task_id]['status'] = 'completed_with_errors'
                    generation_tasks[task_id]['message'] = f'摘要生成完成，但有 {len(failed_files)} 个文件处理失败'
                    generation_tasks[task_id]['progress'] = 90
                else:
                    generation_tasks[task_id]['status'] = 'completed'
                    generation_tasks[task_id]['message'] = '代码摘要生成完成！'
                    generation_tasks[task_id]['progress'] = 100
                
                generation_tasks[task_id]['repo_path'] = str(actual_repo_path)
                generation_tasks[task_id]['is_cloned'] = is_cloned
                generation_tasks[task_id]['output_dir'] = output_dir
                
                # 保存当前配置
                repo_name = repo_url.split('/')[-1] if '/' in repo_url else repo_url
                if repo_name.endswith('.git'):
                    repo_name = repo_name[:-4]
                current_repo_config.update({
                    'name': repo_name,
                    'repo_url': repo_url,
                    'branch': branch,
                    'output_dir': output_dir,
                })
                
            except Exception as e:
                error_msg = str(e)
                logging.error(f"生成摘要失败: {error_msg}", exc_info=True)
                generation_tasks[task_id]['status'] = 'failed'
                generation_tasks[task_id]['error'] = error_msg
                generation_tasks[task_id]['message'] = f'生成失败: {error_msg}'
                generation_tasks[task_id]['progress'] = 0
        
        # 启动后台任务
        thread = Thread(target=generate_summaries_task, daemon=True)
        thread.start()
        
        return jsonify({
            'task_id': task_id,
            'message': '任务已启动',
            'status': 'running'
        })
        
    except Exception as e:
        error_msg = str(e)
        logging.error(f"配置仓库失败: {error_msg}", exc_info=True)
        return jsonify({'error': error_msg}), 500


@app.route('/api/config/status/<task_id>', methods=['GET'])
def get_generation_status(task_id):
    """查询代码摘要生成状态"""
    if task_id not in generation_tasks:
        return jsonify({'error': '任务不存在'}), 404
    
    task = generation_tasks[task_id]
    return jsonify(task)


# --- 用例知识库配置 & 生成 API ---
@app.route('/api/testcase-kb/config', methods=['GET', 'POST'])
def testcase_kb_config_api():
    """获取或设置当前用例知识库配置"""
    try:
        # 确保 settings 已导入
        if not USE_API_MODULE:
            from config.settings import settings
        else:
            try:
                from config.settings import settings
            except ImportError:
                return jsonify({'error': '无法加载配置模块'}), 500

        global current_testcase_kb_config

        if request.method == 'POST':
            data = request.get_json() or {}
            mode = (data.get('mode') or '').strip() or 'existing'

            if mode not in ('existing', 'generate'):
                return jsonify({'error': 'mode 必须为 existing 或 generate'}), 400

            config = {
                'mode': mode,
                'repo': (data.get('repo') or settings.TESTCASE_KB_REPO or '').strip(),
                'branch': (data.get('branch') or settings.TESTCASE_KB_BRANCH or '').strip(),
                'output_dir': (data.get('output_dir') or settings.TESTCASE_KB_OUTPUT_DIR or '').strip(),
                'kb_json_path': (data.get('kb_json_path') or settings.TESTCASE_KB_JSON_PATH or '').strip(),
            }

            # existing 模式下需要校验 JSON 文件是否存在
            if mode == 'existing':
                kb_path = config['kb_json_path']
                if not kb_path:
                    return jsonify({'error': 'existing 模式下 kb_json_path 不能为空'}), 400

                kb_path_obj = Path(kb_path)
                if not kb_path_obj.is_absolute():
                    kb_path_obj = Path(project_root) / kb_path_obj

                if not kb_path_obj.exists():
                    return jsonify({'error': f'知识库文件不存在: {kb_path}'}), 404

                config['kb_json_path'] = str(kb_path_obj)

            current_testcase_kb_config.clear()
            current_testcase_kb_config.update(config)

            logging.info(f"设置用例知识库配置: {config}")
            return jsonify({'message': '用例知识库配置已保存', 'config': config})

        # GET: 返回当前配置（若无，则基于 settings 构造默认值）
        if current_testcase_kb_config:
            return jsonify(current_testcase_kb_config.copy())

        default_mode = 'existing' if settings.TESTCASE_KB_JSON_PATH else 'generate'
        default_config = {
            'mode': default_mode,
            'repo': settings.TESTCASE_KB_REPO,
            'branch': settings.TESTCASE_KB_BRANCH,
            'output_dir': settings.TESTCASE_KB_OUTPUT_DIR,
            'kb_json_path': settings.TESTCASE_KB_JSON_PATH,
        }
        return jsonify(default_config)

    except Exception as e:
        logging.error(f"处理用例知识库配置失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@app.route('/api/testcase-kb/generate', methods=['POST'])
def generate_testcase_kb():
    """根据配置生成用例知识库（调用 src.testcase_kb.generate_test_case_knowledge_base）"""
    import traceback
    logging.info("=" * 80)
    logging.info("!!! generate_testcase_kb 函数被调用 !!!")
    logging.info(f"调用栈: {traceback.format_stack()[-3:-1]}")
    logging.info(f"请求方法: {request.method}")
    logging.info(f"请求路径: {request.path}")
    logging.info(f"请求头: {dict(request.headers)}")
    logging.info(f"请求体: {request.get_json()}")
    logging.info("=" * 50)
    try:
        # 确保 settings 已导入
        if not USE_API_MODULE:
            from config.settings import settings
        else:
            try:
                from config.settings import settings
            except ImportError:
                return jsonify({'error': '无法加载配置模块'}), 500

        from src.testcase_kb import generate_test_case_knowledge_base

        data = request.get_json() or {}
        # 优先使用请求体中的配置，其次使用当前配置，最后退回到 settings
        repo = (data.get('repo')
                or current_testcase_kb_config.get('repo')
                or settings.TESTCASE_KB_REPO or '').strip()
        branch = (data.get('branch')
                  or current_testcase_kb_config.get('branch')
                  or settings.TESTCASE_KB_BRANCH or '').strip() or None
        output_dir = (data.get('output_dir')
                      or current_testcase_kb_config.get('output_dir')
                      or settings.TESTCASE_KB_OUTPUT_DIR or '').strip()

        if not repo:
            return jsonify({'error': '请在 settings.TESTCASE_KB_REPO 或请求体中配置 repo'}), 400

        # 生成任务ID
        import uuid
        task_id = str(uuid.uuid4())

        kb_generation_tasks[task_id] = {
            'status': 'running',
            'progress': 0,
            'message': '正在启动用例知识库生成任务...',
            'repo': repo,
            'branch': branch,
            'output_dir': output_dir,
            'kb_path': None,
            'error': None,
        }

        def build_kb_task():
            try:
                kb_generation_tasks[task_id]['message'] = '正在生成用例知识库...'
                kb_generation_tasks[task_id]['progress'] = 30

                # 尝试从settings获取PR分析目录
                pr_analysis_dir = None
                if hasattr(settings, 'PR_ANALYSIS_OUTPUT_DIR') and settings.PR_ANALYSIS_OUTPUT_DIR:
                    pr_analysis_dir = settings.PR_ANALYSIS_OUTPUT_DIR
                
                kb_path = generate_test_case_knowledge_base(
                    repo_source=repo,
                    branch=branch,
                    keep_clone=False,
                    regenerate_summaries=True,
                    summary_root=settings.SUMMARY_OUTPUT_DIR,
                    kb_output_dir=output_dir,
                    rule_config_path=None,
                    pr_analysis_dir=pr_analysis_dir,
                )

                kb_generation_tasks[task_id]['kb_path'] = str(kb_path)
                kb_generation_tasks[task_id]['status'] = 'completed'
                kb_generation_tasks[task_id]['message'] = '用例知识库生成完成'
                kb_generation_tasks[task_id]['progress'] = 100

                # 更新当前配置为 existing 模式
                current_testcase_kb_config.clear()
                current_testcase_kb_config.update({
                    'mode': 'existing',
                    'repo': repo,
                    'branch': branch or '',
                    'output_dir': output_dir,
                    'kb_json_path': str(kb_path),
                })

                logging.info(f"用例知识库生成完成: {kb_path}")

            except Exception as e:
                error_msg = str(e)
                logging.error(f"生成用例知识库失败: {error_msg}", exc_info=True)
                kb_generation_tasks[task_id]['status'] = 'failed'
                kb_generation_tasks[task_id]['error'] = error_msg
                kb_generation_tasks[task_id]['message'] = f'生成失败: {error_msg}'
                kb_generation_tasks[task_id]['progress'] = 0

        thread = Thread(target=build_kb_task, daemon=True)
        thread.start()

        return jsonify({
            'task_id': task_id,
            'status': 'running',
            'message': '用例知识库生成任务已启动',
        })

    except Exception as e:
        logging.error(f"启动用例知识库生成失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@app.route('/api/testcase-kb/status/<task_id>', methods=['GET'])
def get_testcase_kb_status(task_id):
    """查询用例知识库生成任务状态"""
    task = kb_generation_tasks.get(task_id)
    if not task:
        return jsonify({'error': '任务不存在'}), 404
    return jsonify(task)

@app.route('/api/config/settings', methods=['GET'])
def get_settings():
    """获取配置信息"""
    # 确保 settings 已导入
    if not USE_API_MODULE:
        from config.settings import settings
    else:
        try:
            from config.settings import settings
        except ImportError:
            return jsonify({'error': '无法加载配置模块'}), 500
    
    return jsonify({
        'summary_output_dir': settings.SUMMARY_OUTPUT_DIR,
        'default_model': settings.DEFAULT_MODEL,
        'openai_base_url': settings.OPENAI_BASE_URL,
        'supported_extensions': settings.SUPPORTED_EXTENSIONS,
        'default_exclude_dirs': settings.DEFAULT_EXCLUDE_DIRS,
        'default_exclude_files': settings.DEFAULT_EXCLUDE_FILES
    })


# --- 数据共享 API ---
@app.route('/api/data/share', methods=['GET', 'POST'])
def share_data():
    """数据共享接口：用于 dev 和 qa 界面之间的数据传递"""
    if request.method == 'POST':
        # 保存数据
        try:
            data = request.get_json() or {}
            shared_data.update(data)
            logging.info(f"保存共享数据: {list(data.keys())}")
            return jsonify({'message': '数据已保存', 'status': 'success'})
        except Exception as e:
            logging.error(f"保存共享数据失败: {e}", exc_info=True)
            return jsonify({'error': str(e)}), 500
    else:
        # 获取数据
        return jsonify(shared_data)


# --- PR 变更信息获取 API ---
@app.route('/api/pr/fetch-changes', methods=['POST'])
def fetch_pr_changes():
    """获取 PR 变更信息"""
    try:
        # 确保 settings 已导入
        if not USE_API_MODULE:
            from config.settings import settings
        else:
            try:
                from config.settings import settings
            except ImportError:
                return jsonify({'error': '无法加载配置模块'}), 500
        
        data = request.get_json() or {}
        pr_url = (data.get('pr_url') or '').strip()
        
        if not pr_url:
            return jsonify({'error': 'PR URL 不能为空'}), 400
        
        logging.info(f"开始获取 PR 变更信息: {pr_url}")
        
        # 解析 PR URL 获取仓库和 PR ID
        from src.pr_analyzer.pr_analyzer import PRChangeAnalyzer
        from src.pr_analyzer.vcs_services import get_github_pr_changes
        try:
            owner, repo_name, pr_number = PRChangeAnalyzer._parse_pr_url_static(pr_url)
        except Exception as e:
            logging.error(f"解析 PR URL 失败: {e}")
            return jsonify({'error': f'无法解析 PR URL: {str(e)}'}), 400
        
        # 生成输出目录名称：仓库+pr_id
        output_dir_name = f"{owner}_{repo_name}_pr{pr_number}"
        output_dir = Path(settings.PR_ANALYSIS_OUTPUT_DIR) / output_dir_name
        
        logging.info(f"输出目录: {output_dir}")
        
        # 检查是否已有分析结果
        if output_dir.exists() and (output_dir / "pr_change_lists_with_chains.json").exists():
            logging.info(f"使用已存在的分析结果: {output_dir}")
            # 读取已有结果
            import json
            with open(output_dir / "pr_change_lists_with_chains.json", 'r', encoding='utf-8') as f:
                existing_data = json.load(f)

            # 如果还没有基于 Git diff 的上下文文件，这里补生成一次
            context_file = output_dir / "pr_change_context.json"
            if not context_file.exists():
                github_token = getattr(settings, "GITHUB_TOKEN", "") or ""
                if not github_token:
                    logging.warning("GITHUB_TOKEN 未配置，无法为已存在的分析结果生成 pr_change_context.json")
                else:
                    try:
                        logging.info("为已存在的分析结果生成 pr_change_context.json ...")
                        structured_changes = get_github_pr_changes(owner, repo_name, int(pr_number), github_token)
                        if structured_changes is not None:
                            with context_file.open("w", encoding="utf-8") as cf:
                                json.dump(structured_changes, cf, ensure_ascii=False, indent=2)
                            logging.info("已生成变更上下文文件: %s", context_file)
                    except Exception as e:
                        logging.error(f"生成已存在结果的 pr_change_context.json 失败: {e}", exc_info=True)
            
            write_count = len(existing_data.get('write_list', []))
            read_count = len(existing_data.get('read_list', []))
            new_count = len(existing_data.get('new_list', []))
            
            return jsonify({
                'success': True,
                'message': '使用已存在的分析结果',
                'output_dir': str(output_dir),
                'write_count': write_count,
                'read_count': read_count,
                'new_count': new_count,
                'owner': owner,
                'repo_name': repo_name,
                'pr_number': pr_number,
            })
        
        # 获取当前配置的仓库路径
        repo_path = None
        if current_repo_config:
            repo_path = current_repo_config.get('repo_url') or current_repo_config.get('summary_dir')
            if repo_path and Path(repo_path).exists():
                # 如果是摘要目录，需要找到对应的仓库路径
                if Path(repo_path).name in ['summaries', 'pr_test'] or Path(repo_path).suffix == '':
                    # 尝试从摘要目录推断仓库路径
                    # 这里可能需要用户配置，暂时使用 GitHub URL
                    repo_path = f"https://github.com/{owner}/{repo_name}"
        
        if not repo_path:
            # 如果没有配置，从 PR URL 推断
            repo_path = f"https://github.com/{owner}/{repo_name}"
        
        logging.info(f"使用仓库路径: {repo_path}")
        
        # 在后台线程中执行分析
        import uuid
        task_id = str(uuid.uuid4())
        
        generation_tasks[task_id] = {
            'status': 'running',
            'progress': 0,
            'message': '正在解析仓库路径...',
            'pr_url': pr_url,
            'error': None
        }
        
        def analyze_pr_task():
            try:
                from src.utils.github_repo import resolve_repo_path
                from src.pr_analyzer.pr_analyzer import PRChangeAnalyzer
                from src.pr_analyzer.vcs_services import get_github_pr_changes
                
                generation_tasks[task_id]['message'] = '正在解析仓库路径...'
                generation_tasks[task_id]['progress'] = 10
                
                # 解析仓库路径
                actual_repo_path, is_cloned = resolve_repo_path(
                    repo_path,
                    cleanup=False,
                    branch=None
                )
                
                generation_tasks[task_id]['message'] = '正在初始化 PR 分析器...'
                generation_tasks[task_id]['progress'] = 30
                
                # 创建 PR 分析器
                analyzer = PRChangeAnalyzer(
                    repo_path=actual_repo_path,
                    exclude_dirs=settings.DEFAULT_EXCLUDE_DIRS,
                    exclude_files=settings.DEFAULT_EXCLUDE_FILES,
                )
                
                generation_tasks[task_id]['message'] = '正在分析 PR 变更...'
                generation_tasks[task_id]['progress'] = 50
                
                # 分析 PR
                result = analyzer.analyze_pr_from_url(pr_url, output_dir)

                # 生成基于 GitHub API 的变更上下文文件（pr_change_context.json）
                try:
                    github_token = getattr(settings, "GITHUB_TOKEN", "") or ""
                    if not github_token:
                        logging.warning("GITHUB_TOKEN 未配置，无法通过 GitHub API 生成 pr_change_context.json")
                    else:
                        logging.info("通过 GitHub API 获取 PR 变更的结构化上下文数据（后台任务）...")
                        structured_changes = get_github_pr_changes(owner, repo_name, int(pr_number), github_token)
                        if structured_changes is not None:
                            context_file = output_dir / "pr_change_context.json"
                            import json
                            with context_file.open("w", encoding="utf-8") as cf:
                                json.dump(structured_changes, cf, ensure_ascii=False, indent=2)
                            logging.info("后台任务已生成变更上下文文件: %s", context_file)
                except Exception as ctx_e:
                    logging.error(f"后台任务生成 pr_change_context.json 失败: {ctx_e}", exc_info=True)
                
                generation_tasks[task_id]['status'] = 'completed'
                generation_tasks[task_id]['message'] = 'PR 变更分析完成！'
                generation_tasks[task_id]['progress'] = 100
                generation_tasks[task_id]['output_dir'] = str(output_dir)
                generation_tasks[task_id]['write_count'] = len(result.get('write_list', []))
                generation_tasks[task_id]['read_count'] = len(result.get('read_list', []))
                generation_tasks[task_id]['new_count'] = len(result.get('new_list', []))
                generation_tasks[task_id]['owner'] = owner
                generation_tasks[task_id]['repo_name'] = repo_name
                generation_tasks[task_id]['pr_number'] = pr_number
                
            except Exception as e:
                logging.error(f"分析 PR 变更失败: {e}", exc_info=True)
                generation_tasks[task_id]['status'] = 'failed'
                
                # 提取关键错误信息
                error_msg = str(e)
                if len(error_msg) > 200:
                    # 提取关键错误信息
                    if 'git' in error_msg.lower() or 'clone' in error_msg.lower():
                        # 提取fatal或error行
                        import re
                        match = re.search(r'(fatal|error):[^\n]+', error_msg, re.IGNORECASE)
                        if match:
                            error_msg = match.group(0)[:150]
                        else:
                            # 提取第一行
                            error_msg = error_msg.split('\n')[0][:150]
                    else:
                        # 提取第一行
                        error_msg = error_msg.split('\n')[0][:150]
                
                generation_tasks[task_id]['error'] = error_msg
                generation_tasks[task_id]['message'] = f'分析失败: {error_msg}'
        
        # 启动后台任务
        thread = Thread(target=analyze_pr_task, daemon=True)
        thread.start()
        
        return jsonify({
            'task_id': task_id,
            'message': '分析任务已启动',
            'status': 'running',
            'output_dir': str(output_dir)
        })
        
    except Exception as e:
        logging.error(f"获取 PR 变更信息失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


# --- 风险分析 API ---
@app.route('/api/risk/analyze', methods=['POST'])
def analyze_risk():
    """分析 PR 风险（支持 Redis 缓存）"""
    try:
        data = request.get_json() or {}
        pr_url = (data.get('pr_url') or '').strip()
        force_refresh = data.get('force_refresh', False)  # 是否强制刷新缓存
        
        if not pr_url:
            return jsonify({'error': 'PR URL 不能为空'}), 400
        
        # 尝试从缓存获取结果
        if not force_refresh:
            cached_result = get_cached_risk_assessment(pr_url)
            if cached_result:
                logging.info(f"使用缓存的风险分析结果: {pr_url}")
                return jsonify(cached_result)
        
        logging.info(f"开始分析 PR 风险: {pr_url}")
        
        # 执行风险分析
        result = run_risk_assessment(pr_url)
        logging.info("风险分析完成，返回 %d 个问题", len(result.get('issues', [])))
        
        # 缓存结果（从 settings 获取过期时间）
        from config.settings import settings
        set_cached_risk_assessment(pr_url, result, expire_seconds=settings.RISK_ASSESSMENT_CACHE_EXPIRE)
        
        return jsonify(result)
        
    except FileNotFoundError as e:
        logging.error(f"风险分析失败: {e}")
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logging.error(f"风险分析失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


# --- 发起提测 API ---
@app.route('/api/test/request', methods=['POST'])
def request_test():
    """发起提测，生成飞书卡片并发送"""
    try:
        data = request.get_json() or {}
        pr_url = (data.get('pr_url') or '').strip()
        
        if not pr_url:
            return jsonify({'error': 'PR URL 不能为空'}), 400
        
        logging.info(f"发起提测请求: {pr_url}")
        
        # 解析 PR URL
        from src.pr_analyzer.pr_analyzer import PRChangeAnalyzer
        try:
            owner, repo_name, pr_number = PRChangeAnalyzer._parse_pr_url_static(pr_url)
        except Exception as e:
            logging.error(f"解析 PR URL 失败: {e}")
            return jsonify({'error': f'PR URL 格式错误: {str(e)}'}), 400
        
        # 获取变更影响分析结果
        from pathlib import Path
        from config.settings import settings
        
        # 使用与 fetch_pr_changes 一致的路径格式：{owner}_{repo_name}_pr{pr_number}
        output_dir_name = f"{owner}_{repo_name}_pr{pr_number}"
        output_dir = Path(settings.PR_ANALYSIS_OUTPUT_DIR) / output_dir_name
        call_chains_file = output_dir / "pr_change_lists_with_chains.json"
        context_file = output_dir / "pr_change_context.json"
        
        logging.info(f"查找变更分析文件: {call_chains_file}")
        
        # 如果文件不存在，提示用户先完成前置步骤
        if not call_chains_file.exists():
            logging.warning(f"变更分析文件不存在: {call_chains_file}")
            return jsonify({
                'error': '变更分析文件不存在，请先完成以下步骤：\n1. 点击"获取变更"按钮\n2. 点击"开始风险审查"按钮\n\n然后再点击"开始提测"'
            }), 400
        
        # 读取 PR 变更上下文（包含具体的代码 diff）
        diff_contexts = {}
        if context_file.exists():
            import json
            with open(context_file, 'r', encoding='utf-8') as f:
                diff_contexts = json.load(f)
            logging.info(f"已读取 PR 变更上下文，包含 {len(diff_contexts)} 个文件的变更")
        
        # 读取调用链数据
        import json
        with open(call_chains_file, 'r', encoding='utf-8') as f:
            call_chains_data = json.load(f)
        
        # 使用变更影响分析器分析功能影响和业务影响
        # 直接内联分析逻辑，避免导入整个 analyze_change_impact 模块（可能依赖不存在的类）
        logging.info("开始分析变更影响（功能影响和业务影响）...")
        
        # 内联的变更影响分析逻辑
        write_list = call_chains_data.get("write_list_with_chains", [])
        read_list = call_chains_data.get("read_list_with_chains", [])
        
        # 统计信息
        total_modified_files = len(write_list)
        total_modified_functions = sum(
            len(file_info.get("modified_functions", []))
            for file_info in write_list
        )
        total_affected_files = len(read_list)
        total_affected_functions = sum(
            len(file_info.get("affected_functions", []))
            for file_info in read_list
        )
        
        # 分析修改的函数并计算影响级别
        def calculate_impact_level(call_chains_count, direct_callers_count, direct_callees_count):
            """计算影响级别"""
            total_connections = call_chains_count + direct_callers_count + direct_callees_count
            if total_connections >= 5 or call_chains_count >= 3:
                return "high"
            elif total_connections >= 2 or call_chains_count >= 1:
                return "medium"
            else:
                return "low"
        
        modified_functions_detail = []
        for file_info in write_list:
            file_path = file_info.get("file", "")
            for func_info in file_info.get("modified_functions", []):
                func_name = func_info.get("function", "")
                call_chains = func_info.get("call_chains", [])
                direct_callers = func_info.get("direct_callers", [])
                direct_callees = func_info.get("direct_callees", [])
                
                impact_level = calculate_impact_level(
                    len(call_chains),
                    len(direct_callers),
                    len(direct_callees)
                )
                
                modified_functions_detail.append({
                    "file": file_path,
                    "function": func_name,
                    "line": func_info.get("line", 0),
                    "call_chains_count": len(call_chains),
                    "direct_callers_count": len(direct_callers),
                    "direct_callees_count": len(direct_callees),
                    "impact_level": impact_level,
                })
        
        # 按影响级别分类
        high_impact_functions = [f for f in modified_functions_detail if f["impact_level"] == "high"]
        medium_impact_functions = [f for f in modified_functions_detail if f["impact_level"] == "medium"]
        low_impact_functions = [f for f in modified_functions_detail if f["impact_level"] == "low"]
        
        # 构建影响分析结果
        impact_result = {
            "impact_analysis": {
                "summary": {
                    "total_modified_files": total_modified_files,
                    "total_modified_functions": total_modified_functions,
                    "total_affected_files": total_affected_files,
                    "total_affected_functions": total_affected_functions,
                },
                "modified_functions": modified_functions_detail,
                "high_impact_functions": high_impact_functions,
                "medium_impact_functions": medium_impact_functions,
                "low_impact_functions": low_impact_functions,
            }
        }
        
        # 提取影响分析结果
        impact_analysis = impact_result.get("impact_analysis", {})
        summary = impact_analysis.get("summary", {})
        
        total_modified_files = summary.get("total_modified_files", 0)
        total_modified_functions = summary.get("total_modified_functions", 0)
        total_affected_files = summary.get("total_affected_files", 0)
        total_affected_functions = summary.get("total_affected_functions", 0)
        
        # 提取高影响函数（核心功能），生成更具体的描述
        high_impact_functions = impact_analysis.get("high_impact_functions", [])
        medium_impact_functions = impact_analysis.get("medium_impact_functions", [])
        
        # 生成核心功能列表（更清晰的描述）
        core_functions = []
        for func in high_impact_functions[:5]:  # 取前5个高影响函数
            func_name = func.get('function', '')
            file_path = func.get('file', '')
            func_line = func.get('line', 0)
            
            # 尝试从 diff 中提取关键变更描述
            change_desc = ""
            if file_path in diff_contexts:
                file_changes = diff_contexts[file_path].get("changes", [])
                # 查找函数附近的变更
                func_changes = [c for c in file_changes 
                               if c.get("new_line") and abs(c.get("new_line", 0) - func_line) <= 15]
                
                # 分析变更类型
                added_count = len([c for c in func_changes if c.get("type") == "add"])
                deleted_count = len([c for c in func_changes if c.get("type") == "delete"])
                
                if added_count > 0 and deleted_count > 0:
                    change_desc = f"逻辑修改（+{added_count}行/-{deleted_count}行）"
                elif added_count > 0:
                    change_desc = f"新增功能（+{added_count}行）"
                elif deleted_count > 0:
                    change_desc = f"功能删除（-{deleted_count}行）"
                
                # 尝试提取关键代码片段
                if not change_desc:
                    for change in func_changes[:2]:
                        content = change.get("content", "").strip()
                        if content and len(content) > 15 and not content.startswith("#"):
                            if len(content) > 40:
                                change_desc = content[:40] + "..."
                            else:
                                change_desc = content
                            break
            
            if change_desc:
                core_functions.append(f"{func_name} ({file_path}) - {change_desc}")
            else:
                core_functions.append(f"{func_name} ({file_path})")
        
        # 如果没有高影响函数，使用中影响函数
        if not core_functions and medium_impact_functions:
            for func in medium_impact_functions[:3]:
                func_name = func.get('function', '')
                file_path = func.get('file', '')
                core_functions.append(f"{func_name} ({file_path})")
        
        # 分析业务影响范围
        business_impacts = []
        if total_affected_files > 0:
            business_impacts.append(f"影响 {total_affected_files} 个相关文件，{total_affected_functions} 个相关函数")
        if high_impact_functions:
            business_impacts.append(f"{len(high_impact_functions)} 个高影响函数需要重点关注")
        if medium_impact_functions:
            business_impacts.append(f"{len(medium_impact_functions)} 个中影响函数需要回归测试")
        
        # 判断影响级别（基于影响范围）
        if total_affected_files > 5 or len(high_impact_functions) > 5:
            impact_level = "high"
        elif total_affected_files > 2 or len(high_impact_functions) > 2:
            impact_level = "medium"
        else:
            impact_level = "low"
        
        impact_reason = f"修改了 {total_modified_files} 个文件，{total_modified_functions} 个函数"
        if total_affected_files > 0:
            impact_reason += f"；影响 {total_affected_files} 个相关文件，{total_affected_functions} 个相关函数"
        
        # 生成测试范围（基于影响分析和具体代码变更）
        test_scopes = []
        
        # 根据具体的函数和文件生成更具体的测试场景
        if high_impact_functions:
            normal_items = []
            for func in high_impact_functions[:5]:
                func_name = func.get('function', '')
                file_path = func.get('file', '')
                # 尝试从 diff 中提取关键变更信息
                key_change = ""
                if file_path in diff_contexts:
                    file_changes = diff_contexts[file_path].get("changes", [])
                    # 查找函数相关的变更（根据行号）
                    func_line = func.get('line', 0)
                    func_changes = [c for c in file_changes 
                                   if c.get("new_line") and abs(c.get("new_line", 0) - func_line) <= 10]
                    
                    # 从变更中提取关键信息
                    for change in func_changes[:3]:
                        content = change.get("content", "").strip()
                        if content and len(content) > 10:
                            # 提取关键逻辑（去除空白和注释）
                            if not content.startswith("#") and not content.startswith("//"):
                                if len(content) > 60:
                                    key_change = content[:60] + "..."
                                else:
                                    key_change = content
                                break
                
                if key_change:
                    normal_items.append(f"{func_name} ({file_path}) - {key_change}")
                else:
                    normal_items.append(f"{func_name} ({file_path})")
            
            if normal_items:
                test_scopes.append({
                    "type": "核心功能验证",
                    "items": normal_items
                })
        
        # 回归场景：基于受影响函数生成具体场景
        if total_affected_functions > 0:
            regression_items = []
            # 从 read_list 中提取受影响的函数
            for file_info in read_list[:3]:  # 最多3个文件
                affected_funcs = file_info.get("affected_functions", [])[:2]  # 每个文件最多2个函数
                for func in affected_funcs:
                    func_name = func.get("function", "")
                    file_path = file_info.get("file", "")
                    if func_name:
                        regression_items.append(f"{func_name} ({file_path}) - 可能受本次变更影响")
            
            if regression_items:
                test_scopes.append({
                    "type": "回归测试",
                    "items": regression_items
                })
            else:
                test_scopes.append({
                    "type": "回归测试",
                    "items": [f"验证 {total_affected_functions} 个相关函数的功能是否正常"]
                })
        
        # 边界场景：基于中影响函数生成具体场景
        if medium_impact_functions:
            boundary_items = []
            for func in medium_impact_functions[:3]:
                func_name = func.get('function', '')
                file_path = func.get('file', '')
                # 根据函数名和文件路径生成更具体的测试场景描述
                test_focus = ""
                if "query" in func_name.lower() or "get" in func_name.lower() or "select" in func_name.lower():
                    test_focus = "测试空值查询、异常参数、大数据量查询等边界情况"
                elif "update" in func_name.lower() or "modify" in func_name.lower() or "save" in func_name.lower():
                    test_focus = "测试并发更新、数据一致性、事务回滚等场景"
                elif "delete" in func_name.lower() or "remove" in func_name.lower():
                    test_focus = "测试删除不存在数据、级联删除、权限校验等场景"
                elif "create" in func_name.lower() or "add" in func_name.lower() or "insert" in func_name.lower():
                    test_focus = "测试重复创建、数据校验、必填字段等场景"
                elif "validate" in func_name.lower() or "check" in func_name.lower():
                    test_focus = "测试各种边界值、异常输入、格式校验等场景"
                else:
                    test_focus = "测试边界条件和异常情况"
                
                boundary_items.append(f"{func_name} ({file_path}) - {test_focus}")
            
            if boundary_items:
                test_scopes.append({
                    "type": "边界测试",
                    "items": boundary_items
                })
        
        # 如果没有测试范围，添加默认项
        if not test_scopes:
            test_scopes.append({
                "type": "基础功能验证",
                "items": [f"验证 {total_modified_functions} 个修改函数的基本功能是否正常"]
            })
        
        # 使用 LLM 分析业务影响和生成更具体的变更摘要
        business_impact_analysis = None
        detailed_change_summary = None
        
        if diff_contexts:
            try:
                from openai import OpenAI
                from config.settings import settings
                
                # 构建变更内容摘要（用于 LLM 分析）
                change_summary_parts = []
                for file_path, file_data in list(diff_contexts.items())[:5]:  # 最多分析5个文件
                    changes = file_data.get("changes", [])
                    added_lines = [c.get("content", "") for c in changes if c.get("type") == "add"][:10]
                    deleted_lines = [c.get("content", "") for c in changes if c.get("type") == "delete"][:10]
                    
                    if added_lines or deleted_lines:
                        change_summary_parts.append(f"文件: {file_path}")
                        if deleted_lines:
                            change_summary_parts.append("删除的代码:")
                            change_summary_parts.extend([f"  - {line[:100]}" for line in deleted_lines[:5]])
                        if added_lines:
                            change_summary_parts.append("新增的代码:")
                            change_summary_parts.extend([f"  + {line[:100]}" for line in added_lines[:5]])
                
                change_content = "\n".join(change_summary_parts)
                
                # 构建 LLM 提示词
                llm_prompt = f"""你是一位资深的测试架构师，需要分析代码变更的业务影响。

本次 PR 的代码变更内容：
{change_content}

修改的函数列表：
{chr(10).join([f"- {f.get('function', '')} ({f.get('file', '')})" for f in modified_functions_detail[:10]])}

请分析并回答以下问题：

1. **变更意图**：用一句话概括这次改动是为了解决什么问题或实现什么功能？
2. **业务影响**：本次变更可能会影响哪些业务功能？请列出2-3个具体的业务场景。
3. **变更摘要**：生成一段简洁明了的变更摘要（50-100字），让测试者一看就知道做了什么更改。

请严格按照以下 JSON 格式输出（只输出 JSON，不要添加任何其他文字，包括代码块标记）：
{{
  "change_intent": "一句话概括变更意图",
  "business_impacts": ["业务影响1（例如：用户登录功能可能受影响）", "业务影响2（例如：订单查询性能可能变化）", "业务影响3"],
  "change_summary": "变更摘要（50-100字，清晰说明做了什么更改）"
}}"""
                
                client = OpenAI(
                    base_url=getattr(settings, "OPENAI_BASE_URL", ""),
                    api_key=getattr(settings, "OPENAI_API_KEY", ""),
                )
                response = client.chat.completions.create(
                    model=getattr(settings, "OPENAI_MODEL", "gpt-4.1-nano-2025-04-14"),
                    messages=[{"role": "user", "content": llm_prompt}],
                    temperature=settings.TEMPERATURE,
                )
                
                raw_output = response.choices[0].message.content if response.choices else ""
                
                # 解析 LLM 输出
                if raw_output:
                    # 尝试提取 JSON（支持嵌套结构）
                    import re
                    # 先尝试直接解析
                    try:
                        business_impact_analysis = json.loads(raw_output)
                        detailed_change_summary = business_impact_analysis.get("change_summary", "")
                        logging.info("LLM 业务影响分析完成")
                    except json.JSONDecodeError:
                        # 如果直接解析失败，尝试提取 JSON 块
                        # 查找第一个 { 到最后一个 } 之间的内容
                        start_idx = raw_output.find('{')
                        end_idx = raw_output.rfind('}')
                        if start_idx >= 0 and end_idx > start_idx:
                            json_str = raw_output[start_idx:end_idx+1]
                            try:
                                business_impact_analysis = json.loads(json_str)
                                detailed_change_summary = business_impact_analysis.get("change_summary", "")
                                logging.info("LLM 业务影响分析完成（从提取的 JSON 块）")
                            except json.JSONDecodeError as e:
                                logging.warning(f"解析 LLM 业务影响分析失败: {e}")
                                logging.debug(f"原始输出: {raw_output[:500]}")
                        else:
                            logging.warning("无法在 LLM 输出中找到 JSON 结构")
                
            except Exception as e:
                logging.warning(f"LLM 业务影响分析失败，将使用默认摘要: {e}", exc_info=True)
        
        # 生成变更摘要（优先使用 LLM 生成的，否则使用默认的）
        if detailed_change_summary:
            change_summary = detailed_change_summary
        else:
            change_summary = f"本次 PR 修改了 {total_modified_files} 个文件，涉及 {total_modified_functions} 个函数。"
            if total_affected_files > 0:
                change_summary += f"影响范围：{total_affected_files} 个相关文件，{total_affected_functions} 个相关函数。"
            if high_impact_functions:
                change_summary += f"识别出 {len(high_impact_functions)} 个高影响函数，需要重点测试。"
        
        # 使用 LLM 分析的业务影响（如果可用）
        if business_impact_analysis and business_impact_analysis.get("business_impacts"):
            business_impacts = business_impact_analysis.get("business_impacts", [])
        elif business_impacts:
            # 保留原有的业务影响分析
            pass
        else:
            business_impacts = ["影响范围较小，建议进行基础功能验证"]
        
        # 将影响级别映射为风险级别（用于飞书卡片显示）
        risk_level = impact_level
        risk_reason = impact_reason
        
        # 生成 QA 页面链接
        base_url = request.host_url.rstrip('/')
        qa_url = f"{base_url}/qa?pr_url={pr_url}"
        
        # 发送飞书卡片
        from src.utils.feishu_notifier import FeishuNotifier
        try:
            notifier = FeishuNotifier()
        except ValueError as e:
            logging.error(f"飞书通知器初始化失败: {e}")
            return jsonify({'error': f'飞书配置错误: {str(e)}'}), 500
        
        # 从 PR URL 提取 PR 标题（简化处理）
        pr_title = f"PR #{pr_number}"
        
        # 将业务影响转换为风险格式（用于飞书卡片显示）
        # 注意：这里虽然叫 risks，但实际是业务影响
        # 优先使用 LLM 分析的业务影响
        if business_impact_analysis and business_impact_analysis.get("business_impacts"):
            business_impacts_display = business_impact_analysis.get("business_impacts", [])
        elif business_impacts:
            business_impacts_display = business_impacts
        else:
            business_impacts_display = ["影响范围较小，建议进行基础功能验证"]
        
        logging.info(f"准备发送飞书卡片: {repo_name} - PR #{pr_number}")
        success = notifier.send_test_application(
            title=f"{repo_name} - PR #{pr_number}",
            repository=f"{owner}/{repo_name}",
            pr_title=pr_title,
            developer="开发者",  # TODO: 可以从 PR 信息中获取
            change_summary=change_summary,
            test_scopes=test_scopes,
            core_functions=core_functions[:5] if core_functions else ["待分析"],
            risks=business_impacts_display,  # 实际是业务影响，不是风险
            risk_level=risk_level,  # 实际是影响级别
            risk_reason=risk_reason,  # 实际是影响原因
            pr_url=qa_url  # 使用 QA 页面链接
        )
        
        if success:
            logging.info(f"飞书卡片发送成功: {repo_name} - PR #{pr_number}")
            return jsonify({
                'message': '提测申请已发送到飞书群组',
                'qa_url': qa_url
            })
        else:
            logging.error(f"飞书卡片发送失败: {repo_name} - PR #{pr_number}")
            return jsonify({'error': '发送飞书消息失败，请检查飞书 Webhook URL 配置'}), 500
        
    except Exception as e:
        logging.error(f"发起提测失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


# --- 获取业务影响分析 API ---
@app.route('/api/qa/business-impact', methods=['GET'])
def get_business_impact():
    """生成业务影响分析（使用 LLM，基于变更文件和代码库摘要）"""
    try:
        pr_url = request.args.get('pr_url', '').strip()
        
        if not pr_url:
            return jsonify({'error': 'PR URL 不能为空'}), 400
        
        # 解析 PR URL（使用静态方法，不需要实例化）
        try:
            from src.pr_analyzer.pr_analyzer import PRChangeAnalyzer
            owner, repo_name, pr_number = PRChangeAnalyzer._parse_pr_url_static(pr_url)
        except Exception as e:
            logging.error(f"解析 PR URL 失败: {e}")
            return jsonify({'error': f'无效的 PR URL: {str(e)}'}), 400
        
        # 定位 PR 分析输出目录
        output_dir_name = f"{owner}_{repo_name}_pr{pr_number}"
        output_dir = Path(settings.PR_ANALYSIS_OUTPUT_DIR) / output_dir_name
        
        # 读取变更上下文
        context_file = output_dir / "pr_change_context.json"
        if not context_file.exists():
            return jsonify({
                'error': '未找到变更文件，请先完成"获取变更"操作',
                'has_data': False
            }), 404
        
        with open(context_file, 'r', encoding='utf-8') as f:
            diff_contexts = json.load(f)
        
        # 读取变更列表（获取修改的函数信息）
        call_chains_file = output_dir / "pr_change_lists_with_chains.json"
        if not call_chains_file.exists():
            return jsonify({
                'error': '未找到变更列表文件，请先完成"获取变更"操作',
                'has_data': False
            }), 404
        
        with open(call_chains_file, 'r', encoding='utf-8') as f:
            call_chains_data = json.load(f)
        
        write_list = call_chains_data.get("write_list_with_chains", [])
        
        # 收集修改的函数列表
        modified_functions = []
        for file_info in write_list:
            file_path = file_info.get("file", "")
            for func_info in file_info.get("modified_functions", []):
                modified_functions.append({
                    "file": file_path,
                    "function": func_info.get("function", ""),
                    "line": func_info.get("line", 0)
                })
        
        # 读取代码库摘要
        from scripts.risk_assessment import RiskAssessmentEngine
        risk_engine = RiskAssessmentEngine()
        summary_dir = risk_engine._locate_summary_dir(owner, repo_name)
        
        code_summaries = ""
        if summary_dir:
            # 收集相关文件的摘要
            from scripts.generate_pr_test_strategy import collect_code_summaries
            impacted_functions = [f"{f['file']}:{f['function']}" for f in modified_functions]
            code_summaries = collect_code_summaries(summary_dir, impacted_functions)
        else:
            code_summaries = "（未找到代码库摘要文件）"
        
        # 构建变更内容摘要
        change_content_parts = []
        for file_path, file_data in list(diff_contexts.items())[:10]:  # 最多分析10个文件
            changes = file_data.get("changes", [])
            added_lines = [c.get("content", "") for c in changes if c.get("type") == "add"][:15]
            deleted_lines = [c.get("content", "") for c in changes if c.get("type") == "delete"][:15]
            
            if added_lines or deleted_lines:
                change_content_parts.append(f"文件: {file_path}")
                if deleted_lines:
                    change_content_parts.append("删除的代码:")
                    change_content_parts.extend([f"  - {line[:150]}" for line in deleted_lines[:8]])
                if added_lines:
                    change_content_parts.append("新增的代码:")
                    change_content_parts.extend([f"  + {line[:150]}" for line in added_lines[:8]])
                change_content_parts.append("")  # 空行分隔
        
        change_content = "\n".join(change_content_parts)
        
        # 构建修改函数列表文本
        modified_functions_text = "\n".join([
            f"- {f['function']} ({f['file']}:{f['line']})" 
            for f in modified_functions[:20]  # 最多20个函数
        ])
        
        # 使用 LLM 生成业务影响分析
        from prompt.prompt_loader import get_prompt
        from openai import OpenAI
        
        template = get_prompt("business_impact_analysis", "system_prompt")
        prompt = template.format(
            code_summaries=code_summaries[:5000],  # 限制长度
            change_content=change_content[:8000],  # 限制长度
            modified_functions=modified_functions_text
        )
        
        client = OpenAI(
            base_url=getattr(settings, "OPENAI_BASE_URL", ""),
            api_key=getattr(settings, "OPENAI_API_KEY", ""),
        )
        response = client.chat.completions.create(
            model=getattr(settings, "OPENAI_MODEL", "gpt-4.1-nano-2025-04-14"),
            messages=[{"role": "user", "content": prompt}],
            temperature=settings.TEMPERATURE,
        )
        
        raw_output = response.choices[0].message.content if response.choices else ""
        
        # 解析 LLM 输出
        if not raw_output:
            return jsonify({
                'error': 'LLM 生成业务影响分析失败：输出为空',
                'has_data': False
            }), 500
        
        # 提取 JSON
        import re
        start_idx = raw_output.find('{')
        end_idx = raw_output.rfind('}')
        if start_idx >= 0 and end_idx > start_idx:
            json_str = raw_output[start_idx:end_idx+1]
            try:
                business_impact = json.loads(json_str)
                business_impacts = business_impact.get('business_impacts', [])
                logging.info(f"LLM 业务影响分析生成成功: PR {pr_url}, 识别到 {len(business_impacts)} 个业务影响领域")
                
                # 验证业务影响数据
                if not business_impacts or len(business_impacts) == 0:
                    logging.warning("LLM 返回的业务影响数组为空")
                elif len(business_impacts) == 1:
                    logging.warning(f"LLM 只识别到 1 个业务影响领域，可能需要优化提示词")
                
                return jsonify({
                    'has_data': True,
                    **business_impact
                })
            except json.JSONDecodeError as e:
                logging.error(f"解析 LLM 业务影响分析失败: {e}")
                logging.debug(f"原始输出: {raw_output[:500]}")
                return jsonify({
                    'error': f'解析业务影响分析结果失败: {str(e)}',
                    'has_data': False
                }), 500
        else:
            return jsonify({
                'error': 'LLM 输出格式不正确，未找到 JSON 结构',
                'has_data': False
            }), 500
        
    except FileNotFoundError as e:
        logging.error(f"获取业务影响分析失败: {e}")
        return jsonify({'error': str(e)}), 404
    except Exception as e:
        logging.error(f"获取业务影响分析失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


# --- 生成推荐用例 API ---
@app.route('/api/qa/generate-test-cases', methods=['POST'])
def generate_test_cases():
    """生成推荐用例（基于用例知识库和变更文件，实现方法、语义的多级用例匹配）"""
    try:
        data = request.get_json() or {}
        pr_url = data.get('pr_url', '').strip()
        llm_rate = data.get('llm_rate', 55)  # LLM协同度，默认55%
        
        if not pr_url:
            return jsonify({'error': 'PR URL 不能为空'}), 400
        
        # 限制llm_rate范围在10-90之间
        llm_rate = max(10, min(90, int(llm_rate)))
        logging.info(f"LLM协同度: {llm_rate}%")
        
        # 解析 PR URL
        try:
            from src.pr_analyzer.pr_analyzer import PRChangeAnalyzer
            owner, repo_name, pr_number = PRChangeAnalyzer._parse_pr_url_static(pr_url)
        except Exception as e:
            logging.error(f"解析 PR URL 失败: {e}")
            return jsonify({'error': f'无效的 PR URL: {str(e)}'}), 400
        
        # 检查用例知识库配置
        kb_config = current_testcase_kb_config.get('kb_json_path') or settings.TESTCASE_KB_JSON_PATH
        if not kb_config:
            return jsonify({'error': '用例知识库未配置，请先在"用例知识库配置"中设置'}), 400
        
        kb_path = Path(kb_config)
        if not kb_path.exists():
            return jsonify({'error': f'用例知识库文件不存在: {kb_config}'}), 404
        
        # 定位 PR 分析输出目录
        output_dir_name = f"{owner}_{repo_name}_pr{pr_number}"
        output_dir = Path(settings.PR_ANALYSIS_OUTPUT_DIR) / output_dir_name
        
        # 读取变更列表
        call_chains_file = output_dir / "pr_change_lists_with_chains.json"
        if not call_chains_file.exists():
            return jsonify({
                'error': '未找到变更列表文件，请先完成"获取变更"操作',
                'has_data': False
            }), 404
        
        with open(call_chains_file, 'r', encoding='utf-8') as f:
            call_chains_data = json.load(f)
        
        # 读取变更上下文（用于判断新增文件）
        context_file = output_dir / "pr_change_context.json"
        diff_contexts = {}
        if context_file.exists():
            with open(context_file, 'r', encoding='utf-8') as f:
                diff_contexts = json.load(f)
        
        write_list = call_chains_data.get("write_list_with_chains", [])
        new_list = call_chains_data.get("new_list_with_chains", [])
        
        # 收集所有修改和新增的函数
        all_functions = []
        for file_info in write_list:
            file_path = file_info.get("file", "")
            for func_info in file_info.get("modified_functions", []):
                all_functions.append({
                    "file": file_path,
                    "function": func_info.get("function", ""),
                    "line": func_info.get("line", 0),
                    "is_new": False
                })
        
        for file_info in new_list:
            file_path = file_info.get("file", "")
            for func_info in file_info.get("new_functions", []):
                all_functions.append({
                    "file": file_path,
                    "function": func_info.get("function", ""),
                    "line": func_info.get("line", 0),
                    "is_new": True
                })
        
        # 判断文件是否为新增
        new_files = set()
        for file_path in diff_contexts.keys():
            # 检查文件状态（如果有的话）
            # 这里简化处理，假设在 new_list 中的就是新增文件
            for file_info in new_list:
                if file_info.get("file") == file_path:
                    new_files.add(file_path)
                    break
        
        # 使用用例知识库进行匹配
        test_cases = []
        
        try:
            from src.testcase_kb.ast_fingerprint_matcher import ASTFingerprintMatcher
            
            # 初始化匹配器（可能失败，需要捕获异常）
            try:
                matcher = ASTFingerprintMatcher(kb_path=kb_path)
            except Exception as e:
                logging.error(f"初始化 ASTFingerprintMatcher 失败: {e}", exc_info=True)
                # 如果 AST 匹配器初始化失败，只使用语义匹配
                matcher = None
            
            # 对于每个函数，进行方法级和语义级匹配
            for func_info in all_functions:
                file_path = func_info["file"]
                func_name = func_info["function"]
                is_new_file = file_path in new_files
                
                if is_new_file:
                    # 新增文件：使用 LLM 生成测试用例
                    try:
                        llm_generated_cases = _generate_test_cases_with_llm(
                            file_path, func_name, func_info, diff_contexts.get(file_path, {})
                        )
                        test_cases.extend(llm_generated_cases)
                    except Exception as e:
                        logging.warning(f"为新增文件生成测试用例失败 {file_path}:{func_name}: {e}")
                else:
                    # 已存在文件：使用知识库匹配
                    try:
                        method_matches = []
                        
                        # 方法级匹配（AST指纹匹配）- 如果匹配器可用
                        if matcher:
                            try:
                                function_list = [{
                                    "file": file_path,
                                    "function": func_name,
                                    "line": func_info.get("line", 0)
                                }]
                                
                                # 需要提供 repo_root，这里尝试多个可能的路径
                                possible_roots = [
                                    Path(settings.PR_ANALYSIS_OUTPUT_DIR).parent,
                                    Path(file_path).parent.parent if file_path else None,
                                    Path(kb_path).parent.parent if kb_path else None,
                                ]
                                
                                method_match_result = None
                                for repo_root in possible_roots:
                                    if repo_root and repo_root.exists():
                                        try:
                                            method_match_result = matcher.match_by_function_names(function_list, repo_root)
                                            if method_match_result and method_match_result.get("matched_entries"):
                                                logging.info(f"AST匹配成功，使用repo_root: {repo_root}")
                                                break
                                        except Exception as e:
                                            logging.debug(f"尝试repo_root {repo_root} 失败: {e}")
                                            continue
                                
                                # 从匹配结果中提取用例
                                if method_match_result:
                                    matched_entries = method_match_result.get("matched_entries", [])
                                    if matched_entries:
                                        logging.info(f"AST匹配到 {len(matched_entries)} 个用例: {file_path}:{func_name}")
                                    for entry_id in matched_entries:
                                        # 从知识库中查找对应的 entry
                                        entry = _find_entry_in_kb(kb_path, entry_id)
                                        if entry:
                                            method_matches.append({
                                                "entry_id": entry_id,
                                                "component_name": entry.get("component_name", ""),
                                                "summary": entry.get("summary", ""),
                                                "logic_labels": entry.get("logic_labels", []),
                                                "scenarios": entry.get("scenarios", []),
                                                "match_type": "方法匹配",
                                                # 包含完整的测试用例信息
                                                "pre_conditions": entry.get("pre_conditions", []),
                                                "test_steps": entry.get("test_steps", []),
                                                "expected_result": entry.get("expected_result", ""),
                                                "expected_results": entry.get("expected_results", []),
                                                "scenario_title": entry.get("scenario_title", ""),
                                                "category": entry.get("category", "functional"),
                                                "priority": entry.get("priority", "medium"),
                                                "testing_intent": entry.get("testing_intent", ""),
                                            })
                                        else:
                                            logging.warning(f"知识库中未找到entry_id: {entry_id}")
                                    if not matched_entries:
                                        logging.info(f"AST匹配未找到匹配项: {file_path}:{func_name}")
                                else:
                                    logging.info(f"AST匹配返回空结果: {file_path}:{func_name}")
                            except Exception as e:
                                logging.warning(f"AST 指纹匹配失败 {file_path}:{func_name}: {e}", exc_info=True)
                        
                        # 语义级匹配（向量相似度匹配）
                        semantic_matches = _semantic_match_test_cases(
                            kb_path, file_path, func_name, func_info
                        )
                        
                        # 根据LLM协同度调整匹配结果的比例
                        # llm_rate越高，语义匹配占比越高；llm_rate越低，方法匹配占比越高
                        method_weight = (100 - llm_rate) / 100.0  # 方法匹配权重
                        semantic_weight = llm_rate / 100.0  # 语义匹配权重
                        
                        # 计算每种匹配方式应该返回的数量
                        total_cases = 5  # 每个函数最多5个用例
                        method_count = max(1, int(total_cases * method_weight))
                        semantic_count = max(1, int(total_cases * semantic_weight))
                        
                        # 合并匹配结果（去重），优先保留方法匹配
                        seen_entry_ids = set()
                        matched_cases = []
                        
                        # 先添加方法匹配结果（优先级更高）
                        method_added = 0
                        for match in method_matches:
                            if method_added >= method_count:
                                break
                            entry_id = match.get("entry_id", "")
                            if entry_id and entry_id not in seen_entry_ids:
                                seen_entry_ids.add(entry_id)
                                matched_cases.append(match)
                                method_added += 1
                        
                        # 再添加语义匹配结果
                        semantic_added = 0
                        for match in semantic_matches:
                            if semantic_added >= semantic_count or len(matched_cases) >= total_cases:
                                break
                            entry_id = match.get("entry_id", "")
                            if entry_id and entry_id not in seen_entry_ids:
                                seen_entry_ids.add(entry_id)
                                matched_cases.append(match)
                                semantic_added += 1
                        
                        # 如果还有空位，继续填充
                        remaining = total_cases - len(matched_cases)
                        if remaining > 0:
                            all_matches = method_matches + semantic_matches
                            for match in all_matches:
                                if len(matched_cases) >= total_cases:
                                    break
                                entry_id = match.get("entry_id", "")
                                if entry_id and entry_id not in seen_entry_ids:
                                    seen_entry_ids.add(entry_id)
                                    matched_cases.append(match)
                        
                        logging.info(f"匹配结果: 方法匹配 {method_added} 个, 语义匹配 {semantic_added} 个, 总计 {len(matched_cases)} 个")
                        
                        # 转换为前端需要的格式
                        for match in matched_cases:
                            component_name = match.get("component_name", func_name)
                            summary = match.get("summary", "")
                            entry_id = match.get("entry_id", f"{file_path}:{func_name}")
                            
                            # 从知识库中获取完整的测试用例信息
                            entry = _find_entry_in_kb(kb_path, entry_id)
                            if not entry:
                                # 如果找不到entry，尝试使用match中的信息
                                entry = match
                            
                            # 提取完整的测试用例信息
                            if entry:
                                component_name = component_name or entry.get("component_name", func_name)
                                summary = summary or entry.get("summary", "") or entry.get("description", "")
                            
                            # 构建详情描述
                            detail_parts = []
                            if summary:
                                detail_parts.append(summary)
                            match_type = match.get("match_type", "方法匹配")
                            detail_parts.append(f"匹配方式: {match_type}")
                            if file_path:
                                detail_parts.append(f"文件: {file_path}")
                            
                            # 构建完整的测试用例对象，包含前置条件、测试步骤、预期结果
                            test_case = {
                                "id": entry_id,  # 前端期望的字段名
                                "title": component_name + " 测试用例",
                                "detail": " | ".join(detail_parts) if detail_parts else f"{func_name} 的测试用例",  # 前端期望的字段名
                                "case_id": entry_id,  # 保留原字段以兼容
                                "description": summary,  # 保留原字段以兼容
                                "file_path": file_path,
                                "function_name": func_name,
                                "match_type": match_type,
                                "risk_level": _extract_risk_level(match),
                                "scenarios": _extract_scenarios(match),
                                # 新增：完整的测试用例信息
                                "pre_conditions": entry.get("pre_conditions", []) if entry else [],
                                "test_steps": entry.get("test_steps", []) if entry else [],
                                "expected_result": entry.get("expected_result", "") if entry else "",
                                "expected_results": entry.get("expected_results", []) if entry else [],
                                "scenario_title": entry.get("scenario_title", "") if entry else "",
                                "category": entry.get("category", "functional") if entry else "functional",
                                "priority": entry.get("priority", "medium") if entry else "medium",
                                "testing_intent": entry.get("testing_intent", "") if entry else "",
                                "logic_labels": entry.get("logic_labels", []) if entry else [],
                            }
                            
                            test_cases.append(test_case)
                    except Exception as e:
                        logging.warning(f"匹配测试用例失败 {file_path}:{func_name}: {e}", exc_info=True)
        
        except Exception as e:
            logging.error(f"用例匹配失败: {e}", exc_info=True)
            return jsonify({'error': f'用例匹配失败: {str(e)}'}), 500
        
        logging.info(f"生成推荐用例完成: PR {pr_url}, 共 {len(test_cases)} 个用例")
        return jsonify({
            'test_cases': test_cases,
            'total': len(test_cases)
        })
        
    except Exception as e:
        logging.error(f"生成推荐用例失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


def _generate_test_cases_with_llm(file_path: str, func_name: str, func_info: dict, file_context: dict) -> list:
    """使用 LLM 为新增文件生成测试用例"""
    try:
        from openai import OpenAI
        from config.settings import settings
        
        # 提取函数代码
        changes = file_context.get("changes", [])
        added_lines = [c.get("content", "") for c in changes if c.get("type") == "add"]
        func_code = "\n".join(added_lines[:50])  # 最多50行
        
        # 构建 LLM 提示词
        prompt = f"""你是一位资深的测试工程师，需要为新增的函数生成测试用例。

文件路径: {file_path}
函数名: {func_name}
函数代码:
```python
{func_code}
```

请生成3-5个测试用例，包括：
1. 正常场景测试
2. 边界条件测试
3. 异常场景测试

请严格按照以下 JSON 格式输出（只输出 JSON，不要添加任何其他文字）：
{{
  "test_cases": [
    {{
      "title": "测试用例标题",
      "description": "测试用例描述（包括测试步骤和预期结果）",
      "scenario": "测试场景（正常/边界/异常）",
      "risk_level": "风险级别（高/中/低）"
    }}
  ]
}}"""
        
        client = OpenAI(
            base_url=getattr(settings, "OPENAI_BASE_URL", ""),
            api_key=getattr(settings, "OPENAI_API_KEY", ""),
        )
        response = client.chat.completions.create(
            model=getattr(settings, "OPENAI_MODEL", "gpt-4.1-nano-2025-04-14"),
            messages=[{"role": "user", "content": prompt}],
            temperature=settings.TEMPERATURE,
        )
        
        raw_output = response.choices[0].message.content if response.choices else ""
        
        # 解析 LLM 输出
        if raw_output:
            import re
            start_idx = raw_output.find('{')
            end_idx = raw_output.rfind('}')
            if start_idx >= 0 and end_idx > start_idx:
                json_str = raw_output[start_idx:end_idx+1]
                try:
                    result = json.loads(json_str)
                    llm_test_cases = result.get("test_cases", [])
                    # 转换为前端需要的格式
                    test_cases = []
                    for i, tc in enumerate(llm_test_cases):
                        case_id = f"{file_path}:{func_name}:llm_{i}"
                        description = tc.get("description", "")
                        
                        # 尝试从description中解析前置条件、测试步骤、预期结果
                        # 如果LLM返回的结构化数据中包含这些字段，直接使用
                        pre_conditions = tc.get("pre_conditions", [])
                        test_steps = tc.get("test_steps", [])
                        expected_results = tc.get("expected_results", [])
                        
                        # 如果没有结构化字段，尝试从description中提取
                        if not test_steps and description:
                            # 简单解析：假设description中包含步骤描述
                            # 这里可以进一步优化，使用更智能的解析逻辑
                            test_steps = [description] if description else []
                        
                        test_cases.append({
                            "id": case_id,  # 前端期望的字段名
                            "title": tc.get("title", f"{func_name} 测试用例"),
                            "detail": description + f" | 场景: {tc.get('scenario', '未知')} | 文件: {file_path}",  # 前端期望的字段名
                            "case_id": case_id,  # 保留原字段以兼容
                            "description": description,  # 保留原字段以兼容
                            "file_path": file_path,
                            "function_name": func_name,
                            "match_type": "LLM生成",
                            "risk_level": tc.get("risk_level", "中"),
                            "scenarios": [tc.get("scenario", "")],
                            # 新增：完整的测试用例信息
                            "pre_conditions": pre_conditions,
                            "test_steps": test_steps,
                            "expected_result": "; ".join(expected_results) if expected_results else description,
                            "expected_results": expected_results if expected_results else [description] if description else [],
                            "scenario_title": tc.get("scenario", ""),
                            "category": tc.get("category", "functional"),
                            "priority": tc.get("priority", "medium"),
                            "testing_intent": tc.get("testing_intent", description),
                            "logic_labels": tc.get("logic_labels", []),
                        })
                    return test_cases
                except json.JSONDecodeError:
                    logging.warning("解析 LLM 生成的测试用例失败")
        
        return []
    except Exception as e:
        logging.error(f"LLM 生成测试用例失败: {e}")
        return []


def _semantic_match_test_cases(kb_path: Path, file_path: str, func_name: str, func_info: dict) -> list:
    """语义级匹配测试用例（简化实现）"""
    try:
        # 读取知识库
        with open(kb_path, 'r', encoding='utf-8') as f:
            kb_data = json.load(f)
        
        entries = kb_data.get("entries", [])
        matches = []
        
        # 简单的语义匹配：基于函数名和文件路径相似度
        for entry in entries:
            entry_file = entry.get("file_path", "")
            entry_func = entry.get("component_name", "")
            
            # 检查文件路径和函数名是否匹配
            if func_name.lower() in entry_func.lower() or entry_func.lower() in func_name.lower():
                # 返回完整的entry信息，包括前置条件、测试步骤、预期结果等
                matches.append({
                    "entry_id": entry.get("entry_id", ""),
                    "component_name": entry.get("component_name", ""),
                    "summary": entry.get("summary", ""),
                    "match_type": "语义匹配",
                    "scenarios": entry.get("scenarios", []),
                    # 包含完整的测试用例信息
                    "pre_conditions": entry.get("pre_conditions", []),
                    "test_steps": entry.get("test_steps", []),
                    "expected_result": entry.get("expected_result", ""),
                    "expected_results": entry.get("expected_results", []),
                    "scenario_title": entry.get("scenario_title", ""),
                    "category": entry.get("category", "functional"),
                    "priority": entry.get("priority", "medium"),
                    "testing_intent": entry.get("testing_intent", ""),
                    "logic_labels": entry.get("logic_labels", []),
                })
        
        return matches[:3]  # 最多返回3个语义匹配结果
    except Exception as e:
        logging.error(f"语义匹配失败: {e}")
        return []


def _extract_risk_level(match: dict) -> str:
    """从匹配结果中提取风险级别"""
    logic_labels = match.get("logic_labels", [])
    if any("Security" in label or "Exception" in label for label in logic_labels):
        return "高"
    elif any("Performance" in label for label in logic_labels):
        return "中"
    return "低"


def _extract_scenarios(match: dict) -> list:
    """从匹配结果中提取测试场景"""
    scenarios = match.get("scenarios", [])
    if isinstance(scenarios, list):
        return [s.get("scenario", "") if isinstance(s, dict) else str(s) for s in scenarios[:3]]
    return []


def _find_entry_in_kb(kb_path: Path, entry_id: str) -> dict:
    """从知识库中查找指定的 entry"""
    try:
        with open(kb_path, 'r', encoding='utf-8') as f:
            kb_data = json.load(f)
        
        entries = kb_data.get("entries", [])
        for entry in entries:
            if entry.get("entry_id") == entry_id:
                return entry
        return {}
    except Exception as e:
        logging.error(f"查找知识库条目失败: {e}")
        return {}


# --- QA 反馈 API ---
@app.route('/api/qa/feedback', methods=['POST'])
def qa_feedback():
    """QA 用例反馈接口"""
    try:
        data = request.get_json() or {}
        case_id = data.get('case_id')
        vote = data.get('vote')  # 'agree' 或 'reject'
        
        if not case_id or not vote:
            return jsonify({'error': '参数不完整'}), 400
        
        logging.info(f"收到 QA 反馈: case_id={case_id}, vote={vote}")
        
        # TODO: 这里应该保存反馈并更新 LLM 权重
        # 目前只记录日志
        
        return jsonify({
            'message': '反馈已记录',
            'case_id': case_id,
            'vote': vote,
            'status': 'success'
        })
        
    except Exception as e:
        logging.error(f"保存 QA 反馈失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


# --- Pipeline 状态接口 ---
@app.route('/api/pipeline/status', methods=['GET', 'POST'])
def pipeline_status():
    """
    GET: /api/pipeline/status?pr_url=...
         返回指定 PR 的阶段状态（无则返回默认全部 pending）
    POST: body: {pr_url, stage_id, state, note} 或 {pr_url, stage_status:{stage:{state,note}}}
         更新单个或多个阶段状态
    """
    try:
        if request.method == 'GET':
            pr_url = request.args.get('pr_url', '').strip()
            if not pr_url:
                return jsonify({'error': 'pr_url 不能为空'}), 400
            status = load_pipeline_status(pr_url)
            return jsonify({'pr_url': pr_url, 'stages': status})

        data = request.get_json() or {}
        pr_url = (data.get('pr_url') or "").strip()
        if not pr_url:
            return jsonify({'error': 'pr_url 不能为空'}), 400

        stage_status = load_pipeline_status(pr_url)

        stage_id = data.get('stage_id')
        if stage_id:
            if stage_id not in PIPELINE_STAGE_IDS:
                return jsonify({'error': f'无效的阶段: {stage_id}'}), 400
            state = data.get('state', '').strip() or 'pending'
            note = data.get('note', '')
            if state not in PIPELINE_ALLOWED_STATES:
                return jsonify({'error': f'无效的状态: {state}'}), 400
            stage_status[stage_id] = {"state": state, "note": note}
        else:
            stages = data.get('stage_status', {})
            for sid, info in stages.items():
                if sid not in PIPELINE_STAGE_IDS:
                    continue
                state = info.get('state', 'pending')
                note = info.get('note', '')
                if state not in PIPELINE_ALLOWED_STATES:
                    continue
                stage_status[sid] = {"state": state, "note": note}

        save_pipeline_status(pr_url, stage_status)
        return jsonify({'pr_url': pr_url, 'stages': stage_status})
    except Exception as e:
        logging.error(f"pipeline 状态接口失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


# --- 仓库配置管理 API ---
@app.route('/api/config/repos', methods=['GET'])
def list_configured_repos():
    """获取已配置的仓库列表"""
    try:
        # 确保 settings 已导入
        if not USE_API_MODULE:
            from config.settings import settings
        else:
            try:
                from config.settings import settings
            except ImportError:
                return jsonify({'error': '无法加载配置模块'}), 500
        
        summary_dir = Path(settings.SUMMARY_OUTPUT_DIR)
        repos = []
        
        if summary_dir.exists():
            # 扫描摘要目录，找出所有摘要文件
            summary_files = list(summary_dir.rglob("*.summary.json"))
            
            # 按目录分组统计
            repo_groups = {}
            for summary_file in summary_files:
                # 获取相对路径
                rel_path = summary_file.relative_to(summary_dir)
                # 提取仓库标识（可以是目录名或文件名的一部分）
                parts = rel_path.parts
                if len(parts) > 0:
                    # 使用第一级目录作为仓库标识
                    repo_key = parts[0]
                    if repo_key not in repo_groups:
                        # 尝试从目录名推断仓库信息
                        repo_name = repo_key
                        # 如果目录名包含特殊字符，尝试清理
                        if '__' in repo_name:
                            # 处理类似 "owner__repo" 的格式
                            repo_name = repo_name.replace('__', '/')
                        
                        repo_groups[repo_key] = {
                            'name': repo_name,
                            'repo_url': '',  # 无法从文件路径推断URL，但保留字段
                            'summary_count': 0,
                            'output_dir': str(summary_dir),
                            'repo_key': repo_key,  # 保存原始key用于匹配
                        }
                    repo_groups[repo_key]['summary_count'] += 1
            
            logging.info(f"找到 {len(repo_groups)} 个已配置的仓库: {list(repo_groups.keys())}")
            
            # 转换为列表
            repos = list(repo_groups.values())
            
            # 如果有当前配置，标记它
            if current_repo_config:
                for repo in repos:
                    if repo.get('name') == current_repo_config.get('name'):
                        repo['is_current'] = True
        
        return jsonify(repos)
        
    except Exception as e:
        logging.error(f"获取仓库列表失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@app.route('/api/config/current', methods=['GET', 'POST'])
def current_repo_config_api():
    """获取或设置当前配置的仓库"""
    try:
        if request.method == 'POST':
            # 设置当前配置
            data = request.get_json() or {}
            if not data:
                return jsonify({'error': '请求数据为空'}), 400
            
            current_repo_config.clear()
            current_repo_config.update(data)
            
            repo_name = data.get('name') or data.get('repo_url') or data.get('summary_dir') or '未知仓库'
            logging.info(f"设置当前仓库配置: {repo_name}, 数据: {data}")
            
            return jsonify({
                'message': '配置已保存',
                'config': current_repo_config.copy(),
                'name': repo_name
            })
        else:
            # 获取当前配置
            return jsonify(current_repo_config)
    except Exception as e:
        logging.error(f"处理当前配置失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@app.route('/api/config/validate-summary-dir', methods=['POST'])
def validate_summary_dir():
    """验证摘要目录是否存在并返回信息"""
    try:
        logging.info("收到验证摘要目录请求")
        data = request.get_json() or {}
        summary_dir = data.get('summary_dir', '').strip()
        
        logging.info(f"验证目录: {summary_dir}")
        
        if not summary_dir:
            return jsonify({'error': '摘要目录路径不能为空'}), 400
        
        # 转换为绝对路径
        summary_path = Path(summary_dir)
        if not summary_path.is_absolute():
            # 如果是相对路径，相对于项目根目录
            project_root = Path(__file__).parent.parent
            summary_path = project_root / summary_path
        
        logging.info(f"解析后的绝对路径: {summary_path}")
        
        if not summary_path.exists():
            logging.warning(f"目录不存在: {summary_path}")
            return jsonify({'error': f'目录不存在: {summary_dir}'}), 404
        
        if not summary_path.is_dir():
            logging.warning(f"路径不是目录: {summary_path}")
            return jsonify({'error': f'路径不是目录: {summary_dir}'}), 400
        
        # 统计摘要文件数量
        summary_files = list(summary_path.rglob("*.summary.json"))
        summary_count = len(summary_files)
        
        # 提取目录名作为名称
        dir_name = summary_path.name
        
        logging.info(f"验证摘要目录成功: {summary_dir}, 找到 {summary_count} 个摘要文件")
        
        return jsonify({
            'valid': True,
            'summary_dir': str(summary_path),
            'name': dir_name,
            'summary_count': summary_count
        })
        
    except Exception as e:
        logging.error(f"验证摘要目录失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


# --- 主程序入口 ---
if __name__ == '__main__':
    # 配置日志记录
    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
                        handlers=[logging.StreamHandler()])  # 输出到控制台
    logger = logging.getLogger(__name__)

    # 初始化大模型客户端
    logger.info("正在初始化大模型...")
    try:
        initialize_openai_client()
        logger.info("大模型初始化完成")
    except Exception as e:
        logger.error(f"大模型初始化失败: {e}")
        logger.warning("将继续运行，但大模型功能可能不可用")

    # 注册 atexit 处理函数以关闭 ThreadPoolExecutor
    atexit.register(lambda: executor.shutdown(wait=True))
    logger.info("ThreadPoolExecutor shutdown hook registered.")

    # 启动 Flask 应用
    logger.info(f"启动 Flask 应用服务器...")
    logger.info(f"开发者界面: http://{SERVER_HOST}:{SERVER_PORT}/dev")
    logger.info(f"QA界面: http://{SERVER_HOST}:{SERVER_PORT}/qa")
    logger.info(f"可视化界面: http://{SERVER_HOST}:{SERVER_PORT}/vis")
    logger.info(f"管理界面: http://{SERVER_HOST}:{SERVER_PORT}/admin")
    app.run(host=SERVER_HOST, port=SERVER_PORT, debug=False)
