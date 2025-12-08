"""
Meta-RAG代码审查系统 - LangChain实现示例
展示核心模块的实现方式
"""

from typing import List, Dict, Any
from langchain.document_loaders import GitHubLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain.vectorstores import Chroma
from langchain.embeddings import OpenAIEmbeddings
from langchain.chains import LLMChain, RetrievalQA
from langchain.prompts import PromptTemplate
from langchain.output_parsers import PydanticOutputParser
from langchain.llms import OpenAI
from pydantic import BaseModel, Field
import ast
import networkx as nx


# ==================== 数据模型 ====================

class CodeReviewComment(BaseModel):
    """代码审查评论结构"""
    function_name: str = Field(description="函数名")
    file_path: str = Field(description="文件路径")
    issue_type: str = Field(description="问题类型: bug/improvement/security/performance")
    severity: str = Field(description="严重程度: high/medium/low")
    description: str = Field(description="问题描述")
    suggestion: str = Field(description="改进建议")
    code_snippet: str = Field(description="相关代码片段")


class TestSuggestion(BaseModel):
    """测试建议结构"""
    affected_feature: str = Field(description="受影响的功能")
    test_cases: List[str] = Field(description="测试用例列表")
    edge_cases: List[str] = Field(description="边界情况")
    priority: str = Field(description="优先级: high/medium/low")


# ==================== 1. 输入解析模块 ====================

class PRLoader:
    """PR/MR加载器"""
    
    def __init__(self, token: str = None):
        self.token = token
    
    def load_pr_diff(self, repo: str, pr_number: int) -> str:
        """加载PR的diff内容"""
        loader = GitHubLoader(
            repo=repo,
            path="",  # 需要根据实际情况调整
            access_token=self.token
        )
        # 这里简化，实际需要调用GitHub API获取diff
        return loader.load()


# ==================== 2. 代码变更解析模块 ====================

class ASTAnalyzer:
    """AST分析器 - 提取函数级变更"""
    
    def extract_functions(self, code: str) -> List[Dict[str, Any]]:
        """从代码中提取函数信息"""
        tree = ast.parse(code)
        functions = []
        
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                functions.append({
                    'name': node.name,
                    'line_start': node.lineno,
                    'line_end': node.end_lineno,
                    'code': ast.get_source_segment(code, node),
                    'calls': self._extract_calls(node)
                })
        
        return functions
    
    def _extract_calls(self, node: ast.FunctionDef) -> List[str]:
        """提取函数内的调用"""
        calls = []
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                if isinstance(child.func, ast.Name):
                    calls.append(child.func.id)
        return calls
    
    def generate_write_new_list(self, old_code: str, new_code: str) -> Dict[str, List[str]]:
        """生成Write List和New List"""
        old_functions = {f['name'] for f in self.extract_functions(old_code)}
        new_functions = {f['name'] for f in self.extract_functions(new_code)}
        
        write_list = list(old_functions & new_functions)  # 修改的函数
        new_list = list(new_functions - old_functions)    # 新增的函数
        
        return {
            'write_list': write_list,
            'new_list': new_list
        }


class CallGraphAnalyzer:
    """调用链分析器"""
    
    def __init__(self):
        self.graph = nx.DiGraph()
    
    def build_call_graph(self, functions: List[Dict[str, Any]]):
        """构建函数调用图"""
        for func in functions:
            self.graph.add_node(func['name'])
            for call in func['calls']:
                if self.graph.has_node(call):
                    self.graph.add_edge(func['name'], call)
    
    def generate_read_list(self, write_list: List[str], new_list: List[str]) -> List[str]:
        """从Write/New List生成Read List（被调用的函数）"""
        read_list = set()
        start_nodes = set(write_list + new_list)
        
        # BFS遍历找出所有被调用的函数
        for node in start_nodes:
            if self.graph.has_node(node):
                # 找出所有可达节点（被调用的函数）
                descendants = nx.descendants(self.graph, node)
                read_list.update(descendants)
        
        return list(read_list)


# ==================== 3. 向量库模块 ====================

class VectorStoreManager:
    """向量库管理器"""
    
    def __init__(self, persist_directory: str = "./chroma_db"):
        self.embeddings = OpenAIEmbeddings()
        self.vectorstore = None
        self.persist_directory = persist_directory
    
    def initialize_store(self, documents: List[Any]):
        """初始化向量库"""
        # 分割文档
        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000,
            chunk_overlap=200
        )
        splits = text_splitter.split_documents(documents)
        
        # 创建向量库
        self.vectorstore = Chroma.from_documents(
            documents=splits,
            embedding=self.embeddings,
            persist_directory=self.persist_directory
        )
    
    def retrieve_function_summaries(self, function_names: List[str]) -> List[Any]:
        """检索函数摘要"""
        # 使用元数据过滤检索相关函数
        retriever = self.vectorstore.as_retriever(
            search_kwargs={
                "filter": {"function_name": {"$in": function_names}},
                "k": 10
            }
        )
        return retriever.get_relevant_documents(" ".join(function_names))


# ==================== 4. Meta-RAG检索模块 ====================

