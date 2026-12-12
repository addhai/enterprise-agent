"""L1 检索缓存守门用例（S2 缓存层）。

桩的位置遵循守门铁律一：桩最外层依赖 —— 向量库/Embedding 边界与
reranker 模型客户端，HybridRetriever.search_with_scores 本身真跑一遍，
缓存接线不被 mock。

锁定的契约：
    1. 相同 query + 相同租户 + 相同密级 → 第二次检索不再触发向量检索与
       精排（embedding + rerank 是 2 核 CPU 大头，缓存命中省的就是这段）
    2. 不同 tenant_id 不共享槽位（契约 C3，越权红线）
    3. 不同 access_levels 不共享槽位（契约 C3，越权红线）
    4. TTL 过期后重新检索
    5. 过滤条件（知识库范围）不同不共享槽位
    6. 索引版本变化后旧槽位不再命中
    7. 命中/未命中计数可被断言（指标上报留给 S4，本层只保证探针可测）
"""

from __future__ import annotations

import time

from langchain_core.documents import Document
from src.config import settings
from src.rag.query_cache import build_kb_version_token
from src.rag.retriever import HybridRetriever


class _FakeVectorStore:
    """向量库 + Embedding 边界的桩：只统计真实向量检索次数。

    桩不记录 query，只按 where 里的租户生成块，保证不同租户检索到的
    内容不同（便于断言「不共享槽位」不是被同内容掩盖）。
    """

    def __init__(self):
        self.calls = 0
        self.persist_directory = None

    def search_with_scores(self, query, top_k=None, where=None):
        self.calls += 1
        tenant = (where or {}).get("tenant_id", "default")
        docs = [
            (
                Document(
                    page_content=f"{tenant}-公共块",
                    metadata={
                        "tenant_id": tenant,
                        "access_level": "public",
                        "source": "fault_troubleshooting_manual.md",
                    },
                ),
                0.91,
            ),
            (
                Document(
                    page_content=f"{tenant}-内部块",
                    metadata={
                        "tenant_id": tenant,
                        "access_level": "internal",
                        "source": "product_spec_manual.md",
                    },
                ),
                0.83,
            ),
        ]
        return docs[: (top_k or len(docs))]

    def count(self):
        return 2


class _FakeReranker:
    """reranker 模型客户端的桩：统计精排次数（真跑 retriever._rerank）。"""

    def __init__(self):
        self.calls = 0

    def rerank(self, query, documents, top_n=5):
        self.calls += 1
        return list(documents)[:top_n]


def _build_retriever(monkeypatch, *, cache_enabled=True, ttl=300, max_entries=8):
    """组装检索器：外部依赖全部换成内存假件，被测函数真跑。"""
    monkeypatch.setattr(settings, "retrieval_cache_enabled", cache_enabled)
    monkeypatch.setattr(settings, "retrieval_cache_ttl_seconds", ttl)
    monkeypatch.setattr(settings, "retrieval_cache_max_entries", max_entries)
    monkeypatch.setattr(settings, "kb_version_token_ttl_seconds", 60)
    monkeypatch.setattr(settings, "rerank_enabled", True)
    # 固定精排条数：别的用例可能改过这个配置（写死值依赖执行顺序，
    # 会让「配置变更」类断言在特定顺序下变成空断言）
    monkeypatch.setattr(settings, "rerank_top_n", 5)

    r = object.__new__(HybridRetriever)
    r.backend = "chroma"
    r.context_window = 3
    # 句子通道关闭：避免与本层断言的向量通道计数混在一起
    r.sentence_store = None
    # BM25 纯内存索引未 warmup 时返回空列表，与生产启动初期同构
    r.bm25_retriever = None
    r.vector_store = _FakeVectorStore()
    r._doc_weights_cache = {}
    r._kb_weights_map = {}
    r._reranker = _FakeReranker()
    r._rerank_init_failed = False
    return r


