"""S5 可用性层守门用例：Redis 故障时的分类降级契约。

守门铁律对齐：
1. 不 mock 被测代码所在层。这里只桩最外层依赖（Redis 客户端工厂
   ``_redis_from_url`` / 既有模块的 ``_get_redis``），被测函数本体真跑。
2. 用例先在旧代码上跑红，再落实现（证据见交接单）。
3. 断言不依赖 .env 配置值：Redis 一律用显式不可达地址或假客户端模拟。

Redis 用法分类（见交接单 §2）：纯缓存（短期记忆/注册表快照）、
持久待办队列（HITL pending）、分布式锁。
"""

from __future__ import annotations

import logging
import time
from typing import Any

import pytest
from src.api.metrics import render_metrics
from src.config import settings

# ---------------------------------------------------------------------------
# 工具：读取 Prometheus 文本口径下的 counter 值（与 S4 的 render_metrics 对齐）
# ---------------------------------------------------------------------------


def _counter_value(name: str, **labels: Any) -> int:
    """从 render_metrics() 文本里取指定 label 组合的 counter 值，缺省 0。"""
    pairs = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
    needle = f"{name}{{{pairs}}} "
    for line in render_metrics().splitlines():
        if line.startswith(needle):
            return int(float(line[len(needle) :]))
    return 0


class FakeRedis:
    """最外层依赖桩：只实现用例需要的 Redis 命令，记录调用轨迹。"""

    def __init__(self) -> None:
        self.strings: dict[str, str] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.calls: list[tuple] = []

    def ping(self) -> bool:
        self.calls.append(("ping",))
        return True

    def get(self, key: str) -> str | None:
        self.calls.append(("get", key))
        return self.strings.get(key)

    def setex(self, key: str, ttl: int, value: str) -> bool:
        self.calls.append(("setex", key, ttl))
        self.strings[key] = value
        return True

    def delete(self, key: str) -> int:
        self.calls.append(("delete", key))
        return 1 if self.strings.pop(key, None) is not None else 0

    def hset(self, key: str, field: str, value: str) -> int:
        self.calls.append(("hset", key, field))
        self.hashes.setdefault(key, {})[field] = value
        return 1

    def hdel(self, key: str, field: str) -> int:
        self.calls.append(("hdel", key, field))
        return 1 if self.hashes.get(key, {}).pop(field, None) is not None else 0

    def hgetall(self, key: str) -> dict[str, str]:
        self.calls.append(("hgetall", key))
        return dict(self.hashes.get(key, {}))

    def exists(self, key: str) -> bool:
        self.calls.append(("exists", key))
        return key in self.strings or key in self.hashes


@pytest.fixture(autouse=True)
def _isolate_redis_state():
    """每个用例前后重置进程级 Redis 可用性状态与内存兜底，避免互相污染。"""

    def _reset() -> None:
        try:
            from src.infrastructure import redis_availability as avail
        except Exception:  # 旧代码尚无该模块：守门用例要能在旧代码上跑红
            return
        avail.reset_redis_availability()
        avail.reset_process_state()

    _reset()
    yield
    _reset()


@pytest.fixture
def stub_redis_off(monkeypatch):
    """把三个既有 Redis 适配层的 ``_get_redis`` 桩成 None（模拟连接失败）。

    这是既有测试（tests/test_memory、tests/test_graph）已经在用的桩点，
    属于最外层依赖，不碰被测函数本体。
    """
    monkeypatch.setattr("src.memory.short_term._get_redis", lambda: None)
    monkeypatch.setattr("src.graph.hitl_manager._get_redis", lambda: None)
    monkeypatch.setattr("src.protocols.agent_registry._get_redis", lambda: None)


@pytest.fixture
def stub_redis_up(monkeypatch):
    """让共享适配层拿到一个可用的假客户端（Redis 首选路径不降级）。"""
    fake = FakeRedis()
    monkeypatch.setattr(
        "src.infrastructure.redis_availability._redis_from_url",
        lambda *a, **kw: fake,
    )
    return fake


# ---------------------------------------------------------------------------
# a) 纯缓存类：Redis 故障时请求正常返回，且跨实例仍能读到会话记忆
# ---------------------------------------------------------------------------


