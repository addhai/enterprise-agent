"""S4 观测层守门用例 —— answer_path 与 LLM 调用指标

桩位选择（守门铁律一）
----------------------
被测对象是埋点逻辑，位于 ``CancellableChatOpenAI._generate`` / ``_stream`` /
``_astream`` 与 ``src/graph/observe.py`` 的图出口包装。

因此桩只能打在**最外层 HTTP**：本文件起一个本地 ``http.server`` 兼容桩，
只通过 ``settings.openai_api_base`` 指向它，真实 HTTP 往返，
langchain → openai SDK → httpx 全链路真跑。

刻意**不**桩 ``_get_intent_llm`` 或 ``make_chat_model``：那样 fake LLM
不会经过 ``_generate``，埋点根本不会触发，用例会退化成「永远绿」的假守门
（正是铁律二要防的情况）。

断言口径（守门铁律三）
----------------------
断言只用指标增量与契约常量，不读 .env / settings 决定的值。
"""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, TypedDict

import httpx
import pytest
from langchain_core.documents import Document
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph
from langgraph.types import interrupt
from src.agent.cancellable_llm import CancellableChatOpenAI, make_chat_model
from src.api.metrics import (
    ANSWER_PATHS,
    LLM_CALL_KINDS,
    LLM_DURATION_BUCKETS,
    record_answer_path,
    record_llm_call,
    render_metrics,
    reset_metrics,
)
from src.config import settings
from src.graph.observe import observe_workflow

# ---- 本地 OpenAI 兼容桩（真实 HTTP，零外网）----

_STUB: dict[str, Any] = {
    "status": 200,
    "reply": "依据资料，答案是 42。",
    "requests": 0,
}


class _StubHandler(BaseHTTPRequestHandler):
    """最小 OpenAI /chat/completions 兼容响应"""

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 接口名
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        _STUB["requests"] += 1

        status = _STUB["status"]
        if status != 200:
            data = json.dumps({"error": {"message": "stub failure"}}).encode()
            self.send_response(status)
        else:
            body = {
                "id": "stub",
                "object": "chat.completion",
                "created": 0,
                "model": "qwen2.5:7b",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": _STUB["reply"]},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                },
            }
            data = json.dumps(body).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # 静音 stub 访问日志
        pass


@pytest.fixture(autouse=True)
def _clean_metrics():
    """每个用例前后清空指标，保证断言只看到本用例的增量"""
    reset_metrics()
    yield
    reset_metrics()


@pytest.fixture
def stub_llm(monkeypatch):
    """起本地 HTTP 桩并把 settings 指向它；每个用例前重置指标与全局 LLM 单例"""
    import src.graph.nodes as nodes

    server = HTTPServer(("127.0.0.1", 0), _StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}/v1"

    _STUB["status"] = 200
    _STUB["reply"] = "依据资料，答案是 42。"
    _STUB["requests"] = 0

    monkeypatch.setattr(settings, "openai_api_base", base_url)
    monkeypatch.setattr(settings, "openai_api_key", "stub-key")
    # _get_intent_llm / _get_clarify_llm 是全局单例，必须置空才会按新 base_url 重建
    monkeypatch.setattr(nodes, "_intent_llm", None, raising=False)
    monkeypatch.setattr(nodes, "_clarify_llm", None, raising=False)

    reset_metrics()
    yield base_url
    server.shutdown()
    server.server_close()
    reset_metrics()


def _stub_model(**kwargs):
    """按 fixture 注入的 stub base_url 构造模型

    make_chat_model 只补 timeout，不补凭证（见 cancellable_llm.py:make_chat_model），
    所以 api_key / base_url 必须显式传。
    """
    kwargs.setdefault("model", "qwen2.5:7b")
    kwargs.setdefault("api_key", settings.openai_api_key)
    kwargs.setdefault("base_url", settings.openai_api_base)
    return make_chat_model(**kwargs)


def _counts(metric: str) -> dict[str, int]:
    """从渲染结果里取出某个 counter 的 {标签串: 值}"""
    out: dict[str, int] = {}
    for line in render_metrics().splitlines():
        if line.startswith(metric + "{"):
            labels = line[line.index("{") + 1 : line.index("}")]
            out[labels] = int(line.rsplit(" ", 1)[1])
    return out


def _bucket(metric: str, labels: str, le: str) -> int:
    """取出某个 histogram bucket 的值"""
    prefix = f'{metric}_bucket{{{labels},le="{le}"}}'
    for line in render_metrics().splitlines():
        if line.startswith(prefix):
            return int(line.rsplit(" ", 1)[1])
    return -1


