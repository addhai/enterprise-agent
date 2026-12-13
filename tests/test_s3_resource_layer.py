"""S3 资源层的离线可验证契约（守门用例）。

Docker 守护进程关闭时，本层只有「代码 / 文件级」改动能被验证，这里覆盖的
正是这一部分：

1. src/config.py 的两个轮数默认值：CPU 上 5/8 轮不可达，会撞 600s 硬墙。
2. deploy/prod/docker-compose.prod.yml：并发闸门注入、离线核心项、数据卷红线、
   reranker 权重卷挂载。
3. Dockerfile：不再把约 1.1GB 的 reranker 权重烤进镜像。
4. scripts/preflight-rerank.sh：权重缺失必须拒启动（真跑 sh，不打桩）。

守门三铁律的落实方式：
  * 不 mock 被测层：compose / Dockerfile 读真实文件；预检脚本用 subprocess
    真跑 sh，最外层依赖只有文件系统（tmp_path 造真实目录，不 patch os.path）。
  * 修复型用例改动前都会红，证据见 docs/journal/ 下
    2026-12-13-S3-资源层-交接单.md。
  * 断言只用代码级常量：Settings.model_fields[...].default 是 pydantic 声明的
    默认值，与本机 .env 无关，不会随环境漂移成假红。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE = REPO_ROOT / "deploy" / "prod" / "docker-compose.prod.yml"
DOCKERFILE = REPO_ROOT / "Dockerfile"
PREFLIGHT = REPO_ROOT / "scripts" / "preflight-rerank.sh"

# 生产实测单次 LLM 生成时延上界（秒）。CURRENT.md:49 记 129.9~139.2s，
# 取 140 做上界，把「轮数 × 单次时延 ≤ 工作流硬墙」写成可执行断言。
LLM_CALL_SECONDS_UPPER = 140.0

# 预检脚本失败时必须打印的稳定标记，避免「非 0 退出但原因不明」也算通过。
_FATAL_MARKER = "[preflight-rerank] FATAL"

_NEEDS_SH = pytest.mark.skipif(
    shutil.which("sh") is None, reason="需要 POSIX sh 才能真跑预检脚本"
)


def _compose_doc() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def _assert_compose_contract(doc: dict) -> None:
    """集中表达 compose 契约，便于单独验证「守卫本身会红」。"""
    app = doc["services"]["app"]
    env = app["environment"]

    # 1) 并发闸门必须显式注入。代码默认 0=关闭（src/config.py:48-53），
    #    不注入等于生产完全没有背压。
    assert "CHAT_MAX_CONCURRENT=1" in env, "compose 未注入 CHAT_MAX_CONCURRENT=1"

    # 2) 离线核心项不得被改动（红线）。
    assert "OPENAI_API_BASE=http://127.0.0.1:11434/v1" in env
    assert "OLLAMA_NUM_PARALLEL=1" in env

    # 3) 内存档位不得下调（10G 是双模型同驻的实验档位）。
    assert app["deploy"]["resources"]["limits"]["memory"] == "10G"

    # 4) 数据卷定义不得改动（红线）。
    volumes = doc["volumes"]
    assert volumes["agent_chroma"]["name"] == "prod-agent-chroma"
    assert volumes["pg_data"]["name"] == "prod-pg-data"
    assert volumes["redis_data"]["name"] == "prod-redis-data"

    # 5) reranker 权重必须走只读卷挂载（原先烤进镜像约 1.1GB）。
    mounts = app["volumes"]
    assert any(m.endswith(":/app/models/bge-reranker-base:ro") for m in mounts), (
        "compose 未挂载 reranker 权重卷"
    )


def test_turn_defaults_fit_cpu_time_budget():
    """轮数默认值必须落在 CPU 时间预算内。"""
    from src.config import Settings

    fields = Settings.model_fields
    assert fields["max_turns_technical"].default == 2
    assert fields["max_turns_complex"].default == 3

    # 时间预算：轮数 × 单次生成时延 必须留在 600s 硬墙内，否则表现为
    # 「撞墙挂死」，早降级走不到（硬墙定义见 src/config.py:47）。
    wall = fields["ws_workflow_hard_timeout"].default
    for name in ("max_turns_technical", "max_turns_complex"):
        turns = fields[name].default
        assert turns * LLM_CALL_SECONDS_UPPER <= wall, (
            f"{name}={turns} 轮 × {LLM_CALL_SECONDS_UPPER}s 超过硬墙 {wall}s"
        )


def test_compose_contract():
    _assert_compose_contract(_compose_doc())


# ======================================================================
# 2026-12-13 容器级验证修（协调者授权，跨 S3 清单，已在交接单登记）
#   1) reflect 模型必须注入：src/graph/nodes.py:2377-2378 的 reflect_node 用
#      settings.llm_complex_model，而 src/config.py:37 默认 "qwen-max"；
#      容器内 Ollama 只有 qwen2.5:7b / bge-m3 → 每次 reflect 404 被吞，
#      「自我反思修正」在生产一直是空转（实测 3 次 404 ↔ 3 道 react 题）。
#   2) app 必须挂上监控抓取网络 agent-net：否则每次 force-recreate 后
#      Prometheus 的 app target 必然掉线，只能手工 network connect 续命。
# ======================================================================


def test_reflect_model_is_injected_and_exists_locally():
    """compose 必须把 reflect 用的复杂模型指向本机真实存在的模型。"""
    doc = _compose_doc()
    env = doc["services"]["app"]["environment"]
    injected = [e for e in env if e.startswith("LLM_COMPLEX_MODEL=")]
    assert injected, (
        "compose 未注入 LLM_COMPLEX_MODEL（reflect 会拿默认 qwen-max 打 404）"
    )
    assert injected[0] == "LLM_COMPLEX_MODEL=${LLM_COMPLEX_MODEL:-qwen2.5:7b}", (
        f"reflect 模型默认值必须是容器内真实存在的 qwen2.5:7b，实际: {injected[0]}"
    )

    # 同一份 compose 里 LLM_MODEL 也指向 qwen2.5:7b —— 两处必须同款，
    # 否则 reflect 会去调一个容器里根本没装的模型。
    llm_model = [e for e in env if e.startswith("LLM_MODEL=")]
    assert llm_model == ["LLM_MODEL=${LLM_MODEL:-qwen2.5:7b}"]

    # 代码默认仍是云端名（qwen-max，见 src/config.py:37），生产靠 compose 注入纠正；
    # 因此注入值必须与本机真实存在的模型一致，这里锁死这条口径。
    from src.config import Settings

    assert Settings.model_fields["llm_complex_model"].default == "qwen-max", (
        "src/config.py 的 llm_complex_model 默认值若被改动，必须同步复核本用例"
        "（compose 注入的 LLM_COMPLEX_MODEL 才是生产实际生效值）"
    )


def test_app_is_attached_to_monitoring_network():
    """app 必须同时挂 prod-net 与 agent-net，否则监控 target 抓不到它。"""
    doc = _compose_doc()
    app = doc["services"]["app"]
    nets = app["networks"]
    assert "prod-net" in nets, "app 未挂 prod-net"
    assert "agent-net" in nets, "app 未挂 agent-net（Prometheus 抓 prod-app-1 会掉线）"

    # agent-net 必须与监控栈同名同源（docker-compose.monitoring.yml 声明 external）。
    agent_net = doc["networks"]["agent-net"]
    assert agent_net["name"] == "agent-net"


def test_monitoring_network_guard_detects_violation():
    """守卫本身必须有牙：删掉 agent-net 后检查函数必须抛错。"""
    doc = _compose_doc()
    doc["services"]["app"]["networks"] = [
        n for n in doc["services"]["app"]["networks"] if n != "agent-net"
    ]
    with pytest.raises(AssertionError):
        _assert_agent_net(doc)


def _assert_agent_net(doc: dict) -> None:
    nets = doc["services"]["app"]["networks"]
    assert "agent-net" in nets, "app 未挂 agent-net"
    assert doc["networks"]["agent-net"]["name"] == "agent-net"


def test_compose_contract_detects_violation():
    """守卫本身必须有牙：喂一份删掉闸门的文档，确认检查函数会抛错。"""
    doc = _compose_doc()
    doc["services"]["app"]["environment"] = [
        e
        for e in doc["services"]["app"]["environment"]
        if not e.startswith("CHAT_MAX_CONCURRENT=")
    ]
    with pytest.raises(AssertionError):
        _assert_compose_contract(doc)


def test_dockerfile_does_not_bake_reranker_weights():
    """权重改卷挂载后，Dockerfile 不能再有对应 COPY。"""
    text = DOCKERFILE.read_text(encoding="utf-8")
    offenders = [
        line
        for line in text.splitlines()
        if line.strip().upper().startswith("COPY") and "bge-reranker-base" in line
    ]
    assert offenders == [], f"Dockerfile 仍在烤入 reranker 权重: {offenders}"


def _sh_path(path: Path) -> str:
    """传给 sh 的路径统一用正斜杠。

    Windows 反斜杠路径在 MSYS sh 的 test -d 下不可靠，用例会假红。
    """
    return path.as_posix()


def _run_preflight(**env_overrides: str) -> subprocess.CompletedProcess:
    # 脚本不存在时必须显式失败：否则 sh 返回 127 会被「非 0 即拒启动」的断言
    # 误判成通过（曾实测：缺脚本时 empty_weight 用例假绿）。
    assert PREFLIGHT.exists(), f"预检脚本不存在：{PREFLIGHT}"
    # 清掉继承来的 RERANK_*，保证每个用例的输入完全由自己决定。
    env = {k: v for k, v in os.environ.items() if not k.startswith("RERANK_")}
    env.update(env_overrides)
    return subprocess.run(
        ["sh", _sh_path(PREFLIGHT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _make_weights(dirpath: Path) -> Path:
    dirpath.mkdir(parents=True, exist_ok=True)
    (dirpath / "config.json").write_text("{}", encoding="utf-8")
    (dirpath / "tokenizer_config.json").write_text("{}", encoding="utf-8")
    (dirpath / "model.safetensors").write_bytes(b"\x00" * 16)
    return dirpath


@_NEEDS_SH
def test_preflight_fails_fast_when_weights_missing(tmp_path):
    """权重目录不存在时必须拒启动。

    权重缺失若放行，CrossEncoder 抛错会被 src/rag/reranker.py:61-68 的 except
    吞掉并退回原序，重排静默失效、MRR 掉了也看不出来。
    """
    proc = _run_preflight(
        RERANK_ENABLED="true",
        RERANK_PROVIDER="local_bge",
        RERANK_MODEL=_sh_path(tmp_path / "not-there"),
    )
    assert proc.returncode != 0, "缺权重时必须 fail fast，实际却放行了"
    assert _FATAL_MARKER in proc.stderr, f"必须给出可定位的失败原因：{proc.stderr}"
    assert "RERANK_MODEL" in proc.stderr


@_NEEDS_SH
def test_preflight_fails_fast_on_empty_weight_file(tmp_path):
    """0 字节权重同样要拒启动（宿主路径写错时 Docker 会挂出空目录）。"""
    weights = tmp_path / "bge-reranker-base"
    weights.mkdir()
    (weights / "config.json").write_text("{}", encoding="utf-8")
    (weights / "tokenizer_config.json").write_text("{}", encoding="utf-8")
    (weights / "model.safetensors").write_bytes(b"")
    proc = _run_preflight(
        RERANK_ENABLED="true",
        RERANK_PROVIDER="local_bge",
        RERANK_MODEL=_sh_path(weights),
    )
    assert proc.returncode != 0, "0 字节权重必须 fail fast"
    assert _FATAL_MARKER in proc.stderr, f"必须给出可定位的失败原因：{proc.stderr}"


@_NEEDS_SH
def test_preflight_passes_with_weights(tmp_path):
    """权重齐全时放行，否则预检会把正常部署全部拦死。"""
    weights = _make_weights(tmp_path / "bge-reranker-base")
    proc = _run_preflight(
        RERANK_ENABLED="true",
        RERANK_PROVIDER="local_bge",
        RERANK_MODEL=_sh_path(weights),
    )
    assert proc.returncode == 0, proc.stderr


@_NEEDS_SH
def test_preflight_skips_when_rerank_disabled(tmp_path):
    """RERANK_ENABLED=false 时不检查权重，否则关掉重排反而起不来。"""
    proc = _run_preflight(
        RERANK_ENABLED="false",
        RERANK_PROVIDER="local_bge",
        RERANK_MODEL=_sh_path(tmp_path / "not-there"),
    )
    assert proc.returncode == 0, proc.stderr