def test_short_term_memory_survives_redis_outage_across_instances(stub_redis_off):
    """Redis 挂掉时短期记忆写入不抛异常，且新实例能读到同进程兜底数据。

    旧代码：兜底只有对象自身的 ``_full_history``，新建实例读不到任何历史，
    ``get_window()`` 返回 []，进程内换实例即丢多轮上下文。
    """
    from src.memory.short_term import ShortTermMemory

    key = "s5-pure-cache-outage"
    stm = ShortTermMemory(session_id=key)
    stm.add_message("user", "F02 怎么处理")
    stm.add_message("assistant", "快门卡滞，执行两次快门校正")

    before = _counter_value(
        "agent_redis_degrade_total",
        use="session_memory",
        mode="memory_fallback",
    )

    restored = ShortTermMemory(session_id=key)
    window = restored.get_window()

    assert [m["content"] for m in window] == [
        "F02 怎么处理",
        "快门卡滞，执行两次快门校正",
    ]
    after = _counter_value(
        "agent_redis_degrade_total",
        use="session_memory",
        mode="memory_fallback",
    )
    assert after - before >= 1, "纯缓存兜底必须有降级计数（验收 c）"


def test_short_term_fallback_does_not_leak_across_sessions(stub_redis_off):
    """红线：降级路径不得放宽会话归属边界（A 会话记忆不得被 B 会话读到）。"""
    from src.memory.short_term import ShortTermMemory

    a = ShortTermMemory(session_id="s5-session-a")
    a.add_message("user", "A 的私有问题")

    b = ShortTermMemory(session_id="s5-session-b")
    assert b.get_window() == []


def test_fallback_cache_is_lru_bounded():
    """进程内兜底必须容量可控、按 LRU 淘汰，不能在 10G 容器里无限增长。"""
    from src.infrastructure.redis_availability import ProcessCache

    cache = ProcessCache(max_entries=2, ttl_seconds=60)
    cache.set("k1", "v1")
    cache.set("k2", "v2")
    assert cache.get("k1") == "v1"  # 命中 k1，使其成为最近使用
    cache.set("k3", "v3")  # 超限，应淘汰最久未用的 k2

    assert cache.get("k2") is None
    assert cache.get("k1") == "v1"
    assert cache.get("k3") == "v3"
    assert len(cache) == 2


def test_fallback_cache_respects_ttl():
    """兜底缓存必须有过期时间，避免旧会话数据长期驻留。"""
    from src.infrastructure.redis_availability import ProcessCache

    cache = ProcessCache(max_entries=8, ttl_seconds=0.05)
    cache.set("k", "v")
    assert cache.get("k") == "v"
    time.sleep(0.11)
    assert cache.get("k") is None


def test_redis_remains_first_choice_when_available(stub_redis_up):
    """红线：内存只是兜底，Redis 可用时必须走 Redis（不把内存版当默认）。"""
    from src.memory.short_term import ShortTermMemory

    session_id = "s5-redis-first"
    stm = ShortTermMemory(session_id=session_id)
    stm.add_message("user", "Redis 可用时走 Redis")

    assert (
        "setex",
        f"ea:stm:{session_id}",
        settings.short_term_ttl,
    ) in stub_redis_up.calls

    restored = ShortTermMemory(session_id=session_id)
    assert [m["content"] for m in restored.get_window()] == ["Redis 可用时走 Redis"]


def test_memory_manager_pool_is_lru_bounded(stub_redis_off):
    """会话对象池也必须封顶：Redis 不在时不能在进程里无限堆会话。"""
    from src.memory.manager import _STM_POOL_MAX_ENTRIES, MemoryManager

    manager = MemoryManager()
    for i in range(_STM_POOL_MAX_ENTRIES + 5):
        manager.get_short_term(f"s5-pool-{i}")

    assert len(manager._stm_pool) == _STM_POOL_MAX_ENTRIES
    assert "s5-pool-0" not in manager._stm_pool
    assert f"s5-pool-{_STM_POOL_MAX_ENTRIES + 4}" in manager._stm_pool


def test_agent_registry_records_degrade_when_redis_down(stub_redis_off):
    """注册表是纯缓存类：Redis 不在时仍可注册，并计入降级指标。"""
    from src.protocols.agent_registry import AgentRegistry

    registry = AgentRegistry()
    before = _counter_value(
        "agent_redis_degrade_total",
        use="agent_registry",
        mode="memory_fallback",
    )
    try:
        registry.register(
            agent_id="s5-test-agent",
            name="S5 测试 Agent",
            description="仅用于降级计数验证",
            url="http://127.0.0.1:9/agent",
        )
        after = _counter_value(
            "agent_redis_degrade_total",
            use="agent_registry",
            mode="memory_fallback",
        )
        assert after - before >= 1
        assert registry.get("s5-test-agent") is not None
    finally:
        registry.unregister("s5-test-agent")


