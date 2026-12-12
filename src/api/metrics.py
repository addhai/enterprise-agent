"""
API 监控指标 — Prometheus /metrics 端点

提供:
  - 请求计数 (按 service + endpoint + method + status)
  - 请求延迟 Histogram（真实 bucket，支持 histogram_quantile）
  - LLM 调用计数 / 成功计数 / token 用量
  - WebSocket 活跃连接数
  - RAG 检索延迟
  - Agent 注册中心状态

设计说明
--------
不依赖 prometheus_client 库（保持零额外依赖），但输出严格遵循
Prometheus text exposition format，Grafana / Prometheus 可直接消费。

Histogram 使用**累积桶计数**而非保存原始样本：
  - 保存原始样本会随请求量无限增长（内存泄漏）
  - 累积桶是 Prometheus 官方 histogram 的标准实现方式
  - 输出 _bucket{le="..."} / _sum / _count 三件套，
    histogram_quantile() 才能计算 P50/P95/P99
"""

from __future__ import annotations

import os
import threading
import time

# ---- 轻量级 Prometheus 指标（不依赖 prometheus_client 库）----

# 服务标识：多副本/多服务部署时区分指标来源（api / ws / rag）
# Grafana 面板通过 {service="api"} 过滤，缺这个 label 面板会跨服务混算
SERVICE_NAME = os.getenv("SERVICE_NAME", "api")

# 默认延迟分桶（秒）—— 覆盖 5ms ~ 10s，适配 API 与 RAG 检索场景
DEFAULT_BUCKETS: tuple = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)

# LLM 单次生成专用分桶（秒）。
# DEFAULT_BUCKETS 上限仅 10s，而 CPU 上单次生成实测 129.9~139.2s
# （CURRENT.md:49），套用默认桶会让全部样本落进 +Inf，
# histogram_quantile() 只能返回桶上界 10s，P50/P95 完全失真。
# 这组桶覆盖 1s ~ 600s，并对 120~180s 的主力区间加密，
# 使「一次调用 vs 一次检索」的量级差在图上可读。
LLM_DURATION_BUCKETS: tuple = (
    1.0,
    5.0,
    10.0,
    30.0,
    60.0,
    90.0,
    120.0,
    150.0,
    180.0,
    240.0,
    300.0,
    420.0,
    600.0,
)

_lock = threading.Lock()

_counts: dict[str, int] = {}
_gauges: dict[str, float] = {}
# histogram key -> {"buckets": [count...], "sum": float, "count": int}
_histograms: dict[str, dict] = {}


def _key(name: str, labels: dict | None = None) -> str:
    """生成 metric key，label 按字母序排列保证同一组合只有一个 key"""
    if not labels:
        return name
    pairs = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
    return f"{name}{{{pairs}}}"


def _split_key(k: str) -> tuple:
    """把 'name{a="1"}' 拆成 ('name', '{a="1"}')；无 label 时后者为空串"""
    if "{" in k:
        base, rest = k.split("{", 1)
        return base, "{" + rest
    return k, ""


def _merge_labels(label_str: str, extra: str) -> str:
    """向已有 label 串中追加一个 label（用于 histogram 的 le=）"""
    if not label_str:
        return "{" + extra + "}"
    return label_str[:-1] + "," + extra + "}"


def counter_inc(name: str, labels: dict | None = None, value: int = 1):
    """计数器累加"""
    k = _key(name, labels)
    with _lock:
        _counts[k] = _counts.get(k, 0) + value


def histogram_observe(
    name: str,
    value: float,
    labels: dict | None = None,
    buckets: tuple | None = None,
):
    """Histogram 记录一次观测值（累积桶，内存恒定）

    Args:
        name: 指标名
        value: 观测值
        labels: 标签字典
        buckets: 自定义分桶上界（必须升序）。缺省用 DEFAULT_BUCKETS。
            不同指标可用不同桶；桶上界随观测值一并存入，
            render_metrics 依据各自 bounds 输出，不会错位。
    """
    bounds = tuple(buckets) if buckets else DEFAULT_BUCKETS
    k = _key(name, labels)
    with _lock:
        h = _histograms.get(k)
        if h is None:
            h = {
                "buckets": [0] * len(bounds),
                "sum": 0.0,
                "count": 0,
                "bounds": bounds,
            }
            _histograms[k] = h
        for i, upper in enumerate(bounds):
            if value <= upper:
                h["buckets"][i] += 1
        h["sum"] += value
        h["count"] += 1


def gauge_set(name: str, value: float, labels: dict | None = None):
    """Gauge 设置"""
    k = _key(name, labels)
    with _lock:
        _gauges[k] = value


def gauge_inc(name: str, value: float = 1, labels: dict | None = None):
    """Gauge 累加"""
    k = _key(name, labels)
    with _lock:
        _gauges[k] = _gauges.get(k, 0) + value


