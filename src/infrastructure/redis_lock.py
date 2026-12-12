"""
Redis 分布式锁 — 用于知识库索引更新、记忆去重、租户配额扣减

使用方式:
    from src.infrastructure.redis_lock import RedisLock

    lock = RedisLock("lock:index:kb_001", ttl=60)
    if lock.acquire():
        try:
            # ... 临界区操作 ...
        finally:
            lock.release()

    # 或上下文管理器:
    with RedisLock("lock:memory:session_123:round_5", ttl=30) as acquired:
        if acquired:
            # ... 执行去重操作 ...

S5 降级方向（重要）:
    Redis 不可用时，锁降级为**进程内锁**（owner + TTL 语义对齐 SET NX EX）。
    这只在**单副本**部署下等价：多副本时各进程各自持锁，互斥语义失效。
    当前 compose 只有 1 个 app 副本（deploy/prod/docker-compose.prod.yml），
    所以安全；一旦扩到多副本，必须改回 Redis 高可用或 PG advisory lock。
    旧行为是 acquire 一律返回 False —— 调用方会把「没拿到锁」当「别人在改」，
    索引更新/去重被静默跳过，故障被藏起来。
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Optional

import redis

from src.config import settings
from src.infrastructure.redis_availability import (
    RedisUnavailableError,
    get_redis_client,
    mark_redis_down,
    process_lock_registry,
    record_degrade,
)

logger = logging.getLogger(__name__)

# 锁 Key 前缀常量
LOCK_PREFIX = "lock:"
LOCK_INDEX = f"{LOCK_PREFIX}index:"           # 知识库索引更新锁
LOCK_MEMORY = f"{LOCK_PREFIX}memory:"          # 长期记忆去重锁
LOCK_QUOTA = f"{LOCK_PREFIX}quota:"            # 租户配额锁
LOCK_RATE = f"{LOCK_PREFIX}rate:"             # 分布式限流锁

# 默认 TTL（秒）
DEFAULT_TTL = 30


class RedisLock:
    """基于 Redis SET NX EX 的轻量级分布式锁

    特性:
        - 自动续期（renew_interval 秒刷新一次）
        - 锁持有者标识（防止误释放）
        - 上下文管理器支持
        - 非阻塞模式（acquire=False 时立即返回）
        - 重试模式（retry_times + retry_delay）

    不适用于:
        - 严格 CP 场景（Redis 是 AP）— 用 PG advisory lock
        - 长时间持锁（TTL 默认 30s）
    """

    def __init__(
        self,
        lock_key: str,
        ttl: int = DEFAULT_TTL,
        redis_url: str = "",
        auto_renew: bool = True,
        renew_interval: float = 0.7,  # TTL * 0.7 秒续期
    ):
        self.lock_key = lock_key
        self.ttl = ttl
        self.auto_renew = auto_renew
        self.renew_interval = max(renew_interval * ttl, 1.0)

        self._owner_id = f"{uuid.uuid4().hex[:12]}-{int(time.time())}"
        self._client: Optional[redis.Redis] = None
        self._redis_url = redis_url or settings.redis_url
        self._acquired = False
        # True = 当前持有的是进程内降级锁，不是 Redis 锁
        self._using_process_lock = False

    # ------------------------------------------------------------------
    # 连接
    # ------------------------------------------------------------------

    @property
    def client(self) -> redis.Redis:
        if self._client is None:
            target = None if self._redis_url == settings.redis_url else self._redis_url
            client = get_redis_client(use="lock", url=target)
            if client is None:
                raise RedisUnavailableError(
                    f"Redis unavailable for lock '{self.lock_key}'"
                )
            self._client = client
        return self._client

    def _handle_connection_failure(self, exc: BaseException) -> None:
        """连接失败时进入冷却；显式自定义 URL 不污染默认 Redis 的可用性状态。"""
        if self._redis_url == settings.redis_url:
            mark_redis_down("lock", exc)

    # ------------------------------------------------------------------
    # 获取 / 释放
    # ------------------------------------------------------------------

    def acquire(
        self,
        blocking: bool = False,
        retry_times: int = 3,
        retry_delay: float = 0.1,
    ) -> bool:
        """获取分布式锁（Redis 不可用时降级为进程内锁）

        Args:
            blocking: True=阻塞等待直到获取锁, False=未获取立即返回
            retry_times: 最大重试次数
            retry_delay: 重试间隔 (秒)

        Returns:
            True=获取成功（Redis 锁或进程内降级锁）, False=锁被他人持有
        """
        if self._acquired:
            return True

        for attempt in range(retry_times):
            try:
                acquired = self.client.set(
                    self.lock_key,
                    self._owner_id,
                    nx=True,     # 仅当 key 不存在时设置
                    ex=self.ttl,  # 过期时间
                )
                if acquired:
                    self._acquired = True
                    logger.debug("Lock acquired: %s (owner=%s, ttl=%ds)",
                                 self.lock_key, self._owner_id, self.ttl)
                    return True

                if not blocking:
                    logger.debug("Lock not acquired (held by another): %s", self.lock_key)
                    return False

                time.sleep(retry_delay)

            except RedisUnavailableError as e:
                logger.warning("Redis 不可用，锁降级为进程内锁：%s (%s)",
                               self.lock_key, e)
                return self._acquire_process_lock(blocking, retry_times, retry_delay)
            except (redis.ConnectionError, redis.TimeoutError) as e:
                self._handle_connection_failure(e)
                logger.warning("Redis error acquiring lock '%s' (attempt %d/%d): %s",
                               self.lock_key, attempt + 1, retry_times, e)
                if attempt == retry_times - 1:
                    return self._acquire_process_lock(
                        blocking, retry_times, retry_delay
                    )
                time.sleep(retry_delay)

        logger.debug("Lock not acquired after %d attempts: %s", retry_times, self.lock_key)
        return False

    def _acquire_process_lock(
        self,
        blocking: bool,
        retry_times: int,
        retry_delay: float,
    ) -> bool:
        """单副本降级：拿进程内锁（多副本部署下互斥语义不成立，见模块 docstring）。"""
        attempts = retry_times if blocking else 1
        for attempt in range(attempts):
            if process_lock_registry().try_acquire(
                self.lock_key, self._owner_id, self.ttl
            ):
                self._acquired = True
                self._using_process_lock = True
                record_degrade("lock", "process_lock")
                return True
            if not blocking or attempt == attempts - 1:
                return False
            time.sleep(retry_delay)
        return False

    def release(self) -> bool:
        """释放锁（Redis 或进程内降级锁）"""
        if not self._acquired:
            return True

        if self._using_process_lock:
            released = process_lock_registry().release(
                self.lock_key, self._owner_id
            )
            self._acquired = False
            self._using_process_lock = False
            return released

        # Lua 脚本: 原子性检查 owner + 删除
        lua_release = """
        if redis.call("get", KEYS[1]) == ARGV[1] then
            return redis.call("del", KEYS[1])
        else
            return 0
        end
        """

        try:
            result = self.client.eval(lua_release, 1, self.lock_key, self._owner_id)
            self._acquired = False

            if result:
                logger.debug("Lock released: %s", self.lock_key)
                return True
            else:
                logger.warning("Lock release failed (not our lock or expired): %s", self.lock_key)
                return False
        except RedisUnavailableError as e:
            logger.warning("Redis 不可用，无法释放锁 '%s': %s", self.lock_key, e)
            self._acquired = False
            return False
        except redis.RedisError as e:
            self._handle_connection_failure(e)
            logger.warning("Redis error releasing lock '%s': %s", self.lock_key, e)
            self._acquired = False
            return False

    def extend(self, additional_ttl: int = None) -> bool:
        """续期（延长锁的 TTL）

        在长时间操作中定期调用，防止锁过期。
        """
        new_ttl = additional_ttl or self.ttl
        if self._using_process_lock:
            return process_lock_registry().renew(
                self.lock_key, self._owner_id, new_ttl
            )
        lua_extend = """
        if redis.call("get", KEYS[1]) == ARGV[1] then
            return redis.call("expire", KEYS[1], ARGV[2])
        else
            return 0
        end
        """
        try:
            result = self.client.eval(lua_extend, 1, self.lock_key, self._owner_id, new_ttl)
            if result:
                logger.debug("Lock extended: %s (+%ds)", self.lock_key, new_ttl)
                return True
            else:
                logger.warning("Lock extend failed (not our lock): %s", self.lock_key)
                self._acquired = False
                return False
        except (RedisUnavailableError, redis.RedisError):
            return False

    # ------------------------------------------------------------------
    # 上下文管理器
    # ------------------------------------------------------------------

    def __enter__(self):
        self.acquire(blocking=True, retry_times=5, retry_delay=0.2)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()
        return False  # 不吞异常

    def __del__(self):
        if self._acquired:
            try:
                self.release()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 静态工具方法
    # ------------------------------------------------------------------

    @staticmethod
    def is_locked(lock_key: str, redis_url: str = "") -> bool:
        """检查锁是否被持有（不阻塞）；Redis 不可用时查进程内降级锁。"""
        target_url = redis_url or settings.redis_url
        client = get_redis_client(
            use="lock",
            url=None if target_url == settings.redis_url else target_url,
        )
        if client is None:
            record_degrade("lock", "process_lock")
            return process_lock_registry().is_locked(lock_key)
        try:
            return bool(client.exists(lock_key))
        except redis.RedisError as e:
            if target_url == settings.redis_url:
                mark_redis_down("lock", e)
            record_degrade("lock", "process_lock")
            return process_lock_registry().is_locked(lock_key)

    @staticmethod
    def force_release(lock_key: str, redis_url: str = "") -> bool:
        """强制释放锁（管理员操作，危险！）；Redis 不可用时释放进程内降级锁。"""
        target_url = redis_url or settings.redis_url
        client = get_redis_client(
            use="lock",
            url=None if target_url == settings.redis_url else target_url,
        )
        local_released = process_lock_registry().force_release(lock_key)
        if client is None:
            record_degrade("lock", "process_lock")
            return local_released
        try:
            return bool(client.delete(lock_key)) or local_released
        except redis.RedisError as e:
            if target_url == settings.redis_url:
                mark_redis_down("lock", e)
            record_degrade("lock", "process_lock")
            return local_released


# =========================================================================
# 预定义锁工厂
# =========================================================================

def index_update_lock(kb_id: str, ttl: int = 120) -> RedisLock:
    """知识库索引更新锁 — 防止并发写入冲突"""
    return RedisLock(f"{LOCK_INDEX}{kb_id}", ttl=ttl, auto_renew=True)


def memory_dedup_lock(session_id: str, round_num: int = 0, ttl: int = 30) -> RedisLock:
    """长期记忆去重锁 — 防止同一对话被多次持久化"""
    return RedisLock(f"{LOCK_MEMORY}{session_id}:round_{round_num}", ttl=ttl)


def quota_lock(tenant_id: str, resource: str, ttl: int = 10) -> RedisLock:
    """租户配额扣减锁 — 防止并发配额超扣"""
    return RedisLock(f"{LOCK_QUOTA}{tenant_id}:{resource}", ttl=ttl)