# ---------------------------------------------------------------------------
# b) 持久待办队列（HITL pending）：Redis 故障时显式失败，不静默丢
# ---------------------------------------------------------------------------


async def test_hitl_pending_write_reports_failure_when_redis_down(
    stub_redis_off, caplog
):
    """Redis 挂掉时 add_pending 必须返回 False（显式失败），并留 ERROR 日志。

    旧代码：``add_pending`` 返回 None，写 Redis 失败只留 warning/debug，
    调用方无从判断「转人工任务没进待办队列」，重启即静默丢消息。
    """
    from src.graph.hitl_manager import HITLManager

    manager = HITLManager()
    before = _counter_value(
        "agent_redis_degrade_total",
        use="hitl_pending",
        mode="explicit_fail",
    )

    with caplog.at_level(logging.ERROR, logger="src.graph.hitl_manager"):
        persisted = await manager.add_pending(
            "t-redis-down", {"type": "approval"}, session_id="s1", user_id="u1"
        )

    assert persisted is False, "Redis 不可用时必须显式告知持久化失败"
    assert any(
        record.levelno >= logging.ERROR and "未持久化" in record.getMessage()
        for record in caplog.records
    )
    # 进程内仍要能继续处理（不能让转人工本身失败）
    assert await manager.get_task("t-redis-down") is not None

    after = _counter_value(
        "agent_redis_degrade_total",
        use="hitl_pending",
        mode="explicit_fail",
    )
    assert after - before >= 1, "显式降级必须有降级计数（验收 c）"


async def test_hitl_pending_persists_into_redis_when_available(monkeypatch):
    """Redis 可用时待办任务必须真正写进 Redis Hash，并返回 True。"""
    from src.graph.hitl_manager import HITLManager

    fake = FakeRedis()
    monkeypatch.setattr("src.graph.hitl_manager._get_redis", lambda: fake)

    manager = HITLManager()
    persisted = await manager.add_pending("t-redis-up", {"type": "approval"})

    assert persisted is True
    assert ("hset", "ea:hitl:pending", "t-redis-up") in fake.calls
    assert "t-redis-up" in fake.hashes["ea:hitl:pending"]


# ---------------------------------------------------------------------------
# 分布式锁：单副本下降级为进程内锁，互斥语义不能丢
# ---------------------------------------------------------------------------


def test_lock_falls_back_to_process_lock_when_redis_down():
    """Redis 不可用时 acquire 不能一律返回 False（否则索引更新等被静默跳过）。"""
    from src.infrastructure.redis_lock import RedisLock

    # 显式不可达地址，避免依赖 .env 里的 redis_url
    lock1 = RedisLock("lock:test:s5", ttl=5, redis_url="redis://127.0.0.1:6399/0")
    lock2 = RedisLock("lock:test:s5", ttl=5, redis_url="redis://127.0.0.1:6399/0")

    before = _counter_value(
        "agent_redis_degrade_total", use="lock", mode="process_lock"
    )
    assert lock1.acquire(blocking=False) is True
    # 同进程内同一把锁必须仍互斥
    assert lock2.acquire(blocking=False) is False

    assert lock1.release() is True
    assert lock2.acquire(blocking=False) is True
    lock2.release()

    after = _counter_value("agent_redis_degrade_total", use="lock", mode="process_lock")
    assert after - before >= 1, "锁降级必须有降级计数（验收 c）"


# ---------------------------------------------------------------------------
# 连接风暴抑制：Redis 挂死时不能每次调用都付连接超时
# ---------------------------------------------------------------------------


def test_breaker_avoids_repeated_connect_attempts(monkeypatch):
    """一次失败后在冷却窗口内直接短路，避免每条消息都阻塞连接超时。"""
    from src.infrastructure import redis_availability as avail

    attempts = {"n": 0}

    def _boom(*args, **kwargs):
        attempts["n"] += 1
        raise TimeoutError("redis hung (simulated)")

    monkeypatch.setattr(avail, "_redis_from_url", _boom)

    assert avail.get_redis_client(use="session_memory") is None
    assert avail.get_redis_client(use="session_memory") is None
    assert avail.get_redis_client(use="hitl_pending") is None

    assert attempts["n"] == 1
    assert avail.redis_marked_down() is True