class _SynthState(TypedDict, total=False):
    content: str
    answer_path: str
    final_response: str


# =====================================================================
# 一、验收核心：一次 direct_synthesis 问答的增量恰为 1
# =====================================================================


class TestAcceptanceCore:
    def test_direct_synthesis_counts_one_llm_call_and_one_answer_path(self, stub_llm):
        """验收核心：一次 direct_synthesis 问答，LLM 增量恰为 1、answer_path 恰为 1

        真跑 nodes._direct_synthesize_with_docs（nodes.py:1459），
        该函数内部在 nodes.py:1511 调 _get_intent_llm().invoke，
        真实经过 CancellableChatOpenAI._generate 埋点。
        """
        import src.graph.nodes as nodes

        docs = [
            Document(
                page_content="设备手册：F02 故障码表示快门卡滞。",
                metadata={"source": "manual.pdf", "page": 3},
            )
        ]

        def synth_node(state):
            result, reason = nodes._direct_synthesize_with_docs(
                state["content"], [], docs, "always", "always", 1
            )
            assert reason == "", f"直答应成功，实际 reason={reason}"
            assert result is not None
            return result

        g = StateGraph(dict)
        g.add_node("synth", synth_node)
        g.set_entry_point("synth")
        g.add_edge("synth", END)
        app = observe_workflow(g.compile(checkpointer=MemorySaver()))

        app.invoke(
            {"content": "F02 是什么故障"},
            config={"configurable": {"thread_id": "t-accept"}},
        )

        assert _counts("agent_llm_calls_total") == {'kind="direct_synthesis"': 1}
        assert _counts("agent_answer_path_total")['path="direct_synthesis"'] == 1
        # 真实走了 HTTP，且只有一次 LLM 生成
        assert _STUB["requests"] == 1


# =====================================================================
# 二、契约 C2：5 个 answer_path 标签值全部可被 Prometheus 查询到
# =====================================================================


class TestAnswerPathContract:
    def test_all_five_answer_path_labels_are_queryable(self):
        """契约 C2 的 5 个值必须全部出现在导出文本里，即使尚未发生"""
        assert len(ANSWER_PATHS) == 5
        text = render_metrics()
        for p in ANSWER_PATHS:
            assert f'agent_answer_path_total{{path="{p}"}}' in text, (
                f"answer_path 标签 {p} 不可查询"
            )

    def test_answer_path_matches_c2_enum(self):
        """枚举内容必须严格等于契约 C2 的 5 个值，不得增减"""
        assert set(ANSWER_PATHS) == {
            "direct_synthesis",
            "react_agent",
            "topic_guard",
            "small_talk",
            "direct_no_retrieval",
        }

    def test_illegal_answer_path_is_dropped(self):
        """契约 C2 之外的值不得进入指标（防止标签污染）

        注意：answer_path 有预注册，5 个契约值恒为 0 存在于导出文本中，
        所以「无计数」的口径是「全部为 0」而非「key 不存在」。
        """
        assert record_answer_path("not_a_real_path") is None
        assert record_answer_path(None) is None
        assert record_answer_path("") is None
        counts = _counts("agent_answer_path_total")
        assert all(v == 0 for v in counts.values()), f"非法值不得计数：{counts}"
        assert "not_a_real_path" not in render_metrics()

    def test_interrupted_graph_is_not_counted(self):
        """HITL 陷阱：interrupt() 暂停时返回 dict 同时含 answer_path 与 __interrupt__

        实测 keys after interrupt: ['answer_path', '__interrupt__']。
        若只判 answer_path，一次转人工会计 2 次（暂停 + resume）。
        """

        def n1(state):
            return {"answer_path": "react_agent"}

        def n2(state):
            interrupt({"q": "需要人工确认"})
            return {}

        g = StateGraph(dict)
        g.add_node("n1", n1)
        g.add_node("n2", n2)
        g.set_entry_point("n1")
        g.add_edge("n1", "n2")
        g.add_edge("n2", END)
        app = observe_workflow(g.compile(checkpointer=MemorySaver()))

        result = app.invoke({}, config={"configurable": {"thread_id": "t-hitl"}})
        assert "__interrupt__" in result
        assert result.get("answer_path") == "react_agent"
        # 暂停态不计数
        assert _counts("agent_answer_path_total")['path="react_agent"'] == 0

    def test_missing_answer_path_is_not_counted(self):
        """未设置 answer_path 的图调用不得产生任何计数"""
        g = StateGraph(dict)
        g.add_node("n1", lambda s: {"final_response": "ok"})
        g.set_entry_point("n1")
        g.add_edge("n1", END)
        app = observe_workflow(g.compile(checkpointer=MemorySaver()))
        app.invoke({}, config={"configurable": {"thread_id": "t-none"}})
        counts = _counts("agent_answer_path_total")
        assert all(v == 0 for v in counts.values()), (
            f"未设 answer_path 不得计数：{counts}"
        )


