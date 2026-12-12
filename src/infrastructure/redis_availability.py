"""S5 可用性层：Redis 降级契约与进程内兜底。

为什么要这一层
--------------
Redis 在单副本部署里承担的是「缓存 + 会话态 + 待办队列 + 锁」，**不是**数据源。
但旧代码有三个问题，让 Redis 故障直接拖垮服务：

1. 连接没有上限。三处 ``from_url + ping()`` 都没设 ``socket_connect_timeout`` /
   ``socket_timeout``，Redis 进程挂死（而非拒绝连接）时命令会无限等待，
   工作线程被拖住，聊天请求表现为「服务不可用」。
2. 失败不记忆。每条消息都要重新 ``from_url + ping``，Redis 不可用时每次请求
   都付一次连接超时（容器内是跨容器 TCP，不是本机回环）。
3. 兜底无容量。短期记忆的进程内兜底只活在对象自身，新实例读不到；
   注册表/HITL 只有内存字典，没有 LRU/TTL，10G 容器里会随会话数增长。

本模块只提供「契约与工具」，不改变业务首选路径：
    - Redis 仍然首选；只有连接失败时才走进程内兜底；
    - 所有降级都打 ``agent_redis_degrade_total{use,mode}`` 计数（口径对齐 S4：
      标签是有限白名单，未知值折叠为 other，禁止把 key/线程名灌进 label）；
    - 降级不碰任何权限/归属判断（这些判断不在本层，也不在本层调用链上）。

Redis 用法分类（2026-12-13 grep 实测，证据见交接单）
----------------------------------------------------
纯缓存           src/memory/short_term.py            use=session_memory
纯缓存           src/protocols/agent_registry.py      use=agent_registry
持久待办队列     src/graph/hitl_manager.py            use=hitl_pending
分布式锁         src/infrastructure/redis_lock.py     use=lock
只读探活         src/api/config_center.py             （本层不改，探活本身允许失败）
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections import OrderedDict
from typing import Any

from src.api.metrics import counter_inc
from src.config import settings

logger = logging.getLogger(__name__)

# ---- 指标契约（与 S4 对齐：有限标签枚举）----
REDIS_DEGRADE_METRIC = "agent_redis_degrade_total"
REDIS_UNAVAILABLE_METRIC = "agent_redis_unavailable_total"

REDIS_USES: tuple[str, ...] = (
    "session_memory",
    "agent_registry",
    "hitl_pending",
    "lock",
    "health_probe",
    "other",
)
REDIS_DEGRADE_MODES: tuple[str, ...] = (
    "memory_fallback",
    "explicit_fail",
    "process_lock",
    "other",
)

# ---- 连接预算 ----
# 1s 是「跨容器 TCP 建连 + PING」的合理上限：超过就说明 Redis 侧有问题，
# 必须立刻失败并进入冷却，不能让聊天工作线程陪着等。
DEFAULT_CONNECT_TIMEOUT_SECONDS = 1.0
DEFAULT_COMMAND_TIMEOUT_SECONDS = 1.0
# 失败后的冷却窗口：窗口内所有调用直接短路，不再尝试建连。
DEFAULT_COOLDOWN_SECONDS = 15.0
# 同一 (use, mode) 的降级日志最多每 60s 打一条，避免每条消息刷屏。
DEGRADE_LOG_INTERVAL_SECONDS = 60.0


class RedisUnavailableError(RuntimeError):
    """Redis 不可用且该用途不允许静默降级（如持久待办队列）。"""


# ---------------------------------------------------------------------------
# 进程级可用性状态（冷却熔断）
# ---------------------------------------------------------------------------

_state_lock = threading.RLock()
_client: Any | None = None
_down_until: float = 0.0
_connect_attempts: int = 0
_last_log_at: dict[tuple[str, str], float] = {}


def _redis_from_url(url: str, **kwargs: Any) -> Any:
    """唯一的建连出口（测试在此桩最外层依赖，不碰被测逻辑）。"""
    import redis as _redis_mod

    return _redis_mod.from_url(url, **kwargs)


def _safe_use(use: str) -> str:
    return use if use in REDIS_USES else "other"


def _safe_mode(mode: str) -> str:
    return mode if mode in REDIS_DEGRADE_MODES else "other"


def _log_throttled(use: str, mode: str, message: str, *args: Any) -> None:
    now = time.monotonic()
    key = (use, mode)
    with _state_lock:
        last = _last_log_at.get(key, 0.0)
        if now - last < DEGRADE_LOG_INTERVAL_SECONDS:
            return
        _last_log_at[key] = now
    logger.warning(message, *args)


def record_degrade(use: str, mode: str) -> None:
    """记录一次「走了兜底」的降级操作（验收 c 的指标来源）。

    Args:
        use: 用途白名单值，未知折叠为 other
        mode: 降级模式白名单值，未知折叠为 other
    """
    safe_use, safe_mode = _safe_use(use), _safe_mode(mode)
    counter_inc(REDIS_DEGRADE_METRIC, {"use": safe_use, "mode": safe_mode})
    _log_throttled(
        safe_use,
        safe_mode,
        "Redis 降级：use=%s mode=%s（Redis 仍为首选，本次走进程内兜底）",
        safe_use,
        safe_mode,
    )


def _record_unavailable(use: str, exc: BaseException | None = None) -> None:
    counter_inc(REDIS_UNAVAILABLE_METRIC, {"use": _safe_use(use)})
    _log_throttled(
        _safe_use(use),
        "unavailable",
        "Redis 不可用（use=%s）：%s: %s",
        _safe_use(use),
        type(exc).__name__ if exc else "Unknown",
        exc,
    )


def mark_redis_down(use: str, exc: BaseException | None = None) -> None:
    """进入冷却窗口：后续调用在窗口内直接短路，不再尝试建连。"""
    global _client, _down_until
    with _state_lock:
        _client = None
        _down_until = time.monotonic() + DEFAULT_COOLDOWN_SECONDS
    _record_unavailable(use, exc)


def mark_redis_up() -> None:
    """标记 Redis 恢复（成功建连后由 get_redis_client 内部调用）。"""
    global _down_until
    with _state_lock:
        _down_until = 0.0


def redis_marked_down() -> bool:
    with _state_lock:
        return time.monotonic() < _down_until


def reset_redis_availability() -> None:
    """测试/运维复位：清空客户端缓存与冷却状态。"""
    global _client, _down_until, _connect_attempts
    with _state_lock:
        _client = None
        _down_until = 0.0
        _connect_attempts = 0
        _last_log_at.clear()


def connect_attempts() -> int:
    """本进程真实发起过的建连次数（供运维/测试观察熔断是否生效）。"""
    with _state_lock:
        return _connect_attempts


def get_redis_client(*, use: str = "other", url: str | None = None) -> Any | None:
    """获取可用的 Redis 客户端；不可用时返回 None（调用方决定兜底方式）。

    - 默认 URL：进程级单例 + 失败冷却，避免连接风暴；
    - 显式传入与 settings 不同的 URL（如运维脚本/测试）：即用即连，不污染默认状态。
    """
    global _client, _connect_attempts, _down_until

    target = url or settings.redis_url
    custom = url is not None and url != settings.redis_url

    if custom:
        try:
            with _state_lock:
                _connect_attempts += 1
            client = _redis_from_url(target, **_client_kwargs())
            client.ping()
            return client
        except Exception as exc:
            _record_unavailable(use, exc)
            return None

    with _state_lock:
        if _client is not None:
            return _client
        if time.monotonic() < _down_until:
            return None
        _connect_attempts += 1
        try:
            client = _redis_from_url(target, **_client_kwargs())
            client.ping()
        except Exception as exc:
            _down_until = time.monotonic() + DEFAULT_COOLDOWN_SECONDS
            _client = None
            _record_unavailable(use, exc)
            return None
        _client = client
        _down_until = 0.0
        return client


def _client_kwargs() -> dict[str, Any]:
    return {
        "decode_responses": True,
        # protocol=2 兼容 Redis 3.x（旧版 Windows Redis 不支持 HELLO/RESP3）
        "protocol": 2,
        "socket_connect_timeout": DEFAULT_CONNECT_TIMEOUT_SECONDS,
        "socket_timeout": DEFAULT_COMMAND_TIMEOUT_SECONDS,
    }


# ---------------------------------------------------------------------------
# 进程内 LRU + TTL 缓存（纯缓存类用途的兜底）
# ---------------------------------------------------------------------------


class ProcessCache:
    """容量受限、按 LRU 淘汰、带 TTL 的进程内缓存。

    只兜底「Redis 挂掉的这段时间」，不是持久层：进程退出即消失。
    容量上限保证在 10G 容器里不会随会话数无界增长。
    """

    def __init__(self, max_entries: int = 512, ttl_seconds: float = 3600.0):
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self._max_entries = int(max_entries)
        self._ttl = float(ttl_seconds)
        self._store: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> str | None:
        now = time.monotonic()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return None
            expires_at, value = item
            if expires_at <= now:
                del self._store[key]
                return None
            self._store.move_to_end(key)
            return value

    def set(self, key: str, value: str, ttl_seconds: float | None = None) -> None:
        ttl = self._ttl if ttl_seconds is None else float(ttl_seconds)
        expires_at = time.monotonic() + ttl
        with self._lock:
            if key in self._store:
                del self._store[key]
            while len(self._store) >= self._max_entries:
                self._store.popitem(last=False)
            self._store[key] = (expires_at, value)

    def delete(self, key: str) -> bool:
        with self._lock:
            return self._store.pop(key, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


# ---------------------------------------------------------------------------
# 进程内锁（单副本部署下分布式锁的降级方向）
# ---------------------------------------------------------------------------


class ProcessLockRegistry:
    """进程内互斥锁表：owner + TTL 语义对齐 Redis SET NX EX。

    仅用于**单副本**部署：多副本时各进程各自持锁，互斥语义失效。
    当前 compose 只有 1 个 app 副本（deploy/prod/docker-compose.prod.yml），
    所以这里是安全的；一旦扩到多副本，必须改回 Redis 或 PG advisory lock。
    """

    def __init__(self) -> None:
        self._entries: dict[str, tuple[str, float]] = {}
        self._mutex = threading.Lock()

    def try_acquire(self, key: str, owner: str, ttl: float) -> bool:
        now = time.monotonic()
        with self._mutex:
            entry = self._entries.get(key)
            if entry is not None and entry[1] > now and entry[0] != owner:
                return False
            self._entries[key] = (owner, now + ttl)
            return True

    def renew(self, key: str, owner: str, ttl: float) -> bool:
        now = time.monotonic()
        with self._mutex:
            entry = self._entries.get(key)
            if entry is None or entry[0] != owner:
                return False
            self._entries[key] = (owner, now + ttl)
            return True

    def release(self, key: str, owner: str) -> bool:
        with self._mutex:
            entry = self._entries.get(key)
            if entry is None:
                return True
            if entry[0] != owner:
                return False
            del self._entries[key]
            return True

    def is_locked(self, key: str) -> bool:
        now = time.monotonic()
        with self._mutex:
            entry = self._entries.get(key)
            if entry is None:
                return False
            if entry[1] <= now:
                del self._entries[key]
                return False
            return True

    def force_release(self, key: str) -> bool:
        with self._mutex:
            return self._entries.pop(key, None) is not None

    def clear(self) -> None:
        with self._mutex:
            self._entries.clear()


_PROCESS_LOCKS = ProcessLockRegistry()


def process_lock_registry() -> ProcessLockRegistry:
    return _PROCESS_LOCKS


def reset_process_state() -> None:
    """测试/运维复位：清空进程内锁表与短期记忆兜底缓存。"""
    _PROCESS_LOCKS.clear()
    # 仅测试/运维路径调用，模块尚未导入时忽略（避免为复位制造循环导入）
    with contextlib.suppress(Exception):
        from src.memory import short_term as _short_term

        _short_term.reset_fallback_cache()