def test_repeated_query_skips_vector_and_rerank(monkeypatch):
    """相同 query 第二次检索不触发向量检索与精排。"""
    r = _build_retriever(monkeypatch)

    first = r.search_with_scores("F02 故障怎么处理", top_k=5)
    second = r.search_with_scores("F02 故障怎么处理", top_k=5)

    assert r.vector_store.calls == 1
    assert r._reranker.calls == 1
    assert [d.page_content for d, _ in first] == [d.page_content for d, _ in second]


def test_different_tenant_does_not_share_slot(monkeypatch):
    """不同 tenant_id 不共享缓存槽位（契约 C3）。

    filter_by 里带 tenant_id 是检索器的既有约定：向量库层的 DB 级租户
    过滤从 filter_by 取 tenant_id（见 retriever._vector_search），
    应用层再用 tenant_id 参数做二次过滤，两层口径一致。
    """
    r = _build_retriever(monkeypatch)

    t1 = r.search_with_scores(
        "F02 故障怎么处理",
        top_k=5,
        tenant_id="t1",
        filter_by={"tenant_id": "t1"},
    )
    t2 = r.search_with_scores(
        "F02 故障怎么处理",
        top_k=5,
        tenant_id="t2",
        filter_by={"tenant_id": "t2"},
    )

    assert r.vector_store.calls == 2
    assert [d.page_content for d, _ in t1] != [d.page_content for d, _ in t2]
    assert all("t1" in d.page_content for d, _ in t1)
    assert all("t2" in d.page_content for d, _ in t2)


def test_different_access_levels_do_not_share_slot(monkeypatch):
    """不同 access_levels 不共享缓存槽位（契约 C3）。"""
    r = _build_retriever(monkeypatch)

    public_only = r.search_with_scores(
        "F02 故障怎么处理", top_k=5, user_access_levels=["public"]
    )
    full = r.search_with_scores(
        "F02 故障怎么处理",
        top_k=5,
        user_access_levels=["public", "internal", "confidential", "restricted"],
    )

    assert r.vector_store.calls == 2
    # 密级不同 → 可见文档集合本就不同，缓存不得串槽
    assert len(public_only) == 1
    assert len(full) == 2


def test_different_filter_does_not_share_slot(monkeypatch):
    """过滤条件（知识库范围）不同不共享槽位。

    knowledge.py 的 hit_test 带 filter_by={"kb_id": ...}，若过滤条件不进
    key，A 知识库的检索结果会被返回给 B 知识库。
    """
    r = _build_retriever(monkeypatch)

    r.search_with_scores("F02 故障怎么处理", top_k=5, filter_by={"kb_id": "KBA"})
    r.search_with_scores("F02 故障怎么处理", top_k=5, filter_by={"kb_id": "KBB"})

    assert r.vector_store.calls == 2


def test_different_top_k_does_not_share_slot(monkeypatch):
    """top_k 不同不共享槽位（结果集条数不同）。"""
    r = _build_retriever(monkeypatch)

    r.search_with_scores("F02 故障怎么处理", top_k=1)
    r.search_with_scores("F02 故障怎么处理", top_k=2)

    assert r.vector_store.calls == 2


def test_ttl_expiry_triggers_new_retrieval(monkeypatch):
    """TTL 过期后重新检索（不再命中旧槽位）。"""
    r = _build_retriever(monkeypatch, ttl=1)
    clock = {"now": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])

    r.search_with_scores("F02 故障怎么处理", top_k=5)
    clock["now"] += 2.0
    r.search_with_scores("F02 故障怎么处理", top_k=5)

    assert r.vector_store.calls == 2


def test_within_ttl_still_hits(monkeypatch):
    """TTL 未过期仍然命中（避免把 TTL 写成永远不过期）。"""
    r = _build_retriever(monkeypatch, ttl=300)
    clock = {"now": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])

    r.search_with_scores("F02 故障怎么处理", top_k=5)
    clock["now"] += 10.0
    r.search_with_scores("F02 故障怎么处理", top_k=5)

    assert r.vector_store.calls == 1


def test_cache_switch_off_keeps_original_path(monkeypatch):
    """开关关闭时完全走原路径（每次都真检索）。"""
    r = _build_retriever(monkeypatch, cache_enabled=False)

    r.search_with_scores("F02 故障怎么处理", top_k=5)
    r.search_with_scores("F02 故障怎么处理", top_k=5)

    assert r.vector_store.calls == 2


