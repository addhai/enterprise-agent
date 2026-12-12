"""L2 答案缓存守门用例（S2 缓存层 · 模块级）。

锁定的契约：
    1. 只有「成功且带引用」的答案才入缓存；拒答 / 护栏收口 / 转人工 /
       权限过滤不完整的答案一律不入（准入判定在缓存层内部强制执行，
       调用方绕不过去）
    2. 缓存 key 含 tenant_id + 归一化 access_levels（契约 C3），
       不同租户 / 不同密级不共享槽位
    3. 缓存 key 含知识库版本摘要：索引重建后旧答案不命中
    4. 缓存 key 含会话上下文指纹：不同上下文不共享槽位
    5. key 只存 SHA256 摘要，不含原始 query
    6. WS 与 REST 两条出口通道不共享槽位（渲染载荷不同）

本文件不碰任何真实模型 / 数据库：桩最外层依赖是「答案」与「检索文档」，
缓存层的判定与 key 构造真跑。
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from src.cache.answer_cache import (
    CONTEXT_SOLO,
    REFUSAL_INDICATORS,
    build_answer_cache_key,
    build_context_fingerprint,
    get_answer_cache,
    is_cacheable_answer,
    is_cacheable_result,
    is_refusal_answer,
    lookup_cached_answer,
    normalize_query,
    store_cached_answer,
)
from src.config import settings

#: 一条「成功且带引用」的答案（检索文档带 source，可渲染引用卡片）
_OK_RESULT = {
    "final_response": "1. 快门卡滞：进入维护菜单执行两次快门校正。",
    "retrieved_docs": [{"source": "fault_troubleshooting_manual.md", "page": 5}],
    "answer_path": "direct_synthesis",
    "intent": "technical",
    "quality_score": 0.9,
}

#: 一条拒答（模型自认资料未覆盖）
_REFUSAL_RESULT = {
    "final_response": "抱歉，我在知识库中没有找到相关资料，建议转人工客服。",
    "retrieved_docs": [{"source": "faq_full.md"}],
    "answer_path": "react_agent",
    "intent": "technical",
    "quality_score": 0.2,
}


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch):
    """每个用例前后：开启缓存、清空槽位、隔离 TTL/容量配置。"""
    monkeypatch.setattr(settings, "answer_cache_enabled", True)
    monkeypatch.setattr(settings, "answer_cache_ttl_seconds", 3600)
    monkeypatch.setattr(settings, "answer_cache_max_entries", 16)
    get_answer_cache().clear()
    yield
    get_answer_cache().clear()


def _store(query="F02 故障怎么处理", *, result=None, final_response=None, **kwargs):
    payload = dict(_OK_RESULT) if result is None else result
    text = payload["final_response"] if final_response is None else final_response
    return store_cached_answer(
        query=query,
        tenant_id=kwargs.pop("tenant_id", "default"),
        access_levels=kwargs.pop("access_levels", ["public"]),
        context_fingerprint=kwargs.pop("context_fingerprint", CONTEXT_SOLO),
        result=payload,
        final_response=text,
        kb_version=kwargs.pop("kb_version", "kb-v1"),
        **kwargs,
    )


def _lookup(query="F02 故障怎么处理", **kwargs):
    return lookup_cached_answer(
        query=query,
        tenant_id=kwargs.pop("tenant_id", "default"),
        access_levels=kwargs.pop("access_levels", ["public"]),
        context_fingerprint=kwargs.pop("context_fingerprint", CONTEXT_SOLO),
        kb_version=kwargs.pop("kb_version", "kb-v1"),
        **kwargs,
    )


# ------------------------------------------------------------------ 准入判定


def test_successful_answer_with_citations_is_cached():
    """成功且带引用的答案入缓存并可命中。"""
    assert _store() is True

    hit = _lookup()
    assert hit is not None
    assert hit.final_response == _OK_RESULT["final_response"]
    assert hit.answer_path == "direct_synthesis"
    assert hit.intent == "technical"


def test_refusal_answer_is_not_cached():
    """拒答不入缓存（红线：不得缓存拒答）。"""
    assert _store(result=_REFUSAL_RESULT) is False
    assert _lookup() is None


def test_refusal_wording_detected():
    """拒答话术识别（含 nodes.py 同款词表）。"""
    assert is_refusal_answer("抱歉，知识库中不存在相关资料") is True
    assert is_refusal_answer("未找到相关内容") is True
    # 合规答案里的安全禁令不算拒答（严禁/禁止 是工业答案的正常表述）
    assert is_refusal_answer("2. 严禁自行拆卸快门组件") is False


def test_topic_guard_path_is_not_cached():
    """护栏拒答（answer_path=topic_guard）不入缓存。"""
    guarded = {
        "final_response": "该问题超出本客服支持范围，建议联系人工客服。",
        "retrieved_docs": [],
        "answer_path": "topic_guard",
        "safety_guard_topic": "medical_temperature",
    }
    assert _store(result=guarded) is False
    assert _lookup() is None


def test_answer_without_citations_is_not_cached():
    """没有引用的答案不入缓存（不可溯源的答案不缓存）。"""
    no_cite = dict(_OK_RESULT, retrieved_docs=[])
    assert _store(result=no_cite) is False
    assert _lookup() is None


def test_human_escalation_is_not_cached():
    """转人工 / 建议转人工的结果不入缓存。"""
    assert _store(result=dict(_OK_RESULT, needs_human=True)) is False
    assert _store(result=dict(_OK_RESULT, suggest_human=True)) is False
    assert _lookup() is None


def test_permission_filtered_answer_is_not_cached():
    """因权限不足被过滤过检索结果的答案不完整，不入缓存。"""
    assert _store(result=dict(_OK_RESULT, access_filtered=2)) is False
    assert _lookup() is None


def test_safety_guard_topic_blocks_caching():
    """命中安全护栏的结果不入缓存（引用已清空也不缓存）。"""
    assert _store(result=dict(_OK_RESULT, safety_guard_topic="out_of_scope")) is False
    assert _lookup() is None


def test_is_cacheable_answer_direct_api():
    """准入判定函数的直接断言（布尔契约）。"""
    assert is_cacheable_answer("正常答案", citations=[{"source": "a.md"}]) is True
    assert is_cacheable_answer("", citations=[{"source": "a.md"}]) is False
    assert is_cacheable_answer("正常答案", citations=[]) is False
    assert (
        is_cacheable_answer(
            "正常答案", citations=[{"source": "a.md"}], answer_path="topic_guard"
        )
        is False
    )
    assert (
        is_cacheable_answer(
            "正常答案", citations=[{"source": "a.md"}], answer_status="refused"
        )
        is False
    )


def test_is_cacheable_result_uses_final_response_override():
    """拒答判定看出口层最终文本（已清理 ReAct 标记的正文）。"""
    result = dict(_OK_RESULT, final_response="Thought: ... Final Answer: 正常答案")
    assert is_cacheable_result(result, final_response="正常答案") is True
    assert is_cacheable_result(result, final_response="抱歉，未找到相关资料") is False


# ------------------------------------------------------------------ key 维度


def test_different_tenant_does_not_share_slot():
    """不同 tenant_id 不共享答案槽位（契约 C3，越权红线）。"""
    _store(tenant_id="t1")
    assert _lookup(tenant_id="t1") is not None
    assert _lookup(tenant_id="t2") is None


def test_different_access_levels_do_not_share_slot():
    """不同 access_levels 不共享答案槽位（契约 C3，越权红线）。"""
    _store(access_levels=["public"])
    assert _lookup(access_levels=["public"]) is not None
    assert _lookup(access_levels=["public", "internal"]) is None


def test_access_level_order_does_not_change_key():
    """密级顺序不同仍命中同一槽位（归一化口径）。"""
    _store(access_levels=["public", "internal"])
    assert _lookup(access_levels=["internal", "public"]) is not None


def test_kb_version_change_invalidates_cached_answer():
    """索引重建（版本摘要变化）后旧答案不再命中。"""
    _store(kb_version="kb-v1")
    assert _lookup(kb_version="kb-v1") is not None
    assert _lookup(kb_version="kb-v2") is None


def test_different_context_does_not_share_slot():
    """不同会话上下文不共享槽位（同一问题在不同上下文里答案本就不同）。"""
    _store(context_fingerprint=CONTEXT_SOLO)
    assert _lookup(context_fingerprint=CONTEXT_SOLO) is not None
    assert _lookup(context_fingerprint="ctx-hash-2") is None


def test_different_channel_does_not_share_slot():
    """WS 与 REST 不共享槽位（两条通道渲染的载荷不同）。"""
    _store(channel="ws")
    assert _lookup(channel="ws") is not None
    assert _lookup(channel="rest") is None


def test_key_contains_no_raw_query():
    """key 只存 SHA256 摘要，不含原始 query 文本。"""
    key = build_answer_cache_key(
        query="F02 故障怎么处理",
        tenant_id="default",
        access_levels=["public"],
        model_signature="llm=qwen2.5:7b",
        kb_version="kb-v1",
        context_fingerprint=CONTEXT_SOLO,
    )
    assert "F02" not in key
    assert len(key) == 64
    assert re.fullmatch(r"[0-9a-f]{64}", key)


def test_query_normalization_collapses_whitespace_and_case():
    """查询归一化：空白折叠 + 大小写折叠 + 去尾部标点。"""
    assert normalize_query("  F02   故障怎么处理  ") == "f02 故障怎么处理"
    assert normalize_query("F02 故障怎么处理？") == "f02 故障怎么处理"
    assert normalize_query("F02 故障怎么处理。") == "f02 故障怎么处理"


def test_context_fingerprint_solo_for_empty_history():
    """无历史 → solo；有历史 → 内容指纹。"""
    assert build_context_fingerprint([]) == CONTEXT_SOLO
    assert build_context_fingerprint(None) == CONTEXT_SOLO
    fp_a = build_context_fingerprint([{"role": "user", "content": "F02"}])
    fp_b = build_context_fingerprint([{"role": "user", "content": "F02"}])
    fp_c = build_context_fingerprint([{"role": "user", "content": "F03"}])
    assert fp_a == fp_b
    assert fp_a != fp_c
    assert fp_a != CONTEXT_SOLO


def test_context_fingerprint_accepts_langchain_messages():
    """上下文指纹兼容 langchain 消息对象（WS 历史是消息对象）。"""

    class _Msg:
        def __init__(self, type_, content):
            self.type = type_
            self.content = content

    fp = build_context_fingerprint([_Msg("human", "F02"), _Msg("ai", "快门卡滞")])
    assert fp != CONTEXT_SOLO
    assert len(fp) == 64


# ------------------------------------------------------------------ 生命周期


def test_ttl_expiry_invalidates_cached_answer(monkeypatch):
    """TTL 过期后答案不再命中。"""
    clock = {"now": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])

    _store()
    clock["now"] += 4000.0
    assert _lookup() is None


def test_cache_switch_off_disables_lookup(monkeypatch):
    """开关关闭时既不写也不读（完全旁路）。"""
    _store()
    assert _lookup() is not None

    monkeypatch.setattr(settings, "answer_cache_enabled", False)
    assert _lookup() is None
    assert _store() is False


def test_hit_miss_counters_are_assertable():
    """命中/未命中计数可被断言（指标上报留给 S4）。"""
    _store()
    _lookup()
    _lookup(query="另一个问题")

    cache = get_answer_cache()
    assert cache.hits == 1
    assert cache.misses == 1


# ------------------------------------------------------------------ 词表漂移守卫


def test_refusal_indicators_align_with_graph_nodes():
    """拒答词表与 src/graph/nodes.py 的 refusal_indicators 保持一致。

    词表漂移会让「拒答不入缓存」的判定与图层的拒答判定口径不一致，
    这里做静态比对锁定（不 import nodes.py，避免测试依赖图编排层）。
    """
    nodes_src = (
        Path(__file__).resolve().parents[2] / "src" / "graph" / "nodes.py"
    ).read_text(encoding="utf-8")
    match = re.search(r"refusal_indicators = \[(.*?)\]", nodes_src, re.S)
    assert match, "未在 nodes.py 中找到 refusal_indicators 定义"

    node_items = set(re.findall(r'"([^"]+)"', match.group(1)))
    assert node_items, "nodes.py 的 refusal_indicators 解析为空"
    assert node_items.issubset(set(REFUSAL_INDICATORS)), (
        f"answer_cache.REFUSAL_INDICATORS 缺少 nodes.py 的拒答词："
        f"{sorted(node_items - set(REFUSAL_INDICATORS))}"
    )