class MetaRAGRetriever:
    """Meta-RAG检索器"""
    
    def __init__(self, vectorstore_manager: VectorStoreManager):
        self.vectorstore = vectorstore_manager.vectorstore
    
    def retrieve_context(self, read_list: List[str], write_list: List[str], 
                        new_list: List[str]) -> str:
        """检索并拼接上下文"""
        all_functions = read_list + write_list + new_list
        
        # 检索相关函数摘要
        retriever = self.vectorstore.as_retriever(search_kwargs={"k": 20})
        docs = retriever.get_relevant_documents(" ".join(all_functions))
        
        # 拼接上下文
        context = "\n\n".join([doc.page_content for doc in docs])
        return context


# ==================== 5. LLM推理模块 ====================

class DeveloperChain:
    """开发者视角分析链"""
    
    def __init__(self, llm):
        self.llm = llm
        self.output_parser = PydanticOutputParser(pydantic_object=CodeReviewComment)
        
        prompt_template = """作为资深代码审查者，分析以下代码变更：

代码变更上下文：
{context}

变更的函数列表：
- Write List (修改): {write_list}
- New List (新增): {new_list}

请从开发者视角分析代码问题，包括：
1. 潜在的bug
2. 代码质量和最佳实践
3. 性能问题
4. 安全问题

{format_instructions}

分析结果："""
        
        self.prompt = PromptTemplate(
            template=prompt_template,
            input_variables=["context", "write_list", "new_list"],
            partial_variables={"format_instructions": self.output_parser.get_format_instructions()}
        )
        
        self.chain = LLMChain(llm=self.llm, prompt=self.prompt)
    
    def analyze(self, context: str, write_list: List[str], new_list: List[str]) -> CodeReviewComment:
        """执行分析"""
        result = self.chain.run(
            context=context,
            write_list=", ".join(write_list),
            new_list=", ".join(new_list)
        )
        return self.output_parser.parse(result)


class TesterChain:
    """测试者视角分析链"""
    
    def __init__(self, llm):
        self.llm = llm
        self.output_parser = PydanticOutputParser(pydantic_object=TestSuggestion)
        
        prompt_template = """作为资深测试工程师，分析以下代码变更的功能影响：

代码变更上下文：
{context}

变更的函数列表：
- Write List (修改): {write_list}
- New List (新增): {new_list}

请从测试者视角分析：
1. 受影响的功能模块
2. 需要添加的测试用例
3. 边界情况和异常场景
4. 回归测试建议

{format_instructions}

分析结果："""
        
        self.prompt = PromptTemplate(
            template=prompt_template,
            input_variables=["context", "write_list", "new_list"],
            partial_variables={"format_instructions": self.output_parser.get_format_instructions()}
        )
        
        self.chain = LLMChain(llm=self.llm, prompt=self.prompt)
    
    def analyze(self, context: str, write_list: List[str], new_list: List[str]) -> TestSuggestion:
        """执行分析"""
        result = self.chain.run(
            context=context,
            write_list=", ".join(write_list),
            new_list=", ".join(new_list)
        )
        return self.output_parser.parse(result)


# ==================== 6. 主流程 ====================

class CodeReviewSystem:
    """代码审查系统主类"""
    
    def __init__(self):
        self.pr_loader = PRLoader()
        self.ast_analyzer = ASTAnalyzer()
        self.call_graph = CallGraphAnalyzer()
        self.vectorstore_manager = VectorStoreManager()
        self.retriever = MetaRAGRetriever(self.vectorstore_manager)
        
        # 初始化LLM（实际使用时需要配置API key）
        llm = OpenAI(temperature=0)
        self.developer_chain = DeveloperChain(llm)
        self.tester_chain = TesterChain(llm)
    
    def review_pr(self, repo: str, pr_number: int):
        """审查PR的主流程"""
        # 1. 加载PR diff
        diff = self.pr_loader.load_pr_diff(repo, pr_number)
        
        # 2. 解析代码变更
        old_code, new_code = self._parse_diff(diff)
        old_functions = self.ast_analyzer.extract_functions(old_code)
        new_functions = self.ast_analyzer.extract_functions(new_code)
        
        # 3. 生成Write/New List
        change_lists = self.ast_analyzer.generate_write_new_list(old_code, new_code)
        
        # 4. 构建调用图并生成Read List
        self.call_graph.build_call_graph(new_functions)
        read_list = self.call_graph.generate_read_list(
            change_lists['write_list'],
            change_lists['new_list']
        )
        
        # 5. Meta-RAG检索上下文
        context = self.retriever.retrieve_context(
            read_list,
            change_lists['write_list'],
            change_lists['new_list']
        )
        
        # 6. 并行执行双链分析
        import asyncio
        
        async def run_analysis():
            # 这里简化，实际应该使用异步LLM调用
            developer_result = self.developer_chain.analyze(
                context,
                change_lists['write_list'],
                change_lists['new_list']
            )
            tester_result = self.tester_chain.analyze(
                context,
                change_lists['write_list'],
                change_lists['new_list']
            )
            return developer_result, tester_result
        
        developer_comment, test_suggestion = asyncio.run(run_analysis())
        
        # 7. 返回结果
        return {
            'developer_comment': developer_comment,
            'test_suggestion': test_suggestion
        }
    
    def _parse_diff(self, diff: str) -> tuple:
        """解析diff获取旧代码和新代码"""
        # 简化实现，实际需要更复杂的diff解析
        return "", ""


# ==================== 使用示例 ====================

if __name__ == "__main__":
    system = CodeReviewSystem()
    
    # 审查PR
    result = system.review_pr("owner/repo", 123)
    
    print("开发者评论:", result['developer_comment'])
    print("测试建议:", result['test_suggestion'])


