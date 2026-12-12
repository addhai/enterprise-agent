"""S1 编排层守门用例：工业域意图规则前置，意图分类不再依赖 LLM。

背景：旧实现的 router_node 对每条工业问句都要调一次 LLM 做 faq/technical/human
三分类（只回一个词，仍是一次完整生成调用）。离线探针实测金标 50 题
（.smoke_tmp/probe_router_llm_share.py）：50/50 全部走 LLM 分类、规则命中 0 题。
S1 用零成本规则前置覆盖工业问法，LLM 只留长尾兜底。

守门铁律对齐：
  1. 只桩最外层依赖（模型客户端 _get_intent_llm），router_node 本体真跑一遍；
  2. 锁定新行为的用例在修复前跑红（取证见 docs/journal/2026-12-13-S1-交接单.md）；
  3. 断言里不出现配置决定的值：轮数上限一律与 settings 属性对比，不写死数字。
"""

import logging

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from src.config import settings
from src.graph.cancellation import WorkflowCancelled
from src.graph.nodes import router_node


def _state(content: str) -> dict:
    """router_node 只需要 messages，最小状态即可。"""
    return {"messages": [HumanMessage(content=content)]}


class _CountingLLM:
    """桩掉最外层模型客户端：记录调用次数与入参，返回预置分类词。"""

    def __init__(self, resp: str = "technical"):
        self.resp = resp
        self.calls: list[str] = []

    def invoke(self, prompt):
        self.calls.append(prompt)
        return AIMessage(content=self.resp)


@pytest.fixture
def intent_llm(monkeypatch):
    """装上计数用的假意图分类模型。"""
    llm = _CountingLLM()
    monkeypatch.setattr("src.graph.nodes._get_intent_llm", lambda: llm)
    return llm


# ======================================================================
# 新行为守门：工业问句不再触发 LLM 意图分类
# ======================================================================


@pytest.mark.parametrize(
    "query",
    [
        "T90 报故障代码 F01 是什么问题？该怎么处理？",
        "快门卡滞怎么处理",
        "T100 做黑体校准，第一步仪器镜头距黑体腔口大约多远？",
        "T90 热像仪的探测器分辨率和像元间距分别是多少？",
        "设备保修期是多久",
        "打印机卡纸了怎么办",
        "机器报 E-2071 错误码",
        "快门模组累计动作多少次后建议更换",
        "夜间模式能调亮度吗",
        "T90 现场快速零点校正怎么做",
        "环境温度低于零下 20 摄氏度时使用 T90，开机前有什么强制要求？",
    ],
)
def test_industrial_query_skips_llm_classification(intent_llm, query):
    """工业问句必须零 LLM 分类调用，直接判 technical。"""
    res = router_node(_state(query))

    assert intent_llm.calls == [], f"工业问句不应触发 LLM 分类：{query}"
    assert res["intent"] == "technical"
    assert res["effective_max_turns"] == settings.max_turns_technical


def test_fault_code_only_query_skips_llm_classification(intent_llm):
    """只有故障码形态（F02/E-2071）也要判 technical，不进 LLM。"""
    res = router_node(_state("F02"))

    assert intent_llm.calls == []
    assert res["intent"] == "technical"


def test_lowercase_model_code_skips_llm_classification(intent_llm):
    """型号小写写法（t90）同样命中，不依赖大小写。"""
    res = router_node(_state("t90 怎么校准"))

    assert intent_llm.calls == []
    assert res["intent"] == "technical"


# ======================================================================
# 不变量守门：既有分支行为必须一字不变
# ======================================================================


def test_greeting_still_routes_to_faq(intent_llm):
    """问候语仍走 faq 分支。"""
    res = router_node(_state("你好"))

    assert res["intent"] == "faq"
    assert res["effective_max_turns"] == settings.max_turns_faq
    assert intent_llm.calls == []


def test_english_saas_question_still_routes_to_faq(intent_llm):
    """英文 SaaS 问句仍走 faq 分支（Industrial 规则不得抢优先级）。"""
    res = router_node(_state("how much for the api key"))

    assert res["intent"] == "faq"
    assert intent_llm.calls == []


def test_force_human_keyword_still_routes_to_human(intent_llm):
    """转人工/投诉类关键词仍强制转人工。"""
    res = router_node(_state("我要投诉"))

    assert res["intent"] == "human"
    assert intent_llm.calls == []


def test_english_handoff_regex_still_routes_to_human(intent_llm):
    """英文转人工正则分支不受影响。"""
    res = router_node(_state("please speak to a human agent"))

    assert res["intent"] == "human"
    assert intent_llm.calls == []


def test_negative_emotion_still_escalates(intent_llm):
    """情绪激动仍强制转人工并带 escalation_reason。"""
    res = router_node(_state("这设备太差劲，气死我了"))

    assert res["intent"] == "human"
    assert res.get("escalation_reason")
    assert intent_llm.calls == []


# ======================================================================
# LLM 兜底路径：长尾问法仍走 LLM，既有语义一字不变
# ======================================================================


def test_long_tail_query_falls_back_to_llm(intent_llm):
    """规则未命中的长尾问法仍调 LLM 分类。"""
    res = router_node(_state("你们这产品到底行不行啊"))

    assert len(intent_llm.calls) == 1
    assert res["intent"] == "technical"


def test_llm_human_label_still_maps_to_technical(monkeypatch):
    """LLM 判 human 时仍改走 technical（RAG 失败再触发转人工）。"""
    llm = _CountingLLM("human")
    monkeypatch.setattr("src.graph.nodes._get_intent_llm", lambda: llm)

    res = router_node(_state("你们这产品到底行不行啊"))

    assert len(llm.calls) == 1
    assert res["intent"] == "technical"


def test_llm_failure_falls_back_to_technical(monkeypatch):
    """LLM 异常时仍降级为 technical。"""

    class _BoomLLM:
        def invoke(self, prompt):
            raise RuntimeError("boom")

    monkeypatch.setattr("src.graph.nodes._get_intent_llm", lambda: _BoomLLM())

    res = router_node(_state("你们这产品到底行不行啊"))

    assert res["intent"] == "technical"


def test_llm_cancellation_is_not_swallowed(monkeypatch):
    """协作式取消异常必须透传，不得被降级逻辑吃掉。"""

    class _CancelLLM:
        def invoke(self, prompt):
            raise WorkflowCancelled("client_disconnect")

    monkeypatch.setattr("src.graph.nodes._get_intent_llm", lambda: _CancelLLM())

    with pytest.raises(WorkflowCancelled):
        router_node(_state("你们这产品到底行不行啊"))


# ======================================================================
# 可观测性：规则命中与 LLM 兜底必须可在日志中区分
# ======================================================================


def test_rule_hit_and_llm_fallback_are_distinguishable_in_logs(intent_llm, caplog):
    """日志要能区分「规则命中」与「LLM 兜底」两种来源。"""
    with caplog.at_level(logging.INFO, logger="src.graph.nodes"):
        router_node(_state("T90 报故障代码 F01 怎么处理？"))
    assert any("规则命中" in r.getMessage() for r in caplog.records)

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="src.graph.nodes"):
        router_node(_state("你们这产品到底行不行啊"))
    assert any("LLM 兜底" in r.getMessage() for r in caplog.records)
