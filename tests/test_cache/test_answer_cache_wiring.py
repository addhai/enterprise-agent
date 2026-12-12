"""L2 答案缓存接线守门用例（S2 缓存层 · 出口层）。

证明缓存真的接在出口层上，而不是只有模块存在：
    REST /chat 与 WS 两条通道，同一问题第二次提问不再调用 LangGraph，
    直接返回缓存答案；拒答不入缓存（第二次仍走图）。

桩最外层依赖是「图」（LangGraph app）、「评估 tracker」与「落库函数」，
出口层的缓存判定、key 构造与短路逻辑真跑。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import src.api.dependencies as dependencies
import src.api.routes as api_routes
import src.websocket.routes as ws_routes
from langchain_core.documents import Document
from src.cache.answer_cache import get_answer_cache
from src.config import settings

_USER = {"user_id": "u1", "tenant_id": "default", "role": "admin"}


def _ok_result():
    """一条「成功且带引用」的图输出。"""
    return {
        "messages": [],
        "final_response": "1. 快门卡滞：进入维护菜单执行两次快门校正。",
        "needs_human": False,
        "suggest_human": False,
        "failed_attempts": 0,
        "intent": "technical",
        "quality_score": 0.9,
        "answer_path": "direct_synthesis",
        "retrieved_docs": [
            Document(
                page_content="快门卡滞：进入维护菜单执行两次快门校正",
                metadata={
                    "source": "fault_troubleshooting_manual.md",
                    "page": 5,
                    "access_level": "public",
                },
            )
        ],
    }


def _refusal_result():
    """一条拒答的图输出（模型自认资料未覆盖）。"""
    return {
        "messages": [],
        "final_response": "抱歉，我在资料中没有找到相关内容，无法据此给出可靠回答。",
        "needs_human": False,
        "suggest_human": False,
        "failed_attempts": 0,
        "intent": "technical",
        "quality_score": 0.2,
        "answer_path": "react_agent",
        "retrieved_docs": [
            Document(
                page_content="打印机卡纸处理",
                metadata={"source": "faq_full.md", "access_level": "public"},
            )
        ],
    }


class _FakeGraph:
    """LangGraph app 的桩：统计真实 invoke 次数。"""

    def __init__(self, result: dict):
        self._result = result
        self.invoke_count = 0

    def invoke(self, state, config=None):
        self.invoke_count += 1
        return dict(self._result)

    def get_state(self, config):
        # 无历史检查点：上下文指纹为 solo
        return SimpleNamespace(values={}, next=(), tasks=())


class _FakeTracker:
    def record_chat(self, **kwargs):
        pass

    def record_safety_event(self, *args, **kwargs):
        pass


class _FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, payload):
        self.sent.append(payload)


class _FakeSession:
    def __init__(self):
        self.conversation_history = []
        self.failed_attempts = 0
        self.suggest_human = False
        self.turn_count = 0


class _FakeSessionManager:
    def __init__(self):
        self.sessions = {}

    def get_session(self, session_id):
        return self.sessions.get(session_id)

    def create_session(self, session_id):
        session = _FakeSession()
        self.sessions[session_id] = session
        return session

    def update_mode(self, session_id, mode):
        pass

    def mark_workflow_start(self, session_id):
        pass

    def mark_workflow_end(self, session_id):
        pass


@pytest.fixture(autouse=True)
def _isolated_cache(monkeypatch):
    """开启缓存、清空槽位、桩掉外部副作用依赖。"""
    monkeypatch.setattr(settings, "answer_cache_enabled", True)
    monkeypatch.setattr(settings, "answer_cache_ttl_seconds", 3600)
    monkeypatch.setattr(settings, "answer_cache_max_entries", 16)
    monkeypatch.setattr("src.cache.answer_cache.current_kb_version", lambda: "kb-test")
    monkeypatch.setattr(
        "src.evaluation.tracker.get_evaluation_tracker", lambda: _FakeTracker()
    )
    monkeypatch.setattr("src.db.repositories.conversation_ensure", lambda *a, **k: None)
    monkeypatch.setattr("src.db.repositories.message_save", lambda *a, **k: None)
    get_answer_cache().clear()
    yield
    get_answer_cache().clear()


# ------------------------------------------------------------------ REST


async def test_rest_repeated_question_skips_graph(monkeypatch):
    """REST：同一问题第二次提问不再调用 LangGraph，直接返回缓存答案。"""
    graph = _FakeGraph(_ok_result())
    monkeypatch.setattr(api_routes, "get_workflow", lambda: graph)

    first = await api_routes.chat(
        api_routes.ChatRequest(message="F02 故障怎么处理"), current_user=_USER
    )
    second = await api_routes.chat(
        api_routes.ChatRequest(message="F02 故障怎么处理"), current_user=_USER
    )

    assert graph.invoke_count == 1
    assert second.reply == first.reply
    assert "快门卡滞" in second.reply


async def test_rest_refusal_is_not_cached(monkeypatch):
    """REST：拒答不入缓存，第二次提问仍走图。"""
    graph = _FakeGraph(_refusal_result())
    monkeypatch.setattr(api_routes, "get_workflow", lambda: graph)

    await api_routes.chat(
        api_routes.ChatRequest(message="打印机卡纸怎么办"), current_user=_USER
    )
    await api_routes.chat(
        api_routes.ChatRequest(message="打印机卡纸怎么办"), current_user=_USER
    )

    assert graph.invoke_count == 2


async def test_rest_cache_switch_off_keeps_graph_calls(monkeypatch):
    """REST：缓存开关关闭时每次都真跑图。"""
    graph = _FakeGraph(_ok_result())
    monkeypatch.setattr(api_routes, "get_workflow", lambda: graph)
    monkeypatch.setattr(settings, "answer_cache_enabled", False)

    await api_routes.chat(
        api_routes.ChatRequest(message="F02 故障怎么处理"), current_user=_USER
    )
    await api_routes.chat(
        api_routes.ChatRequest(message="F02 故障怎么处理"), current_user=_USER
    )

    assert graph.invoke_count == 2


# ------------------------------------------------------------------ WS


async def _run_ws(graph, session_id, message, session_mgr, monkeypatch):
    monkeypatch.setattr(dependencies, "get_workflow", lambda: graph)
    monkeypatch.setattr(ws_routes, "get_session_manager", lambda: session_mgr)
    websocket = _FakeWS()
    await ws_routes._handle_ai_chat(
        websocket,
        session_id,
        message,
        "u1",
        "default",
        "free",
        session_mgr,
    )
    return websocket


async def test_ws_repeated_question_skips_graph(monkeypatch):
    """WS：不同会话问同一问题，第二次不再调用 LangGraph。"""
    graph = _FakeGraph(_ok_result())
    session_mgr = _FakeSessionManager()
    session_mgr.create_session("s1")
    session_mgr.create_session("s2")

    await _run_ws(graph, "s1", "F02 故障怎么处理", session_mgr, monkeypatch)
    websocket = await _run_ws(graph, "s2", "F02 故障怎么处理", session_mgr, monkeypatch)

    assert graph.invoke_count == 1
    done_frames = [f for f in websocket.sent if isinstance(f, dict) and f.get("done")]
    assert done_frames, "缓存命中也必须推送 done 帧"
    assert done_frames[-1].get("citations"), "缓存命中必须带引用卡片"


async def test_ws_refusal_is_not_cached(monkeypatch):
    """WS：拒答不入缓存，第二次提问仍走图。"""
    graph = _FakeGraph(_refusal_result())
    session_mgr = _FakeSessionManager()
    session_mgr.create_session("s1")
    session_mgr.create_session("s2")

    await _run_ws(graph, "s1", "打印机卡纸怎么办", session_mgr, monkeypatch)
    await _run_ws(graph, "s2", "打印机卡纸怎么办", session_mgr, monkeypatch)

    assert graph.invoke_count == 2


async def test_ws_same_session_with_history_is_not_cached(monkeypatch):
    """WS：同一会话已有历史时上下文不同，不共享缓存槽位（仍走图）。"""
    graph = _FakeGraph(_ok_result())
    session_mgr = _FakeSessionManager()
    session = session_mgr.create_session("s1")
    session.conversation_history = [
        {"role": "user", "content": "F01 是什么意思"},
        {"role": "assistant", "content": "电池温度异常"},
    ]

    await _run_ws(graph, "s1", "F02 故障怎么处理", session_mgr, monkeypatch)

    assert graph.invoke_count == 1
    # 历史存在 → 指纹非 solo → 该轮不入缓存
    cache = get_answer_cache()
    assert cache.hits == 0
