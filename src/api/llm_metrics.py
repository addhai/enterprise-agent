"""LLM 调用分类与埋点（S4 观测层）

为什么用调用栈推断 kind
------------------------
契约 C4 把 ``src/graph/nodes.py`` 划归 S1 独占，而 kind 的语义
（intent / direct_synthesis / reflect / react_turn ...）全部发生在图节点内部。
按调用点逐个埋点就必须改 nodes.py，违反所有权矩阵。

折中方案：守住 ``CancellableChatOpenAI`` 的 ``_generate`` / ``_stream`` /
``_astream`` 这三个必经边界，向上回溯**项目内**调用帧，用
（文件相对路径, 函数名）映射出 kind。

成本：只读帧对象的 ``f_code`` 属性（文件名 + 函数名），不读源码行、
不触发任何 LLM / embedding / 网络调用。相对路径结果用 lru_cache 缓存，
热路径上每个帧只有一次字典查找。

标签基数：kind 收敛为 ``src/api/metrics.py:LLM_CALL_KINDS`` 的有限枚举，
未识别的一律归 ``other``。禁止把 query / tenant_id / 函数名直接做标签值。
"""

from __future__ import annotations

import functools
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from src.api.metrics import record_llm_call

# src 目录的绝对前缀，用于把项目帧与 site-packages / stdlib 帧分开。
# 容器内是 /app/src，本机是 C:\...\enterprise-agent\src，二者都能命中。
_SRC_ROOT = os.path.normcase(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

# ReAct 在 langgraph + langchain 内部会叠出很深的帧栈；
# 80 层足以覆盖，同时给异常深栈一个确定上界，避免无界回溯。
_MAX_FRAME_DEPTH = 80

# (文件相对路径, 函数名) -> kind，优先级高于文件级兜底。
# 取值依据（当前工作区实测行号）：
#   src/graph/nodes.py:845   router_node 直接 llm.invoke          -> intent
#   src/graph/nodes.py:1437  _direct_answer_without_retrieval     -> direct_no_retrieval
#   src/graph/nodes.py:1511  _direct_synthesize_with_docs         -> direct_synthesis
#   src/graph/nodes.py:2397  reflect_node 直接 reflect_llm.invoke -> reflect
# 注意同一个 _get_intent_llm() 实例被用于 intent / direct_no_retrieval /
# direct_synthesis 三种语义（nodes.py:80-91），所以**不能**按 LLM 实例区分，
# 只能按调用帧区分。
_FRAME_KIND = {
    ("graph/nodes.py", "router_node"): "intent",
    ("graph/nodes.py", "_direct_answer_without_retrieval"): "direct_no_retrieval",
    ("graph/nodes.py", "_direct_synthesize_with_docs"): "direct_synthesis",
    ("graph/nodes.py", "clarify_node"): "clarify",
    ("graph/nodes.py", "_generate_clarification_question"): "clarify",
    ("graph/nodes.py", "reflect_node"): "reflect",
}

# 文件级兜底：整个文件内的 LLM 调用语义一致时用。
# 用相对路径而非 basename，避免 src/api/metrics.py 与
# src/evaluation/metrics.py 这类同名文件互相误判。
_FILE_KIND = {
    "agent/agent.py": "react_turn",
    "rag/semantic_rewriter.py": "semantic_rewrite",
    "memory/short_term.py": "memory_summary",
    "evaluation/metrics.py": "llm_judge",
    "evaluation/ragas_adapter.py": "llm_judge",
    "graph/guardrails.py": "other",
    "rag/reranker.py": "other",
}

_explicit_kind: ContextVar[str | None] = ContextVar("llm_call_kind", default=None)


@contextmanager
def llm_call_kind(kind: str) -> Iterator[None]:
    """显式声明当前上下文内所有 LLM 调用的分类。

    优先级高于调用栈推断。当前**没有调用方**（本会话不修改 nodes.py），
    留给后续会话在图节点内做精确标注时使用，届时无需改动本模块。

    Args:
        kind: 期望的分类名，白名单外的值会在上报时被折叠为 other
    """
    token = _explicit_kind.set(kind)
    try:
        yield
    finally:
        _explicit_kind.reset(token)


@functools.lru_cache(maxsize=256)
def _rel_path(filename: str) -> str:
    """把帧的绝对文件名归一为相对 src 的 POSIX 路径；非项目帧返回空串。

    lru_cache 的依据：项目内 py 文件总数有限，帧路径高度重复，
    缓存后热路径不再重复做 normcase + relpath。
    """
    norm = os.path.normcase(filename)
    if not norm.startswith(_SRC_ROOT):
        return ""
    try:
        rel = os.path.relpath(norm, _SRC_ROOT)
    except ValueError:  # 跨盘符（Windows）时 relpath 会抛
        return ""
    return rel.replace(os.sep, "/")


def classify_llm_call() -> str:
    """回溯调用栈，返回本次 LLM 调用的 kind。

    Returns:
        契约内的 kind 名；无法识别时返回 ``"other"``。
    """
    explicit = _explicit_kind.get()
    if explicit:
        return explicit

    try:
        frame = sys._getframe(1)
    except ValueError:  # 帧不可用（极端场景）
        return "other"

    depth = 0
    while frame is not None and depth < _MAX_FRAME_DEPTH:
        rel = _rel_path(frame.f_code.co_filename)
        if rel:
            hit = _FRAME_KIND.get((rel, frame.f_code.co_name))
            if hit:
                return hit
            fallback = _FILE_KIND.get(rel)
            if fallback:
                return fallback
        frame = frame.f_back
        depth += 1
    return "other"


def observe_llm_call(start_perf: float) -> str:
    """在 LLM 调用边界上报一次调用（分类 + 计数 + 耗时分布）。

    Args:
        start_perf: 调用开始时 ``time.perf_counter()`` 的读数

    Returns:
        实际生效的 kind（可能被折叠为 other）
    """
    return record_llm_call(classify_llm_call(), time.perf_counter() - start_perf)
