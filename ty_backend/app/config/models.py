"""模型、分块器与重排器的惰性构造。

导入本模块不会下载或初始化任何模型；只有真正需要嵌入、分块或重排时
才调用 ``build_*``。Local 模式没有嵌入模型，分块器独立使用 512 的缺省
上限，避免把 "无模型" 误当成 "空模型"。
"""

from __future__ import annotations

import warnings
from typing import Any

DEFAULT_CHUNK_SIZE = 512
MAX_EMBEDDING_DIMENSION = 2000


def build_embedding_model(config: Any) -> Any:
    """构造嵌入模型；仅在 Server 模式或显式 AI 功能中使用。"""
    model_name = getattr(config, "EMBEDDING_MODEL", None)
    if not model_name:
        raise ValueError(
            "EMBEDDING_MODEL 未配置：嵌入模型只在 Server 模式或显式 AI 功能中使用"
        )

    from chonkie import AutoEmbeddings

    kwargs = build_embedding_kwargs(config)
    _validate_openai_custom_model(config, model_name, kwargs)

    model = AutoEmbeddings.get_embeddings(model_name, **kwargs)
    dimension = getattr(model, "dimension", 0) or 0
    if dimension > MAX_EMBEDDING_DIMENSION:
        raise ValueError(
            f"Embedding dimension for Model: {model_name} "
            f"has {dimension} dimensions, which "
            f"exceeds the maximum of {MAX_EMBEDDING_DIMENSION} allowed by PGVector."
        )
    return model


def build_embedding_kwargs(config: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if getattr(config, "AZURE_OPENAI_ENDPOINT", None):
        kwargs["azure_endpoint"] = config.AZURE_OPENAI_ENDPOINT
    if getattr(config, "AZURE_OPENAI_API_KEY", None):
        kwargs["azure_api_key"] = config.AZURE_OPENAI_API_KEY
    if getattr(config, "OPENAI_BASE_URL", None):
        kwargs["base_url"] = config.OPENAI_BASE_URL
    if getattr(config, "OPENAI_API_KEY", None):
        kwargs["api_key"] = config.OPENAI_API_KEY

    tokenizer_name = getattr(config, "OPENAI_EMBEDDING_TOKENIZER", None)
    if tokenizer_name:
        try:
            import tiktoken

            kwargs["tokenizer"] = tiktoken.get_encoding(tokenizer_name)
        except Exception as exc:
            raise ValueError(
                "OPENAI_EMBEDDING_TOKENIZER is set but could not be loaded. "
                "Install tiktoken and use a valid encoding name (e.g., cl100k_base)."
            ) from exc

    dimension = getattr(config, "OPENAI_EMBEDDING_DIMENSION", None)
    if dimension:
        kwargs["dimension"] = int(dimension)
    max_tokens = getattr(config, "OPENAI_EMBEDDING_MAX_TOKENS", None)
    if max_tokens:
        kwargs["max_tokens"] = int(max_tokens)
    return kwargs


def _validate_openai_custom_model(
    config: Any, model_name: str, kwargs: dict[str, Any]
) -> None:
    if not model_name.startswith("openai://"):
        return
    from chonkie.embeddings.openai import OpenAIEmbeddings

    openai_model = model_name.split("://", 1)[1]
    if openai_model in OpenAIEmbeddings.AVAILABLE_MODELS:
        return
    missing = []
    if "tokenizer" not in kwargs:
        missing.append("OPENAI_EMBEDDING_TOKENIZER")
    if "dimension" not in kwargs:
        missing.append("OPENAI_EMBEDDING_DIMENSION")
    if "max_tokens" not in kwargs:
        missing.append("OPENAI_EMBEDDING_MAX_TOKENS")
    if missing:
        raise ValueError(
            "Custom OpenAI-compatible embedding models require tokenizer, "
            "dimension, and max token settings. Missing: "
            f"{', '.join(missing)}."
        )


def build_chunkers(embedding_model: Any | None = None) -> tuple[Any, Any]:
    """构造普通与代码分块器；无模型时两者独立取 512。"""
    from chonkie import CodeChunker, RecursiveChunker

    chunk_size = DEFAULT_CHUNK_SIZE
    if embedding_model is not None:
        chunk_size = getattr(embedding_model, "max_seq_length", DEFAULT_CHUNK_SIZE)

    chunker = RecursiveChunker(chunk_size=chunk_size)
    try:
        code_chunker = CodeChunker(chunk_size=chunk_size)
    except ImportError as exc:
        warnings.warn(
            f"CodeChunker dependencies are missing, falling back to RecursiveChunker: {exc}",
            stacklevel=2,
        )
        code_chunker = RecursiveChunker(chunk_size=chunk_size)
    return chunker, code_chunker


def build_reranker(config: Any) -> Any:
    if not getattr(config, "RERANKERS_ENABLED", False):
        return None
    try:
        from rerankers import Reranker
    except ImportError as exc:
        raise RuntimeError(
            "当前轻量桌面环境未安装本地重排扩展（rerankers），请关闭 RERANKERS_ENABLED 或安装 [ml] 扩展。"
        ) from exc

    return Reranker(
        model_name=config.RERANKERS_MODEL_NAME,
        model_type=config.RERANKERS_MODEL_TYPE,
    )