# =====================================================================
# 三、LLM 调用计数语义
# =====================================================================


class TestLlmCallSemantics:
    def test_failed_llm_call_is_still_counted(self, stub_llm):
        """失败调用同样消耗真实 CPU 时间，必须计入（finally 语义）

        openai SDK 默认重试 2 次，HTTP 请求数会多于 1，
        但 _generate 只被调用一次，所以计数必须恰为 1。
        """
        _STUB["status"] = 500
        llm = _stub_model(max_retries=0)
        with pytest.raises(Exception):
            llm.invoke("hi")
        assert _counts("agent_llm_calls_total") == {'kind="other"': 1}

    def test_cancelled_call_is_not_counted(self, stub_llm, monkeypatch):
        """取消信号在发请求前拦下的调用没有真实耗时，不得计入分布"""
        import src.agent.cancellable_llm as cl

        def boom():
            raise RuntimeError("cancelled")

        monkeypatch.setattr(cl, "check_cancelled", boom)
        llm = _stub_model()
        with pytest.raises(RuntimeError, match="cancelled"):
            llm.invoke("hi")
        assert _counts("agent_llm_calls_total") == {}
        assert _STUB["requests"] == 0

    def test_stream_entry_is_counted(self):
        """ChatOpenAI._stream 是它自己实现的，会绕过 _generate，必须单独守住

        防「将来引入流式后指标静默漏掉一半」。
        """
        sse = (
            'data: {"id":"x","object":"chat.completion.chunk","created":0,"model":"q",'
            '"choices":[{"index":0,"delta":{"role":"assistant","content":"hi"},'
            '"finish_reason":null}]}\n\n'
            "data: [DONE]\n\n"
        )

        def handler(request):
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=sse.encode(),
            )

        m = CancellableChatOpenAI(
            model="q",
            api_key="k",
            base_url="http://stub.local/v1",
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        reset_metrics()
        chunks = list(m.stream("hi"))
        assert len(chunks) >= 1
        assert _counts("agent_llm_calls_total") == {'kind="other"': 1}

    def test_astream_entry_is_counted(self):
        """异步流式入口同样必须守住"""
        sse = (
            'data: {"id":"x","object":"chat.completion.chunk","created":0,"model":"q",'
            '"choices":[{"index":0,"delta":{"role":"assistant","content":"hi"},'
            '"finish_reason":null}]}\n\n'
            "data: [DONE]\n\n"
        )

        def handler(request):
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=sse.encode(),
            )

        m = CancellableChatOpenAI(
            model="q",
            api_key="k",
            base_url="http://stub.local/v1",
            http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        reset_metrics()

        async def run():
            return [c async for c in m.astream("hi")]

        chunks = asyncio.run(run())
        assert len(chunks) >= 1
        assert _counts("agent_llm_calls_total") == {'kind="other"': 1}


# =====================================================================
# 四、kind 分类：真跑图节点验证分类正确
# =====================================================================


class TestKindClassification:
    def test_router_node_classified_as_intent(self, stub_llm):
        """真跑 router_node 的 LLM 兜底分支（nodes.py:845），必须分类为 intent

        句子选择依据：本机实测「发票怎么开具」llm=1，
        而「F02 是什么故障」与保修句已被 S1 工业规则截住（llm=0）。
        """
        import src.graph.nodes as nodes

        nodes.router_node({"messages": [HumanMessage(content="发票怎么开具")]})
        assert _counts("agent_llm_calls_total") == {'kind="intent"': 1}

    def test_reflect_node_classified_as_reflect(self, stub_llm):
        """真跑 reflect_node（nodes.py:2397），必须分类为 reflect

        触发条件（nodes.py:2357-2375）：intent=technical、未反射过、
        非工具来源、非 direct_synthesis、final_response 非空。
        """
        import src.graph.nodes as nodes

        nodes.reflect_node(
            {
                "intent": "technical",
                "has_reflected": False,
                "tool_sourced": False,
                "answer_path": "react_agent",
                "final_response": "这是一条待审核的客服回复。",
            }
        )
        assert _counts("agent_llm_calls_total") == {'kind="reflect"': 1}

    def test_direct_synthesis_classified_correctly(self, stub_llm):
        """同一 _get_intent_llm 实例三种语义必须靠调用栈区分，不能按实例判"""
        import src.graph.nodes as nodes

        docs = [Document(page_content="资料内容", metadata={"source": "a.pdf"})]
        nodes._direct_synthesize_with_docs("问题", [], docs, "always", "always", 1)
        assert _counts("agent_llm_calls_total") == {'kind="direct_synthesis"': 1}

    def test_explicit_kind_overrides_stack(self, stub_llm):
        """显式通道优先级高于调用栈推断（留给后续会话在 nodes.py 内精确标注）"""
        from src.api.llm_metrics import llm_call_kind

        llm = _stub_model()
        with llm_call_kind("react_turn"):
            llm.invoke("hi")
        assert _counts("agent_llm_calls_total") == {'kind="react_turn"': 1}


# =====================================================================
# 五、高基数防护与零成本
# =====================================================================


class TestGuardrails:
    def test_unknown_kind_folds_into_other(self):
        """白名单外的 kind 必须折叠为 other，禁止把函数名/文件名灌进标签"""
        assert record_llm_call("some_random_function_name", 1.0) == "other"
        assert _counts("agent_llm_calls_total") == {'kind="other"': 1}

    def test_kind_whitelist_is_bounded(self):
        """kind 枚举必须有界，防止高基数"""
        assert len(LLM_CALL_KINDS) <= 16
        assert "other" in LLM_CALL_KINDS

    def test_recording_triggers_no_http(self, stub_llm):
        """红线：指标采集不得触发任何 LLM / embedding 调用"""
        before = _STUB["requests"]
        record_llm_call("intent", 1.0)
        record_answer_path("react_agent")
        render_metrics()
        assert _STUB["requests"] == before

    def test_llm_duration_uses_llm_sized_buckets(self):
        """红线：130~140s 的单次生成必须落进有效桶，不能全塌进 +Inf

        默认 DEFAULT_BUCKETS 上限仅 10s，套用会让 histogram_quantile 完全失真。
        """
        record_llm_call("direct_synthesis", 135.0)
        assert (
            _bucket(
                "agent_llm_call_duration_seconds", 'kind="direct_synthesis"', "120.0"
            )
            == 0
        )
        assert (
            _bucket(
                "agent_llm_call_duration_seconds", 'kind="direct_synthesis"', "150.0"
            )
            == 1
        )
        assert LLM_DURATION_BUCKETS[-1] >= 300.0

    def test_default_buckets_not_polluted(self):
        """LLM 指标不得改动既有 DEFAULT_BUCKETS（http/rag 面板依赖它）"""
        from src.api.metrics import DEFAULT_BUCKETS

        assert DEFAULT_BUCKETS[-1] == 10.0
        record_llm_call("intent", 135.0)
        text = render_metrics()
        # LLM 指标不应出现 0.005 这类默认桶
        leak = 'agent_llm_call_duration_seconds_bucket{kind="intent",le="0.005"}'
        assert leak not in text


# =====================================================================
# 六、两个 compile 出口都必须包（缺一即漏流量）
# =====================================================================


class TestBothCompileExits:
    def test_create_workflow_is_observed(self):
        """src/graph/workflow.py:148 的 compile 出口"""
        from src.graph.workflow import create_workflow

        app = create_workflow()
        assert getattr(app, "_answer_path_observed", False) is True

    def test_create_workflow_from_definition_is_observed(self):
        """src/graph/workflow_loader.py:270 的 compile 出口

        经 create_workflow_from_id 被 src/api/evaluation.py:242 使用，
        只包前者会让评测链路整条漏采。
        """
        from src.graph.workflow_dag import get_default_workflow
        from src.graph.workflow_loader import create_workflow_from_definition

        app = create_workflow_from_definition(get_default_workflow())
        assert getattr(app, "_answer_path_observed", False) is True

    def test_observe_preserves_graph_type(self):
        """打补丁不得破坏 isinstance(workflow, CompiledStateGraph) 与 Runnable 组合"""
        g = StateGraph(dict)
        g.add_node("n1", lambda s: {})
        g.set_entry_point("n1")
        g.add_edge("n1", END)
        raw = g.compile(checkpointer=MemorySaver())
        app = observe_workflow(raw)
        assert type(app) is type(raw)
        assert hasattr(app, "get_state")