def test_kb_version_change_invalidates_slot(monkeypatch):
    """索引版本变化后旧槽位不再命中（重建索引后不返回旧检索结果）。"""
    r = _build_retriever(monkeypatch)

    r.search_with_scores("F02 故障怎么处理", top_k=5)
    # 模拟索引重建：版本摘要变化
    r._kb_version_token = lambda: "std=652|sen=2834|db=12345:999"
    r.search_with_scores("F02 故障怎么处理", top_k=5)

    assert r.vector_store.calls == 2


def test_retrieval_config_change_invalidates_slot(monkeypatch):
    """检索相关配置变更后旧槽位不再命中（配置热更新是真热更新）。

    rerank_top_n 改了之后，命中旧缓存就等于把新配置的效果盖掉——
    这正是本项目一直警惕的「假热更新」。

    注意：不写死目标值，而是基于当前值取一个不同的值——别的用例可能已经
    改过这个配置（写死值会让本用例在特定执行顺序下变成空断言）。
    """
    r = _build_retriever(monkeypatch)
    original = settings.rerank_top_n

    r.search_with_scores("F02 故障怎么处理", top_k=5)
    monkeypatch.setattr(settings, "rerank_top_n", original + 1)
    r.search_with_scores("F02 故障怎么处理", top_k=5)

    assert r.vector_store.calls == 2


def test_config_change_back_to_original_still_invalidates(monkeypatch):
    """配置 A → B → A 回到原值也不复用旧槽位（换代计数生效）。

    只比指纹的话，回到原值时指纹与最初一致，旧槽位会被重新命中，
    中间那次变更的效果就被旧缓存盖住。
    """
    r = _build_retriever(monkeypatch)
    original = settings.rerank_top_n

    r.search_with_scores("F02 故障怎么处理", top_k=5)
    monkeypatch.setattr(settings, "rerank_top_n", original + 1)
    r.search_with_scores("F02 故障怎么处理", top_k=5)
    monkeypatch.setattr(settings, "rerank_top_n", original)
    r.search_with_scores("F02 故障怎么处理", top_k=5)

    assert r.vector_store.calls == 3


def test_cached_result_is_isolated_from_caller_mutation(monkeypatch):
    """缓存内容与调用方隔离：调用方改 metadata 不会污染缓存。"""
    r = _build_retriever(monkeypatch)

    first = r.search_with_scores("F02 故障怎么处理", top_k=5)
    first[0][0].metadata["mutated"] = True
    second = r.search_with_scores("F02 故障怎么处理", top_k=5)

    assert "mutated" not in second[0][0].metadata


def test_hit_miss_counters_are_assertable(monkeypatch):
    """命中/未命中计数可被断言（指标上报留给 S4，本层只保证探针可测）。"""
    r = _build_retriever(monkeypatch)

    r.search_with_scores("F02 故障怎么处理", top_k=5)
    r.search_with_scores("F02 故障怎么处理", top_k=5)

    cache = r._get_retrieval_cache()
    assert cache.hits == 1
    assert cache.misses == 1


def test_kb_version_token_changes_when_store_file_changes(tmp_path):
    """索引版本摘要随落盘文件变化（重建索引 → 旧缓存自动失效）。"""
    db = tmp_path / "chroma.sqlite3"
    db.write_bytes(b"v1")

    token_v1 = build_kb_version_token(
        standard_count=652, sentence_count=2834, persist_directory=str(tmp_path)
    )

    db.write_bytes(b"v2-longer-content")
    token_v2 = build_kb_version_token(
        standard_count=652, sentence_count=2834, persist_directory=str(tmp_path)
    )

    assert token_v1 != token_v2
    assert "std=652" in token_v1
    assert "sen=2834" in token_v1


def test_kb_version_token_degrades_without_store_file(tmp_path):
    """落盘文件不存在时退化为常量摘要（只影响命中率，不影响正确性）。"""
    token = build_kb_version_token(
        standard_count=10, sentence_count=None, persist_directory=str(tmp_path)
    )

    assert token == "std=10|sen=na|db=na"
