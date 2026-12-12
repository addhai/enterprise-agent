"""图产物观测包装（S4 观测层）

为什么包在 compile 出口
------------------------
契约 C4 把 ``src/graph/nodes.py`` 划归 S1 独占，按节点出口打点必须改该文件。
编译产物是图的唯一出口对象，且被 6 个业务入口共用：

    src/websocket/routes.py:795        app.invoke
    src/dispatch/arbitrator.py:136-138  workflow.ainvoke / invoke
    src/api/hitl.py:150-155            workflow.ainvoke / invoke（Command resume）
    src/protocols/a2a_server.py:111    workflow.ainvoke
    src/worker/consumer.py:191         app.invoke
    src/evaluation/pipeline.py:217     workflow_app.invoke

在 compile 出口包一层，一次覆盖全部流量，且一次问答只打一次点。
若改为节点各自打点，会随 state 逐步累积而重复计数。

两个 compile 出口都必须包（缺一即漏流量）
------------------------------------------
    src/graph/workflow.py:148          create_workflow()
    src/graph/workflow_loader.py:270   create_workflow_from_definition()

后者经 ``create_workflow_from_id`` 被 ``src/api/evaluation.py:242`` 使用，
评测链路只包前者会整条漏采。

HITL 重复计数陷阱（本机 langgraph 实测）
----------------------------------------
``interrupt()`` 暂停时 ``invoke`` 返回的 dict **同时含** answer_path 与
``__interrupt__``::

    keys after interrupt: ['answer_path', '__interrupt__']

只判 answer_path 会让一次转人工计 2 次（暂停 1 次 + resume 1 次）。
故必须先排除 ``__interrupt__``，只在图真正走到 END 时计数。

为什么用实例级打补丁而不是代理类
----------------------------------
代理类会破坏 ``isinstance(workflow, CompiledStateGraph)`` 与 Runnable 组合语义。
实例级 setattr 实测可行，且对象类型保持不变（实测 ``type(app).__name__``
仍为 ``CompiledStateGraph``）。打补丁失败时静默降级为不观测，
观测层绝不能反过来拖垮主链路。
"""

from __future__ import annotations

import logging
from typing import Any

from src.api.metrics import record_answer_path

logger = logging.getLogger(__name__)

__all__ = ["observe_workflow"]

_OBSERVED_FLAG = "_answer_path_observed"


def _observe_result(result: Any) -> None:
    """从一次图调用的返回值里提取并上报 answer_path。

    任何异常都吞掉：观测是旁路，不能影响问答主链路。
    """
    try:
        if not isinstance(result, dict):
            return
        # 图被 interrupt() 暂停：本轮没有产出最终答案，不计数
        if result.get("__interrupt__"):
            return
        record_answer_path(result.get("answer_path"))
    except Exception as e:  # noqa: BLE001 - 观测失败不得影响主链路
        logger.warning("answer_path 打点失败（已忽略）：%s", e)


def observe_workflow(app: Any) -> Any:
    """给编译后的图产物打补丁，启用 answer_path 打点。

    Args:
        app: ``workflow.compile()`` 的产物

    Returns:
        传入的同一个对象（已打补丁）。打补丁失败时原样返回，调用方无感知。
    """
    if app is None or getattr(app, _OBSERVED_FLAG, False):
        return app

    try:
        orig_invoke = app.invoke

        def _invoke(*args, **kwargs):
            result = orig_invoke(*args, **kwargs)
            _observe_result(result)
            return result

        app.invoke = _invoke

        orig_ainvoke = getattr(app, "ainvoke", None)
        if orig_ainvoke is not None:

            async def _ainvoke(*args, **kwargs):
                result = await orig_ainvoke(*args, **kwargs)
                _observe_result(result)
                return result

            app.ainvoke = _ainvoke

        setattr(app, _OBSERVED_FLAG, True)
    except Exception as e:  # noqa: BLE001 - 打补丁失败降级为不观测
        logger.warning(
            "answer_path 打点补丁安装失败，图调用不计入指标（主链路不受影响）：%s", e
        )
    return app
