#!/bin/sh
# =============================================================================
# reranker 权重预检（S3 资源层，2026-12-13）
#
# 背景：bge-reranker-base 权重自 2026-12-13 起改为 compose 只读卷挂载
# （原先烤进镜像，约 1.1GB）。权重缺失时 CrossEncoder 加载会抛错，而这个异常
# 会被 src/rag/reranker.py:61-68 的 except 吞掉并退回原序 —— 重排静默失效，
# MRR 掉了也看不出来。本脚本在容器启动阶段直接拒启动（fail fast），
# 把静默降级变成显式失败。
#
# 判定口径：
#   RERANK_ENABLED  非 true       → 放行（关掉重排时不该被权重卡住）
#   RERANK_PROVIDER 非 local_bge  → 放行（dashscope / llm 不读本地权重）
#   其余情况 RERANK_MODEL 必须指向本地目录，且含非空的 config.json、
#   tokenizer_config.json，以及非空的 model.safetensors 或 pytorch_model.bin。
#
# 只读环境变量与文件系统，不联网、不依赖 ollama，可脱离容器单独执行验证。
# =============================================================================

FATAL_PREFIX="[preflight-rerank] FATAL"

lower() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]'
}

enabled=$(lower "${RERANK_ENABLED:-false}")
provider=$(lower "${RERANK_PROVIDER:-}")

if [ "$enabled" != "true" ]; then
  echo "[preflight-rerank] RERANK_ENABLED=${RERANK_ENABLED:-false}，跳过权重预检"
  exit 0
fi

if [ "$provider" != "local_bge" ]; then
  echo "[preflight-rerank] RERANK_PROVIDER=${RERANK_PROVIDER:-} 非 local_bge，跳过权重预检"
  exit 0
fi

model="${RERANK_MODEL:-}"

if [ -z "$model" ]; then
  echo "$FATAL_PREFIX: RERANK_ENABLED=true 且 RERANK_PROVIDER=local_bge，但 RERANK_MODEL 为空。" >&2
  echo "  修复：compose 注入 RERANK_MODEL=/app/models/bge-reranker-base 并挂载权重卷。" >&2
  exit 1
fi

if [ ! -d "$model" ]; then
  echo "$FATAL_PREFIX: RERANK_MODEL=$model 指向的路径不存在或不是目录。" >&2
  echo "  修复：确认 compose 已挂载 ../../models/bge-reranker-base:/app/models/bge-reranker-base:ro，" >&2
  echo "        且宿主该目录存在（.gitignore:131 忽略了 models/，需随部署单独分发）。" >&2
  exit 1
fi

for f in config.json tokenizer_config.json; do
  if [ ! -s "$model/$f" ]; then
    echo "$FATAL_PREFIX: 缺少或为空的 $model/$f" >&2
    echo "  修复：补齐 bge-reranker-base 权重文件后重启容器。" >&2
    exit 1
  fi
done

if [ ! -s "$model/model.safetensors" ] && [ ! -s "$model/pytorch_model.bin" ]; then
  echo "$FATAL_PREFIX: $model 下没有非空权重文件（model.safetensors 或 pytorch_model.bin）" >&2
  echo "  修复：补齐权重后重启容器。" >&2
  exit 1
fi

echo "[preflight-rerank] reranker 权重就位：$model"
exit 0
