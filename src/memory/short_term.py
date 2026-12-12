"""短期记忆管理：滑动窗口 + 对话摘要

存储策略：Redis 优先（按 session_id 隔离，支持 TTL 过期）
         无 Redis 时降级为进程内 LRU/TTL 兜底（容量受限，见 S5 可用性层）

摘要生成：LLM 提取（保留用户意图、关键事实、已完成操作）
         无 LLM 时降级为关键词提取
"""

from __future__ import annotations

import json
import logging

from src.config import settings
from src.infrastructure.redis_availability import (
    ProcessCache,
    get_redis_client,
    mark_redis_down,
    record_degrade,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Redis 适配层（S5：统一走可用性契约，带连接超时与失败冷却）
# ---------------------------------------------------------------------------


def _get_redis():
    """延迟初始化 Redis 客户端（连接不可用时返回 None）。

    S5：不再自己 from_url + ping，改走 src.infrastructure.redis_availability，
    以免 Redis 挂死时每条消息都阻塞一次连接超时。
    """
    return get_redis_client(use="session_memory")


# ---------------------------------------------------------------------------
# 进程内兜底缓存（纯缓存类用途：Redis 挂掉时短期记忆不丢、不涨）
# ---------------------------------------------------------------------------

# 容量上限：会话级快照，单条约几 KB，512 条约几 MB，10G 容器里可接受。
# 不做成配置项：config.py 的末尾区块归 S2/S3，S5 按契约 C4 不越界。
_STM_FALLBACK_MAX_ENTRIES = 512

_FALLBACK = ProcessCache(
    max_entries=_STM_FALLBACK_MAX_ENTRIES,
    ttl_seconds=max(int(settings.short_term_ttl), 1),
)


def reset_fallback_cache() -> None:
    """清空进程内兜底（测试隔离 / 运维复位用）。"""
    _FALLBACK.clear()


# ---------------------------------------------------------------------------
# ShortTermMemory
# ---------------------------------------------------------------------------


class ShortTermMemory:
    """管理单次对话的短期记忆

    三层架构：
    1. 滑动窗口 — 最近 N 条消息保留原文
    2. 对话摘要 — 早期消息由 LLM 压缩为结构化摘要
    3. 关键信息提取 — 从摘要中提取用户意图/偏好/事实
    """

    def __init__(
        self,
        session_id: str = "",
        max_window_size: int | None = None,
    ):
        self.session_id = session_id or "default"
        self.max_window_size = max_window_size or settings.short_term_max_window
        self._full_history: list[dict] = []
        self._summary: str = ""

        # 尝试从 Redis 恢复
        self._load_from_redis()

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------

    def add_message(self, role: str, content: str) -> None:
        """添加一条消息到短期记忆"""
        self._full_history.append({"role": role, "content": content})

        # 超窗时触发摘要更新
        if len(self._full_history) > self.max_window_size:
            self._update_summary()

        # 持久化到 Redis
        self._save_to_redis()

    def get_window(self) -> list[dict]:
        """返回滑动窗口内的最近消息（保留原文）"""
        return self._full_history[-self.max_window_size :]

    def get_summary(self) -> str:
        """返回早期对话的摘要"""
        if not self._summary and len(self._full_history) > self.max_window_size:
            self._update_summary()
        return self._summary

    def get_context_for_llm(self) -> list[dict]:
        """构建注入 LLM 的完整上下文：摘要块 + 窗口消息

        与 LangChain Messages 格式兼容，可直接拼入 prompt
        """
        context: list[dict] = []

        summary = self.get_summary()
        if summary:
            context.append(
                {
                    "role": "system",
                    "content": f"[对话前情摘要 — 用户此前提供的关键信息]\n{summary}",
                }
            )

        context.extend(self.get_window())
        return context

    def get_conversation_history(self, max_rounds: int = None) -> list[tuple]:
        """返回 [(human, ai), ...] 格式的对话历史（兼容现有 Agent 接口）

        Args:
            max_rounds: 最大返回轮数（对齐阿里云百炼 context_rounds）。
                        默认使用 settings.context_rounds。设为 0 表示不限制。
                        1 轮 = 1 个用户消息 + 1 个 AI 回复。
        """
        if max_rounds is None:
            max_rounds = settings.context_rounds

        pairs: list[tuple] = []
        current_human = ""
        for msg in self._full_history:
            if msg["role"] == "user":
                current_human = msg["content"]
            elif msg["role"] == "assistant" and current_human:
                pairs.append((current_human, msg["content"]))
                current_human = ""

        # 按轮数截断（对齐阿里云百炼携带上下文轮数）
        if max_rounds > 0:
            pairs = pairs[-max_rounds:]
        return pairs

    def clear(self) -> None:
        """清空当前会话的短期记忆"""
        self._full_history.clear()
        self._summary = ""
        self._delete_from_redis()

    # ------------------------------------------------------------------
    # 摘要生成
    # ------------------------------------------------------------------

    def _update_summary(self) -> None:
        """将超窗的早期消息压缩为摘要"""
        early = self._full_history[: -self.max_window_size]
        if not early:
            return

        # 优先 LLM 摘要
        llm_summary = self._llm_summarize(early)
        if llm_summary:
            self._summary = llm_summary
        else:
            # 降级：关键信息提取
            self._summary = self._keyword_summarize(early)

    def _llm_summarize(self, early_messages: list[dict]) -> str | None:
        """用 LLM 生成早期对话的结构化摘要"""
        try:
            from src.agent.cancellable_llm import make_chat_model
            from src.graph.cancellation import WorkflowCancelled
        except Exception:
            return None

        # 将早期消息转为文本
        transcript = "\n".join(
            f"{'用户' if m['role'] == 'user' else 'Agent'}: {m['content'][:300]}"
            for m in early_messages
        )

        if not transcript.strip():
            return None

        model_name = settings.memory_summary_model or settings.llm_model

        prompt = (
            "你是一个对话摘要器。请将以下对话片段压缩为一段结构化摘要，聚焦于：\n"
            "1. 用户意图：用户想解决什么问题？\n"
            "2. 关键事实：用户给出了哪些具体配置、版本号、错误信息？\n"
            "3. 已完成操作：Agent 已经尝试了哪些步骤？用户反馈如何？\n"
            "4. 偏好与约束：用户是否有时间、预算、技术偏好的限制？\n\n"
            "只输出摘要，不要添加额外说明。\n\n"
            f"【对话片段】\n{transcript}"
        )

        try:
            llm = make_chat_model(
                model=model_name,
                api_key=settings.openai_api_key,
                base_url=settings.openai_api_base,
                temperature=0.0,
            )
            result = llm.invoke(prompt)
            return result.content.strip()
        except WorkflowCancelled:
            # 取消信号不能被降级逻辑吞掉，继续向上抛让图收卷
            raise
        except Exception as e:
            logger.warning("LLM summarization failed: %s, falling back to keyword", e)
            return None

    def _keyword_summarize(self, early_messages: list[dict]) -> str:
        """关键词提取降级方案（无需 LLM）"""
        keywords = [
            "password",
            "reset",
            "2fa",
            "api key",
            "sso",
            "version",
            "sdk",
            "error",
            "403",
            "401",
            "429",
            "500",
            "timeout",
            "sync",
            "stuck",
            "domain",
            "cors",
            "billing",
            "refund",
            "cancel",
        ]

        key_points: list[str] = []
        for msg in early_messages:
            content = msg.get("content", "")
            matched = [kw for kw in keywords if kw in content.lower()]
            if matched:
                snippet = content[:120].replace("\n", " ")
                key_points.append(f"- {msg['role']}: [{', '.join(matched)}] {snippet}")

        if key_points:
            return "用户在此对话中提到了以下关键信息：\n" + "\n".join(key_points[:10])
        return ""

    # ------------------------------------------------------------------
    # Redis 持久化
    # ------------------------------------------------------------------

    def _redis_key(self) -> str:
        return f"ea:stm:{self.session_id}"

    def _save_to_redis(self) -> None:
        key = self._redis_key()
        payload = json.dumps(
            {
                "history": self._full_history,
                "summary": self._summary,
            }
        )
        # 先镜像到进程内兜底：Redis 与兜底各自有 TTL，容量按 LRU 封顶。
        # 这不是「改成内存版」——下面仍优先写 Redis。
        _FALLBACK.set(key, payload)

        r = _get_redis()
        if r is None:
            record_degrade("session_memory", "memory_fallback")
            return
        try:
            r.setex(key, settings.short_term_ttl, payload)
        except Exception as e:
            mark_redis_down("session_memory", e)
            record_degrade("session_memory", "memory_fallback")
            logger.warning("ShortTermMemory Redis save failed: %s", e)

    def _load_from_redis(self) -> None:
        key = self._redis_key()
        r = _get_redis()
        if r is None:
            self._restore_from_fallback()
            record_degrade("session_memory", "memory_fallback")
            return
        try:
            payload = r.get(key)
        except Exception as e:
            mark_redis_down("session_memory", e)
            record_degrade("session_memory", "memory_fallback")
            logger.warning("ShortTermMemory Redis load failed: %s", e)
            self._restore_from_fallback()
            return
        if not payload:
            return  # Redis 是权威源：命中不了就按空会话处理，不回读旧兜底
        try:
            data = json.loads(payload)
            self._full_history = data.get("history", [])
            self._summary = data.get("summary", "")
            logger.debug(
                "Restored short-term memory from Redis: %d msgs",
                len(self._full_history),
            )
        except Exception as e:
            logger.debug("ShortTermMemory Redis payload invalid: %s", e)

    def _restore_from_fallback(self) -> None:
        """Redis 不可用时从进程内兜底恢复（只读，不越权）。"""
        payload = _FALLBACK.get(self._redis_key())
        if not payload:
            return
        try:
            data = json.loads(payload)
        except Exception as e:
            logger.debug("ShortTermMemory fallback payload invalid: %s", e)
            return
        self._full_history = data.get("history", [])
        self._summary = data.get("summary", "")

    def _delete_from_redis(self) -> None:
        key = self._redis_key()
        _FALLBACK.delete(key)
        r = _get_redis()
        if r is None:
            record_degrade("session_memory", "memory_fallback")
            return
        try:
            r.delete(key)
        except Exception as e:
            mark_redis_down("session_memory", e)
            record_degrade("session_memory", "memory_fallback")
            logger.warning("ShortTermMemory Redis delete failed: %s", e)
