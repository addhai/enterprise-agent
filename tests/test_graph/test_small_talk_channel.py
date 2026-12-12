"""非业务输入分流（2026-11-16 存量改动）守门用例。

背景：kb_call_mode=always 下寒暄与无效输入也会强制预检索并进 ReAct，
7B 在缺少可用资料时容易把工具调用 JSON 骨架当成正文输出。
rag_node 在检索前用零成本规则拦掉非业务输入，并在输出侧检测工具骨架泄露。

本文件为存量改动补锁：修复前（无该分流）必须跑红。
"""

from langchain_core.documents import Document
from langchain_core.messages import HumanMessage
from src.graph import nodes
from src.graph.nodes import rag_node

# 说明：私有 helper 通过模块属性访问（而不是 from-import），
# 这样在「修复前」的旧代码上每条用例各自跑红（AttributeError），
# 而不是整份文件收集期 ImportError。


def _state(content: str, **overrides) -> dict:
    base = {
        "messages": [HumanMessage(content=content)],
        "intent": None,
        "effective_max_turns": 5,
        "has_reflected": False,
        "tool_sourced": False,
        "retrieved_docs": [],
        "needs_human": False,
        "turn_count": 0,
        "final_response": "",
        "user_id": "u",
        "session_id": "",
        "tenant_id": "default",
        "user_access_levels": None,
        "user_roles": [],
        "user_plan": "free",
        "faq_match": None,
        "memory_context": "",
        "quality_score": None,
        "access_filtered": None,
        "injection_blocked": False,
        "injection_type": None,
        "failed_attempts": 0,
        "suggest_human": False,
        "awaiting_human": False,
        "human_handoff_context": None,
        "human_response": None,
        "human_agent_id": None,
        "human_handled": False,
    }
    base.update(overrides)
    return base


class _RecordingRetriever:
    """记录检索调用次数。"""

    def __init__(self, docs=None):
        self.docs = docs or []
        self.calls = []

    def search(self, query, **kwargs):
        self.calls.append({"query": query, **kwargs})
        return list(self.docs)


def _boom_agent_factory():
    class _BoomAgent:
        def __init__(self, *a, **k):
            raise AssertionError("非业务输入不得构建 ReAct Agent")

    return _BoomAgent


# ======================================================================
# 分流判定（纯函数）
# ======================================================================


def test_greeting_is_non_business():
    assert nodes._non_business_reply("你好")
    assert nodes._non_business_reply("您好")
    assert nodes._non_business_reply("谢谢")
    assert nodes._non_business_reply("再见")


def test_empty_and_digits_only_input_is_non_business():
    assert nodes._non_business_reply("")
    assert nodes._non_business_reply("123")


def test_real_technical_question_is_not_non_business():
    """带型号的真问题不能被当成寒暄拦掉。"""
    assert nodes._non_business_reply("你好，T100 怎么校准") is None
    assert nodes._non_business_reply("T90 报故障代码 F01 怎么处理") is None


def test_tool_call_leak_detection():
    assert nodes._looks_like_tool_call_leak('{"name":"set_alarm","arguments":{}}')
    assert nodes._looks_like_tool_call_leak('{"tool_calls": [{"id": "1"}]}')
    assert not nodes._looks_like_tool_call_leak("正常的中文答案，不含工具骨架。")


def test_fallback_answer_requires_high_similarity():
    low = Document(page_content="x" * 50, metadata={"vector_similarity": 0.1})
    assert nodes._fallback_answer_from_docs([low]) == ""

    high = Document(
        page_content="快门卡滞处理步骤的详细说明文本，" * 5,
        metadata={"vector_similarity": 0.8},
    )
    assert nodes._fallback_answer_from_docs([high])


# ======================================================================
# rag_node 分流行为
# ======================================================================


def test_greeting_input_short_circuits_without_retrieval(monkeypatch):
    """寒暄输入不进检索、不建 Agent，直接返回话术。"""
    monkeypatch.setattr("src.graph.nodes.CustomerServiceAgent", _boom_agent_factory())
    retriever = _RecordingRetriever()

    res = rag_node(_state("你好"), user_id="u", retriever=retriever)

    assert res["answer_path"] == "small_talk"
    assert res["retrieval_decided_by"] == "small_talk"
    assert res["retrieval_count"] == 0
    assert res["retrieved_docs"] == []
    assert res["final_response"]
    assert retriever.calls == []
