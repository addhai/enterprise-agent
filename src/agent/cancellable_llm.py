"""可协作式取消的 ChatOpenAI

只做一件事：在每次同步 ``_generate`` 前后调用
:func:`src.graph.cancellation.check_cancelled`。会话被取消或硬超时到期时，
在下一次 LLM 调用边界抛 WorkflowCancelled，让 langgraph 快速收卷，
避免 WS 断开后 7B 在 CPU 上继续跑完整个 ReAct（生产实测空跑 88 分钟）。

为什么放在 _generate 这一层：
    意图分类、澄清、直答合成、反思、ReAct 内部多轮工具调用，所有同步对话
    补全都经过 BaseChatModel._generate（bind_tools 返回的 RunnableBinding
    最终也回调被绑定模型的 _generate）。守住这里就守住了全部 LLM 调用边界，
    无需往每个图节点里撒检查点。

未绑定 workflow_run 的场景（离线评测、脚本、单测）检查为空操作，
行为与原生 ChatOpenAI 完全一致。

观测（S4 观测层）
------------------
``_generate`` / ``_stream`` / ``_astream`` 三个入口统一上报
``agent_llm_calls_total{kind}`` 与 ``agent_llm_call_duration_seconds{kind}``。
ChatOpenAI 自己实现了 ``_stream`` / ``_astream``（实测 qualname 为
``ChatOpenAI._stream`` 而非继承 ``BaseChatOpenAI``），它们直接调
``self.client.create(stream=True)``，**绕过 _generate**。当前项目没有任何
``llm.stream()/astream()`` 调用点，但一旦将来引入流式，只守 ``_generate``
会让指标静默漏掉一半，故三个入口一并守住。

埋点语义：
    - ``check_cancelled()`` 位于计时**之前**，被取消的调用没有真正发出
      HTTP 请求，不计入调用次数（避免给耗时分布注入接近 0 秒的假样本）。
    - 计数用 ``finally``，失败调用同样消耗真实时间，同样计入。
    - 流式入口**未加**取消检查（保持既有行为，本层不越界改动控制流）。
"""

from __future__ import annotations

import time
from typing import Any

from langchain_core.callbacks import (
    AsyncCallbackManagerForLLMRun,
    CallbackManagerForLLMRun,
)
from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI

from src.api.llm_metrics import observe_llm_call
from src.config import settings
from src.graph.cancellation import check_cancelled


class CancellableChatOpenAI(ChatOpenAI):
    """带协作式取消检查的 ChatOpenAI（同步路径）"""

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ):
        # 请求前：取消信号已到就不发这次 HTTP 请求，直接收卷
        check_cancelled()
        # 计时从真正发请求开始：被上一行取消的调用不计次数
        start = time.perf_counter()
        try:
            result = super()._generate(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )
        finally:
            # 失败调用同样占用真实 CPU 时间，必须计入分布
            observe_llm_call(start)
        # 请求后：在途期间断开/超时的信号也要生效，阻止进入下一轮 ReAct
        check_cancelled()
        return result

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ):
        # 流式入口当前无调用点，仅为防「将来引入流式后指标静默漏采」而守住
        start = time.perf_counter()
        try:
            yield from super()._stream(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )
        finally:
            observe_llm_call(start)

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ):
        start = time.perf_counter()
        try:
            async for chunk in super()._astream(
                messages, stop=stop, run_manager=run_manager, **kwargs
            ):
                yield chunk
        finally:
            observe_llm_call(start)


def make_chat_model(**kwargs: Any) -> CancellableChatOpenAI:
    """构造对话补全模型的统一工厂。

    默认补单次请求超时（CPU ollama 上单次生成可能数分钟，无超时则一次挂死
    就会永久占住线程，协作式取消也得等它返回）。显式传入 timeout 可覆盖。
    """
    kwargs.setdefault("timeout", float(settings.llm_request_timeout))
    return CancellableChatOpenAI(**kwargs)
