"""查询级检索结果缓存（在线 P1-10）

定位
    L1 检索结果缓存挂在 HybridRetriever.search_with_scores，命中时短路
    embedding / BM25 / rerank 全段 CPU 开销。语义改写多路召回
    （search_with_expansion）与 LLM 答案缓存不在本模块范围。

安全红线（改动前必读）
    缓存 key 必须包含 tenant_id 与归一化后的 access_levels。缺任一维度
    都会造成跨租户或跨密级的缓存污染，属 P0 级越权事故。user_id 不进
    key，当前权限模型下同租户同密级用户的可见文档集合一致，共享缓存
    提升命中率；若未来引入 user 级文档 ACL，必须把 user_id 加入 key。

工程约束
    零新增依赖，OrderedDict 加惰性过期实现 TTL/LRU，threading.Lock
    保护，适配 asyncio.to_thread 下的多线程访问。key 只存 SHA256 摘要，
    不保留原始 query，避免敏感语料驻留内存。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from typing import Any


class TTLCache:
    """带 TTL 与容量上限的线程安全 LRU 缓存。

    读写都做深拷贝：存入时拷贝隔离调用方后续的原地修改（检索链路会在
    Document.metadata 上盖 score_source / access_filtered 等戳），
    读出时拷贝保证调用方改不到缓存内对象。
    """

    def __init__(self, ttl_seconds: int, max_entries: int):
        self._ttl = max(1, int(ttl_seconds))
        self._max = max(1, int(max_entries))
        self._store: OrderedDict[str, tuple[Any, float]] = OrderedDict()
        self._lock = threading.Lock()
        # 命中/未命中计数作为测试探针与兜底观测，正式指标由 metrics 模块记录
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any | None:
        """命中返回深拷贝值；不存在或已过期返回 None。"""
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return None
            value, expires_at = entry
            if time.monotonic() > expires_at:
                # 惰性过期，顺带淘汰该槽位
                self._store.pop(key, None)
                self.misses += 1
                return None
            self._store.move_to_end(key)
            self.hits += 1
            return copy.deepcopy(value)

    def set(self, key: str, value: Any) -> None:
        """写入（深拷贝隔离），超容量时淘汰最久未访问项。"""
        with self._lock:
            self._store[key] = (
                copy.deepcopy(value),
                time.monotonic() + self._ttl,
            )
            self._store.move_to_end(key)
            while len(self._store) > self._max:
                self._store.popitem(last=False)

    def clear(self) -> None:
        """清空全部槽位与计数（测试与配置热切换使用）。"""
        with self._lock:
            self._store.clear()
            self.hits = 0
            self.misses = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


def _canonical_filter(filter_by: dict | None) -> str:
    """把过滤条件规整成稳定字符串（进缓存 key 的一维）。

    过滤条件会改变结果集（如 knowledge.py 的 {"kb_id": ...} 命中测试与
    mcp kb_search 的不同范围），不参与 key 会让不同范围的查询共用槽位，
    造成「A 知识库的检索结果被返回给 B 知识库」。这里按键名排序序列化，
    保证 dict 顺序不同但语义相同仍命中同一槽位。
    """
    if not filter_by:
        return ""
    try:
        return json.dumps(filter_by, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(sorted((str(k), str(v)) for k, v in filter_by.items()))


def build_retrieval_cache_key(
    query: str,
    top_k: int,
    tenant_id: str,
    user_access_levels: list[str] | None,
    filter_by: dict | None = None,
    expand_context: bool = True,
    kb_version: str = "",
    config_fingerprint: str = "",
) -> str:
    """构造检索缓存 key，输出 SHA256 摘要而非原文。

    access_levels 排序归一，同一密级集合无论传入顺序如何都命中同一槽位；
    tenant 空值归一为 default，与检索链路的租户归一口径保持一致。

    维度清单（缺任一维度都会造成错误命中，宁可多算不可少算）：
        query          查询文本
        top_k          返回条数，不同 top_k 的结果集不同
        tenant_id      租户隔离（契约 C3）
        access_levels  密级过滤（契约 C3）
        filter_by      过滤条件（知识库范围等）
        expand_context 句子级上下文展开开关，展开与否结果不同
        kb_version     知识库版本摘要，索引重建后旧结果自动失效
        config_fingerprint 影响检索结果的配置项摘要（rerank 开关/条数、
                       相似度阈值、来源配额、文档权重等）。配置热更新后
                       指纹变化，旧槽位不再命中，避免「假热更新」。
    """
    levels = ",".join(sorted(user_access_levels or []))
    raw = "|".join(
        [
            (query or "").strip(),
            str(int(top_k)),
            tenant_id or "default",
            levels,
            _canonical_filter(filter_by),
            "1" if expand_context else "0",
            kb_version or "",
            config_fingerprint or "",
        ]
    )
    return hashlib.sha256(raw.encode("utf-8"), usedforsecurity=False).hexdigest()


def build_kb_version_token(
    standard_count: int | None = None,
    sentence_count: int | None = None,
    persist_directory: str | None = None,
) -> str:
    """知识库版本摘要：标准集合条目数 + 句子集合条目数 + 落盘文件指纹。

    用途：作为缓存 key 的一维，保证「索引重建后旧缓存不命中」。

    只用条目数不够：重建后块数可能不变（改写正文、换页边界），条目数相同
    但内容已变。因此再叠一层 Chroma 落盘 sqlite 的 mtime + size 指纹，
    索引重建必然改动该文件，指纹随之变化。

    任何异常都退化为 "unknown" 常量：只影响命中率，不影响正确性
    （版本摘要取不到时旧缓存可能命中，但 key 仍含租户与密级，越权面不受影响）。
    """
    parts = [
        f"std={standard_count if standard_count is not None else 'na'}",
        f"sen={sentence_count if sentence_count is not None else 'na'}",
    ]
    try:
        if persist_directory:
            db_path = os.path.join(persist_directory, "chroma.sqlite3")
            st = os.stat(db_path)
            parts.append(f"db={int(st.st_mtime_ns)}:{st.st_size}")
    except OSError:
        parts.append("db=na")
    return "|".join(parts)


def build_retrieval_config_fingerprint(
    rerank_enabled: bool = False,
    rerank_provider: str = "",
    rerank_model: str = "",
    rerank_top_n: int = 5,
    similarity_threshold: float = 0.2,
    source_cap: int = 2,
    doc_weights: str = "",
    kb_weights: str = "",
    sentence_enabled: bool = False,
) -> str:
    """检索相关配置项的指纹（进缓存 key）。

    只覆盖「会改变检索结果」的配置项：rerank 开关与条数、向量相似度阈值、
    来源配额、文档权重 / 知识库权重、句子通道开关。

    任一项变化 → 指纹变化 → 旧缓存槽位不再命中，配置热更新是真热更新。
    指纹只存摘要，不落配置原文。
    """
    raw = "|".join(
        [
            f"rerank={int(bool(rerank_enabled))}",
            f"provider={rerank_provider}",
            f"model={rerank_model}",
            f"top_n={int(rerank_top_n)}",
            f"sim={similarity_threshold}",
            f"cap={int(source_cap)}",
            f"docw={doc_weights}",
            f"kbw={kb_weights}",
            f"sent={int(bool(sentence_enabled))}",
        ]
    )
    return hashlib.sha256(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
