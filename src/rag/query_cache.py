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


def build_retrieval_cache_key(
    query: str,
    top_k: int,
    tenant_id: str,
    user_access_levels: list[str] | None,
) -> str:
    """构造检索缓存 key，输出 SHA256 摘要而非原文。

    access_levels 排序归一，同一密级集合无论传入顺序如何都命中同一槽位；
    tenant 空值归一为 default，与检索链路的租户归一口径保持一致。
    """
    levels = ",".join(sorted(user_access_levels or []))
    raw = "|".join(
        [
            (query or "").strip(),
            str(int(top_k)),
            tenant_id or "default",
            levels,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8"), usedforsecurity=False).hexdigest()