def gauge_dec(name: str, value: float = 1, labels: dict | None = None):
    """Gauge 递减"""
    k = _key(name, labels)
    with _lock:
        _gauges[k] = _gauges.get(k, 0) - value


def reset_metrics():
    """清空所有指标（仅供测试使用）"""
    with _lock:
        _counts.clear()
        _gauges.clear()
        _histograms.clear()


# ---- LLM 调用与 Token 用量 ----
# 输出示例：llm_tokens_total{model="qwen-plus",type="prompt",tenant="t1"} 12345


def record_llm_tokens(
    model: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    tenant_id: str = "default",
    success: bool = True,
):
    """记录一次 LLM 调用的 token 消耗与调用结果

    Args:
        model: 模型名（如 qwen-plus / qwen-max）
        prompt_tokens: 输入 token 数
        completion_tokens: 输出 token 数
        tenant_id: 租户 ID（用于按租户统计成本）
        success: 本次调用是否成功（用于计算成功率 SLO）
    """
    if prompt_tokens > 0:
        counter_inc(
            "llm_tokens_total",
            {"model": model, "type": "prompt", "tenant": tenant_id},
            prompt_tokens,
        )
    if completion_tokens > 0:
        counter_inc(
            "llm_tokens_total",
            {"model": model, "type": "completion", "tenant": tenant_id},
            completion_tokens,
        )
    # 总调用次数 +1
    counter_inc("llm_calls_total", {"model": model, "tenant": tenant_id})
    # 成功调用单独计数：成功率 = llm_calls_success_total / llm_calls_total
    if success:
        counter_inc("llm_calls_success_total", {"model": model, "tenant": tenant_id})


def record_rag_search(
    duration_seconds: float, backend: str = "unknown", hit: bool = True
):
    """记录一次 RAG 检索的耗时与命中情况

    Grafana「RAG Search Latency」面板依赖 rag_search_duration_seconds_bucket。
    """
    histogram_observe(
        "rag_search_duration_seconds", duration_seconds, {"backend": backend}
    )
    counter_inc("rag_search_total", {"backend": backend, "hit": str(hit).lower()})


# ---- Agent 答案路径与 LLM 调用可观测性（S4 观测层）----
# 契约 C2：answer_path 合法枚举只有 5 个值，任何新增指标必须复用这 5 个值做标签。
# 权威取值点（当前工作区实测行号，HEAD 快照为 1375/1532/1556/2050/244）：
#   src/graph/nodes.py:1427 / 1455  direct_no_retrieval
#   src/graph/nodes.py:1558          direct_synthesis
#   src/graph/nodes.py:1715          topic_guard
#   src/graph/nodes.py:1739          small_talk
#   src/graph/nodes.py:2233          react_agent
ANSWER_PATHS: tuple = (
    "direct_synthesis",
    "react_agent",
    "topic_guard",
    "small_talk",
    "direct_no_retrieval",
)

# LLM 调用分类白名单。
# kind 值由调用栈推断得到，若不收敛为有限枚举，函数名/文件名会直接灌进标签，
# 制造高基数 label 撑爆 Prometheus。未识别的一律归 other。
LLM_CALL_KINDS: tuple = (
    "intent",
    "direct_synthesis",
    "direct_no_retrieval",
    "reflect",
    "react_turn",
    "llm_judge",
    "semantic_rewrite",
    "clarify",
    "memory_summary",
    "other",
)

LLM_CALLS_METRIC = "agent_llm_calls_total"
LLM_DURATION_METRIC = "agent_llm_call_duration_seconds"
ANSWER_PATH_METRIC = "agent_answer_path_total"


def record_llm_call(kind: str, duration_seconds: float) -> str:
    """记录一次 LLM 调用（次数计数 + 耗时分布）

    零成本保证：只做字典累加，不触发任何 LLM / embedding / 网络调用。
    标签只用 kind 一个维度，tenant 不逐值打标（避免高基数），
    需要租户维度时在 Prometheus 侧按其他指标做聚合。

    Args:
        kind: 调用分类，白名单外的值会被折叠为 "other"
        duration_seconds: 本次调用耗时（秒），负值按 0 处理

    Returns:
        实际生效的 kind（可能被折叠）
    """
    safe = kind if kind in LLM_CALL_KINDS else "other"
    counter_inc(LLM_CALLS_METRIC, {"kind": safe})
    histogram_observe(
        LLM_DURATION_METRIC,
        max(0.0, float(duration_seconds)),
        {"kind": safe},
        LLM_DURATION_BUCKETS,
    )
    return safe


def record_answer_path(path: str | None) -> str | None:
    """记录一次问答的答案合成路径

    契约 C2 之外的值直接丢弃，不给指标制造非法标签。

    Args:
        path: state 中的 answer_path

    Returns:
        实际记录的值；非法或为空时返回 None
    """
    if not path or path not in ANSWER_PATHS:
        return None
    counter_inc(ANSWER_PATH_METRIC, {"path": path})
    return path


