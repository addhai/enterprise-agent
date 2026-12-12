"""L2 答案层缓存（S2 缓存层）

定位
    挂在**出口层**（WS src/websocket/routes.py、REST src/api/routes.py），
    命中即跳过整条 LLM 链路，把工厂场景的高频重复问题从 130~180s
    压到毫秒级。与 L1 检索缓存（src/rag/query_cache.py）是两件事，
    语义不混：本模块只缓存「已经生成好的答案」，不缓存检索中间产物。

安全红线（改动前必读）
    1. 缓存 key 必须含 tenant_id 与归一化后的 access_levels（契约 C3）。
       缺任一维度都会造成跨租户或跨密级的答案污染，属 P0 级越权事故。
       user_id 不进 key：当前权限模型下同租户同密级用户的可见文档集合一致。
    2. 只缓存「成功且带引用」的结果。拒答 / 护栏收口 / 库外收口 / 异常 /
       转人工 / 建议转人工 一律不入缓存（见 is_cacheable_answer）。
    3. key 只存 SHA256 摘要，不保留原始 query，避免敏感语料驻留内存。
    4. key 含知识库版本摘要，索引重建后旧答案自动失效。
    5. key 含会话上下文指纹：同一个问题在不同对话上下文里答案不同，
       上下文不同就不共享槽位（见 build_context_fingerprint）。

工程约束
    零新增依赖：复用 L1 的 TTLCache（深拷贝隔离 + TTL + LRU + 线程安全）。
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from src.config import settings
from src.rag.query_cache import TTLCache

#: 缓存 key 版本号。key 口径变化时必须 +1，否则新旧 key 会撞在同一槽位。
ANSWER_CACHE_KEY_VERSION = "v1"

#: 无会话上下文（单轮问答）时的上下文指纹。
CONTEXT_SOLO = "solo"

#: 上下文不可用（取历史失败）时的指纹：调用方据此跳过缓存。
CONTEXT_UNAVAILABLE = ""

#: 拒答话术识别词表。口径对齐 src/graph/nodes.py:2034-2045 的
#: refusal_indicators（同一批话术），此处刻意不 import src.graph.nodes，
#: 避免缓存层反向依赖图编排层；两者一致性由守门用例锁定。
REFUSAL_INDICATORS = (
    "抱歉",
    "找不到",
    "未找到",
    "没有相关信息",
    "找不到相关文档",
    "无法回答",
    "我不知道",
    "知识库中不存在",
    "建议转人工",
)

#: 不入缓存的答案路径（契约 C2 的 5 个合法枚举值里，这一个必然是拒答）。
NON_CACHEABLE_ANSWER_PATHS = frozenset({"topic_guard"})

_WHITESPACE = re.compile(r"\s+")
_TRAILING_PUNCT = "。．.，,、；;：:！!？? \t\r\n"


def normalize_query(query: str) -> str:
    """查询归一化：折叠空白 + casefold + 去尾部标点。

    只做「同一句话的不同写法」归一，不做语义归一（那需要 LLM，
    与本层「零 LLM 调用」的定位冲突）。
    """
    text = _WHITESPACE.sub(" ", (query or "").strip())
    return text.casefold().strip(_TRAILING_PUNCT)


def build_context_fingerprint(history: Any) -> str:
    """会话上下文指纹。

    无历史 → ``CONTEXT_SOLO``（单轮问答，不同会话之间可共享）。
    有历史 → 对 (角色, 内容) 序列做 SHA256：同一问题在不同上下文里
    答案本就不同，上下文不同就不能共享缓存槽位。

    返回 ``CONTEXT_UNAVAILABLE`` 表示上下文取不到，调用方必须跳过缓存
    （宁可少命中，不可命中错答案）。
    """
    items: list[list[str]] = []
    try:
        for msg in history or []:
            if isinstance(msg, dict):
                role = msg.get("role") or msg.get("type") or ""
                content = msg.get("content") or ""
            else:
                role = getattr(msg, "type", "") or ""
                content = getattr(msg, "content", "") or ""
            if not isinstance(content, str):
                content = str(content)
            items.append([str(role), content])
    except TypeError:
        return CONTEXT_UNAVAILABLE
    if not items:
        return CONTEXT_SOLO
    payload = json.dumps(items, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8"), usedforsecurity=False).hexdigest()


def current_model_signature() -> str:
    """模型标识：LLM + rerank。模型换了，旧答案不该继续命中。"""
    return "|".join(
        [
            f"llm={getattr(settings, 'llm_model', '')}",
            (
                f"rerank={getattr(settings, 'rerank_provider', '')}"
                f":{getattr(settings, 'rerank_model', '')}"
            ),
        ]
    )


def current_kb_version() -> str:
    """当前知识库版本摘要。

    取全局 retriever 的索引版本 token（条目数 + Chroma 落盘文件指纹），
    索引重建后 token 变化 → 旧答案自动失效。
    取不到时返回 "unknown"：只影响命中率，不影响越权面（key 仍含租户与密级）。
    """
    try:
        from src.api.dependencies import get_retriever

        retriever = get_retriever()
    except Exception:  # pragma: no cover - retriever 未就绪时退化为 unknown
        return "unknown"
    getter = getattr(retriever, "_kb_version_token", None)
    if getter is None:
        return "unknown"
    try:
        return getter()
    except Exception:  # pragma: no cover - 防御性
        return "unknown"


def build_answer_cache_key(
    query: str,
    tenant_id: str,
    access_levels: list[str] | None,
    model_signature: str,
    kb_version: str,
    context_fingerprint: str,
    channel: str = "",
) -> str:
    """构造答案缓存 key，输出 SHA256 摘要而非原文。

    维度清单（缺任一维度都会造成错误命中）：
        query             归一化后的查询
        tenant_id         租户隔离（契约 C3）
        access_levels     密级过滤（契约 C3）
        model_signature   模型标识
        kb_version        知识库版本摘要
        context_fingerprint 会话上下文指纹
        channel           出口通道（ws / rest）：两条通道渲染的载荷不同
                          （REST 不渲染引用卡片），不同通道不共享槽位
    """
    levels = ",".join(sorted(access_levels or []))
    raw = "|".join(
        [
            ANSWER_CACHE_KEY_VERSION,
            normalize_query(query),
            tenant_id or "default",
            levels,
            model_signature or "",
            kb_version or "",
            context_fingerprint or "",
            channel or "",
        ]
    )
    return hashlib.sha256(raw.encode("utf-8"), usedforsecurity=False).hexdigest()


@dataclass
class CachedAnswer:
    """缓存的答案载荷。"""

    final_response: str
    citations: list[dict] = field(default_factory=list)
    answer_path: str | None = None
    intent: str | None = None
    quality_score: float | None = None
    created_at: float = 0.0

    def to_result(self) -> dict:
        """还原成与图输出一致的 result 字典。

        出口层（WS / REST）拿缓存命中后要走与正常路径同一套渲染与落库逻辑，
        所以这里直接给出同构字典，而不是另开一条渲染分支。
        """
        return {
            "messages": [],
            "final_response": self.final_response,
            "needs_human": False,
            "suggest_human": False,
            "failed_attempts": 0,
            "intent": self.intent,
            "quality_score": self.quality_score,
            "answer_path": self.answer_path,
            "citations": list(self.citations),
            "retrieved_docs": [],
        }


def is_refusal_answer(text: str) -> bool:
    """答案是否为拒答话术（拒答一律不入缓存）。"""
    if not text:
        return False
    return any(ind in text for ind in REFUSAL_INDICATORS)


def is_cacheable_answer(
    final_response: str,
    citations: list | None,
    answer_path: str | None = None,
    safety_guard_topic: str | None = None,
    needs_human: bool = False,
    suggest_human: bool = False,
    access_filtered: int = 0,
    answer_status: str | None = None,
) -> bool:
    """判定一条结果能否进答案缓存。

    准入条件（全部满足才缓存）：
        1. 答案正文非空
        2. 带引用（citations 非空）——没有引用的答案不可溯源，不缓存
        3. 未命中安全护栏（safety_guard_topic 为空）
        4. 答案路径不是 topic_guard（护栏拒答）
        5. 不是拒答话术
        6. 未触发转人工 / 未建议转人工
        7. 没有因权限不足被过滤掉检索结果（答案不完整）
        8. answer_status 不是 refused（若上游给出）
    """
    if not (final_response or "").strip():
        return False
    if not citations:
        return False
    if safety_guard_topic:
        return False
    if answer_path in NON_CACHEABLE_ANSWER_PATHS:
        return False
    if answer_status == "refused":
        return False
    if needs_human or suggest_human:
        return False
    if access_filtered:
        return False
    return not is_refusal_answer(final_response)


def is_cacheable_result(
    result: dict,
    citations: list | None = None,
    final_response: str | None = None,
) -> bool:
    """按图输出 result 字典判定能否入答案缓存。

    citations 传出口层实际渲染出的引用列表；不传时退化为
    result["citations"]，再退化为 result["retrieved_docs"] 非空
    （REST 通道不渲染引用卡片，用检索文档数判定「带引用」）。

    final_response 传出口层最终呈现给用户的文本（已清理 ReAct 标记）；
    不传时用 result["final_response"]。拒答判定必须看最终文本。
    """
    if citations is None:
        citations = result.get("citations")
    if citations is None:
        citations = result.get("retrieved_docs") or []
    text = (
        result.get("final_response", "") if final_response is None else final_response
    )
    return is_cacheable_answer(
        final_response=text or "",
        citations=citations,
        answer_path=result.get("answer_path"),
        safety_guard_topic=result.get("safety_guard_topic"),
        needs_human=bool(result.get("needs_human")),
        suggest_human=bool(result.get("suggest_human")),
        access_filtered=int(result.get("access_filtered") or 0),
        answer_status=result.get("answer_status"),
    )


class AnswerCache:
    """答案缓存单例包装：负责开关、容量/TTL 热更新与统计探针。"""

    def __init__(self) -> None:
        self._cache: TTLCache | None = None
        self._cfg: tuple[int, int] | None = None
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(getattr(settings, "answer_cache_enabled", False))

    def _get(self) -> TTLCache | None:
        if not self.enabled:
            return None
        ttl = int(getattr(settings, "answer_cache_ttl_seconds", 3600) or 3600)
        max_entries = int(getattr(settings, "answer_cache_max_entries", 256) or 256)
        cfg = (ttl, max_entries)
        with self._lock:
            if self._cache is None or self._cfg != cfg:
                self._cache = TTLCache(ttl_seconds=ttl, max_entries=max_entries)
                self._cfg = cfg
            return self._cache

    @property
    def hits(self) -> int:
        cache = self._cache
        return cache.hits if cache is not None else 0

    @property
    def misses(self) -> int:
        cache = self._cache
        return cache.misses if cache is not None else 0

    def __len__(self) -> int:
        cache = self._cache
        return len(cache) if cache is not None else 0

    def clear(self) -> None:
        cache = self._cache
        if cache is not None:
            cache.clear()

    def get(self, key: str) -> CachedAnswer | None:
        cache = self._get()
        if cache is None:
            return None
        return cache.get(key)

    def set(self, key: str, value: CachedAnswer) -> None:
        cache = self._get()
        if cache is None:
            return
        cache.set(key, value)


#: 进程内单例。出口层通过 get_answer_cache() 取用。
_ANSWER_CACHE = AnswerCache()


def get_answer_cache() -> AnswerCache:
    """取答案缓存单例（开关关闭时 get/set 自动空转）。"""
    return _ANSWER_CACHE


def lookup_cached_answer(
    query: str,
    tenant_id: str,
    access_levels: list[str] | None,
    context_fingerprint: str,
    kb_version: str | None = None,
    channel: str = "",
) -> CachedAnswer | None:
    """查答案缓存。命中返回载荷，未命中返回 None。

    上下文指纹不可用（CONTEXT_UNAVAILABLE）时直接跳过缓存：
    宁可少命中，不可命中错答案。
    """
    if not context_fingerprint or context_fingerprint == CONTEXT_UNAVAILABLE:
        return None
    cache = get_answer_cache()
    if not cache.enabled:
        return None
    key = build_answer_cache_key(
        query=query,
        tenant_id=tenant_id,
        access_levels=access_levels,
        model_signature=current_model_signature(),
        kb_version=kb_version if kb_version is not None else current_kb_version(),
        context_fingerprint=context_fingerprint,
        channel=channel,
    )
    return cache.get(key)


def store_cached_answer(
    query: str,
    tenant_id: str,
    access_levels: list[str] | None,
    context_fingerprint: str,
    result: dict,
    final_response: str,
    citations: list | None = None,
    kb_version: str | None = None,
    channel: str = "",
) -> bool:
    """写答案缓存。返回是否真的写入（用于日志与测试断言）。

    准入判定在缓存层内部强制执行（is_cacheable_result），调用方无法绕过：
    拒答 / 护栏收口 / 库外收口 / 转人工 / 无引用 一律不入缓存。

    citations 不传时，准入判定按 result["retrieved_docs"] 非空判定
    （REST 通道不渲染引用卡片），但缓存载荷里的 citations 存空列表，
    避免把 Document 对象塞进答案缓存。
    """
    if not context_fingerprint or context_fingerprint == CONTEXT_UNAVAILABLE:
        return False
    cache = get_answer_cache()
    if not cache.enabled:
        return False
    if not is_cacheable_result(result, citations, final_response):
        return False
    key = build_answer_cache_key(
        query=query,
        tenant_id=tenant_id,
        access_levels=access_levels,
        model_signature=current_model_signature(),
        kb_version=kb_version if kb_version is not None else current_kb_version(),
        context_fingerprint=context_fingerprint,
        channel=channel,
    )
    answer = CachedAnswer(
        final_response=final_response,
        citations=list(citations or []),
        answer_path=result.get("answer_path"),
        intent=result.get("intent"),
        quality_score=result.get("quality_score"),
    )
    answer.created_at = time.time()
    cache.set(key, answer)
    return True
