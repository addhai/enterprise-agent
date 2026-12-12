import os


def test_settings_loads_from_env():
    """Settings 应该从环境变量读取配置"""
    os.environ["OPENAI_API_KEY"] = "test-key-123"
    os.environ["CHROMA_PERSIST_DIR"] = "./test_chroma"

    # 重新导入以触发新环境变量
    from src.config import Settings

    settings = Settings()

    assert settings.openai_api_key == "test-key-123"
    assert settings.chroma_persist_dir == "./test_chroma"


def test_settings_default_values():
    """Settings 应该有合理的默认值

    注意（守门铁律三：断言里不要出现「配置决定的值」）：
    embedding_model / llm_model 的**运行期取值**由 .env 决定——本机离线部署
    为 bge-m3 / qwen2.5:7b，CI 无 .env 时才是云端默认值，实例级断言会随环境
    漂移而假红（本机实测就是这个用例长期红着）。这里改为断言 pydantic
    **声明的默认值**本身，语义不变且与环境无关。
    """
    from src.config import Settings

    defaults = {name: field.default for name, field in Settings.model_fields.items()}

    assert defaults["embedding_model"] == "text-embedding-v4"
    assert defaults["llm_model"] == "qwen-plus"
    assert defaults["max_reasoning_turns"] == 5
    assert defaults["chunk_size"] == 512
    assert defaults["retrieval_top_k"] == 5
    assert defaults["embedding_dimensions"] == 1024