# ---- Metrics 渲染 ----


def render_metrics() -> str:
    """渲染 Prometheus text exposition format 输出"""
    lines: list[str] = []

    with _lock:
        counts = dict(_counts)
        gauges = dict(_gauges)
        histograms = {
            k: {**v, "buckets": list(v["buckets"])} for k, v in _histograms.items()
        }

    # Counters —— 同名指标的 TYPE 行只输出一次（Prometheus 规范要求）
    emitted_types = set()
    for k, v in sorted(counts.items()):
        base, _ = _split_key(k)
        if base not in emitted_types:
            lines.append(f"# TYPE {base} counter")
            emitted_types.add(base)
        lines.append(f"{k} {v}")

    # answer_path 预注册：契约 C2 的 5 个值必须全部可被 Prometheus 查询到，
    # 即使某条路径尚未发生过。缺这一段时，未走过的路径在指标里根本不存在，
    # Grafana 面板出现空序列，且该路径首次发生时 rate() 会漏算增量起点。
    if ANSWER_PATH_METRIC not in emitted_types:
        lines.append(f"# TYPE {ANSWER_PATH_METRIC} counter")
        emitted_types.add(ANSWER_PATH_METRIC)
    for p in ANSWER_PATHS:
        pk = _key(ANSWER_PATH_METRIC, {"path": p})
        if pk not in counts:
            lines.append(f"{pk} 0")

    # Histograms —— 输出 _bucket / _sum / _count 三件套
    for k, h in sorted(histograms.items()):
        base, label_str = _split_key(k)
        if base not in emitted_types:
            lines.append(f"# TYPE {base} histogram")
            emitted_types.add(base)
        # 每个 histogram 携带自己的 bounds；老数据缺 bounds 时回落默认桶
        bounds = tuple(h.get("bounds") or DEFAULT_BUCKETS)
        for i, upper in enumerate(bounds):
            cumulative = h["buckets"][i]
            le_labels = _merge_labels(label_str, f'le="{upper}"')
            lines.append(f"{base}_bucket{le_labels} {cumulative}")
        # +Inf 桶等于总观测数，Prometheus 规范强制要求
        inf_labels = _merge_labels(label_str, 'le="+Inf"')
        lines.append(f"{base}_bucket{inf_labels} {h['count']}")
        lines.append(f"{base}_sum{label_str} {h['sum']:.6f}")
        lines.append(f"{base}_count{label_str} {h['count']}")

    # Gauges
    for k, v in sorted(gauges.items()):
        base, _ = _split_key(k)
        if base not in emitted_types:
            lines.append(f"# TYPE {base} gauge")
            emitted_types.add(base)
        lines.append(f"{k} {v:.6f}")

    return "\n".join(lines) + "\n"


# ---- ASGI 中间件 ----


class MetricsMiddleware:
    """纯 ASGI 中间件：自动收集 HTTP 请求指标

    注意（历史 bug）：
      1. 原实现缺少 __init__(self, app)，self.app 不存在，实例化即不可用；
      2. 原实现对非 http scope 直接 return 而不转发，会让 WebSocket 与
         lifespan 事件全部失效。二者叠加导致该中间件从未被挂载。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        # 非 HTTP 流量（websocket / lifespan）必须原样转发，否则整个应用挂掉
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.time()
        status_code = 500
        path = scope.get("path", "/")
        method = scope.get("method", "GET")

        async def send_wrapper(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.time() - start
            endpoint = _normalize_path(path)
            counter_inc(
                "http_requests_total",
                {
                    "service": SERVICE_NAME,
                    "endpoint": endpoint,
                    "status": str(status_code),
                    "method": method,
                },
            )
            histogram_observe(
                "http_request_duration_seconds",
                elapsed,
                {"service": SERVICE_NAME, "endpoint": endpoint, "method": method},
            )


_UUID_RE = None


def _normalize_path(path: str) -> str:
    """将动态路径参数标准化，避免高基数 label 撑爆 Prometheus

    /api/v1/tickets/9f8e7d6c-1234-... → /tickets/:uuid
    """
    global _UUID_RE
    if _UUID_RE is None:
        import re

        _UUID_RE = re.compile(
            r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
        )
    import re

    path = re.sub(r"/api/v\d+/", "/", path)
    path = _UUID_RE.sub("/:uuid", path)
    # 纯数字 ID 段同样折叠，防止 label 基数爆炸
    path = re.sub(r"/\d+(?=/|$)", "/:id", path)
    return path or "/"


async def metrics_endpoint():
    """Prometheus /metrics 端点"""
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(render_metrics(), media_type="text/plain; charset=utf-8")
