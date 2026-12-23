import os
import shutil
import warnings
from pathlib import Path

from chonkie import AutoEmbeddings, CodeChunker, RecursiveChunker
from dotenv import load_dotenv
from rerankers import Reranker

# Get the base directory of the project
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env_file = BASE_DIR / ".env"
load_dotenv(env_file)


def is_ffmpeg_installed():
    """
    Check if ffmpeg is installed on the current system.

    Returns:
        bool: True if ffmpeg is installed, False otherwise.
    """
    return shutil.which("ffmpeg") is not None


class Config:
    # Check if ffmpeg is installed
    if not is_ffmpeg_installed():
        import static_ffmpeg

        # ffmpeg installed on first call to add_paths(), threadsafe.
        static_ffmpeg.add_paths()
        # check if ffmpeg is installed again
        if not is_ffmpeg_installed():
            raise ValueError(
                "FFmpeg is not installed on the system. Please install it to use the Taiyi Podcaster."
            )

    # Database
    DATABASE_URL = os.getenv("DATABASE_URL")

    NEXT_FRONTEND_URL = os.getenv("NEXT_FRONTEND_URL")
    # Backend URL to override the http to https in the OAuth redirect URI
    BACKEND_URL = os.getenv("BACKEND_URL")

    # Auth
    AUTH_TYPE = os.getenv("AUTH_TYPE")
    REGISTRATION_ENABLED = os.getenv("REGISTRATION_ENABLED", "TRUE").upper() == "TRUE"

    # Google OAuth
    GOOGLE_OAUTH_CLIENT_ID = os.getenv("GOOGLE_OAUTH_CLIENT_ID")
    GOOGLE_OAUTH_CLIENT_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET")

    # LLM Configuration (OpenAI-compatible)
    LLM_MODEL = os.getenv("LLM_MODEL")
    LLM_API_KEY = os.getenv("LLM_API_KEY")
    LLM_BASE_URL = os.getenv("LLM_BASE_URL")
    LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
    LLM_SUMMARY_MODEL = os.getenv("LLM_SUMMARY_MODEL") or LLM_MODEL
    LLM_SUMMARY_TEMPERATURE = float(os.getenv("LLM_SUMMARY_TEMPERATURE", "0"))
    LLM_CONTEXT_WINDOW = int(os.getenv("LLM_CONTEXT_WINDOW", "8192"))

    # LLM Configuration (Anthropic-compatible)
    ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL")
    ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
    ANTHROPIC_BASE_URL = os.getenv("ANTHROPIC_BASE_URL")

    # Chonkie Configuration | Edit this to your needs
    EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL")
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
    OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL")
    OPENAI_EMBEDDING_TOKENIZER = os.getenv("OPENAI_EMBEDDING_TOKENIZER")
    OPENAI_EMBEDDING_DIMENSION = os.getenv("OPENAI_EMBEDDING_DIMENSION")
    OPENAI_EMBEDDING_MAX_TOKENS = os.getenv("OPENAI_EMBEDDING_MAX_TOKENS")
    DEV_AUTO_USER = os.getenv("DEV_AUTO_USER", "FALSE").upper() == "TRUE"
    DEV_AUTO_USER_EMAIL = os.getenv("DEV_AUTO_USER_EMAIL", "dev@local")
    DEV_AUTO_USER_PASSWORD = os.getenv("DEV_AUTO_USER_PASSWORD", "devpass")
    DEV_AUTO_USER_IS_SUPERUSER = (
        os.getenv("DEV_AUTO_USER_IS_SUPERUSER", "TRUE").upper() == "TRUE"
    )
    DEV_AUTO_USER_TOKEN_PATH = os.getenv(
        "DEV_AUTO_USER_TOKEN_PATH",
        str(BASE_DIR / ".dev-token"),
    )
    DEV_AUTO_WRITE_FRONTEND_ENV = (
        os.getenv("DEV_AUTO_WRITE_FRONTEND_ENV", "TRUE").upper() == "TRUE"
    )
    DEV_FRONTEND_ENV_PATH = os.getenv(
        "DEV_FRONTEND_ENV_PATH",
        str(BASE_DIR.parent / "ty_web" / ".env.local"),
    )
    # Azure OpenAI credentials from environment variables
    AZURE_OPENAI_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT")
    AZURE_OPENAI_API_KEY = os.getenv("AZURE_OPENAI_API_KEY")

    # Pass Azure credentials to embeddings when using Azure OpenAI
    embedding_kwargs = {}
    if AZURE_OPENAI_ENDPOINT:
        embedding_kwargs["azure_endpoint"] = AZURE_OPENAI_ENDPOINT
    if AZURE_OPENAI_API_KEY:
        embedding_kwargs["azure_api_key"] = AZURE_OPENAI_API_KEY
    if OPENAI_BASE_URL:
        embedding_kwargs["base_url"] = OPENAI_BASE_URL
    if OPENAI_API_KEY:
        embedding_kwargs["api_key"] = OPENAI_API_KEY
    if OPENAI_EMBEDDING_TOKENIZER:
        try:
            import tiktoken

            embedding_kwargs["tokenizer"] = tiktoken.get_encoding(
                OPENAI_EMBEDDING_TOKENIZER
            )
        except Exception as exc:
            raise ValueError(
                "OPENAI_EMBEDDING_TOKENIZER is set but could not be loaded. "
                "Install tiktoken and use a valid encoding name (e.g., cl100k_base)."
            ) from exc
    if OPENAI_EMBEDDING_DIMENSION:
        embedding_kwargs["dimension"] = int(OPENAI_EMBEDDING_DIMENSION)
    if OPENAI_EMBEDDING_MAX_TOKENS:
        embedding_kwargs["max_tokens"] = int(OPENAI_EMBEDDING_MAX_TOKENS)

    if EMBEDDING_MODEL and EMBEDDING_MODEL.startswith("openai://"):
        openai_model = EMBEDDING_MODEL.split("://", 1)[1]
        from chonkie.embeddings.openai import OpenAIEmbeddings

        if openai_model not in OpenAIEmbeddings.AVAILABLE_MODELS:
            missing = []
            if "tokenizer" not in embedding_kwargs:
                missing.append("OPENAI_EMBEDDING_TOKENIZER")
            if "dimension" not in embedding_kwargs:
                missing.append("OPENAI_EMBEDDING_DIMENSION")
            if "max_tokens" not in embedding_kwargs:
                missing.append("OPENAI_EMBEDDING_MAX_TOKENS")
            if missing:
                raise ValueError(
                    "Custom OpenAI-compatible embedding models require tokenizer, "
                    "dimension, and max token settings. Missing: "
                    f"{', '.join(missing)}."
                )

    embedding_model_instance = AutoEmbeddings.get_embeddings(
        EMBEDDING_MODEL,
        **embedding_kwargs,
    )
    chunker_instance = RecursiveChunker(
        chunk_size=getattr(embedding_model_instance, "max_seq_length", 512)
    )
    try:
        code_chunker_instance = CodeChunker(
            chunk_size=getattr(embedding_model_instance, "max_seq_length", 512)
        )
    except ImportError as exc:
        warnings.warn(
            f"CodeChunker dependencies are missing, falling back to RecursiveChunker: {exc}",
            stacklevel=2,
        )
        code_chunker_instance = RecursiveChunker(
            chunk_size=getattr(embedding_model_instance, "max_seq_length", 512)
        )

    # Reranker's Configuration | Pinecode, Cohere etc. Read more at https://github.com/AnswerDotAI/rerankers?tab=readme-ov-file#usage
    RERANKERS_ENABLED = os.getenv("RERANKERS_ENABLED", "FALSE").upper() == "TRUE"
    if RERANKERS_ENABLED:
        RERANKERS_MODEL_NAME = os.getenv("RERANKERS_MODEL_NAME")
        RERANKERS_MODEL_TYPE = os.getenv("RERANKERS_MODEL_TYPE")
        reranker_instance = Reranker(
            model_name=RERANKERS_MODEL_NAME,
            model_type=RERANKERS_MODEL_TYPE,
        )
    else:
        reranker_instance = None

    # OAuth JWT
    SECRET_KEY = os.getenv("SECRET_KEY")

    # ETL Service
    ETL_SERVICE = os.getenv("ETL_SERVICE")

    # Pages limit for ETL services (default to very high number for OSS unlimited usage)
    PAGES_LIMIT = int(os.getenv("PAGES_LIMIT", "999999999"))

    if ETL_SERVICE == "UNSTRUCTURED":
        # Unstructured API Key
        UNSTRUCTURED_API_KEY = os.getenv("UNSTRUCTURED_API_KEY")

    elif ETL_SERVICE == "LLAMACLOUD":
        # LlamaCloud API Key
        LLAMA_CLOUD_API_KEY = os.getenv("LLAMA_CLOUD_API_KEY")

    # TTS Configuration
    TTS_SERVICE = os.getenv("TTS_SERVICE")

    # STT Configuration
    STT_SERVICE = os.getenv("STT_SERVICE")

    # ZenKB Integration (Plan A - Read-only REST client)
    ZENKB_ENABLED = os.getenv("ZENKB_ENABLED", "FALSE").upper() == "TRUE"
    ZENKB_BASE_URL = os.getenv("ZENKB_BASE_URL", "http://127.0.0.1:8768").strip()
    ZENKB_API_TOKEN = os.getenv("ZENKB_API_TOKEN", "").strip()
    ZENKB_COLLECTION_IDS = tuple(
        item.strip().lower()
        for item in os.getenv("ZENKB_COLLECTION_IDS", "").split(",")
        if item.strip()
    )
    ZENKB_SEARCH_DEADLINE_MS = max(
        1000, min(30000, int(os.getenv("ZENKB_SEARCH_DEADLINE_MS", "12000")))
    )
    ZENKB_ALLOW_DEGRADED = os.getenv("ZENKB_ALLOW_DEGRADED", "TRUE").upper() == "TRUE"

    # Reader Layer (M2)
    READER_ENABLED = os.getenv("READER_ENABLED", "TRUE").upper() == "TRUE"
    READER_MAX_UPLOAD_MB = max(
        1, min(500, int(os.getenv("READER_MAX_UPLOAD_MB", "100")))
    )
    READER_ASYNC_PARSE_THRESHOLD_BYTES = max(
        100_000, int(os.getenv("READER_ASYNC_PARSE_THRESHOLD_BYTES", "5242880"))
    )

    # Independent translation engine (v0.3.0 M3)
    TRANSLATION_ENABLED = os.getenv("TRANSLATION_ENABLED", "TRUE").upper() == "TRUE"
    TRANSLATION_PROVIDER = (
        os.getenv("TRANSLATION_PROVIDER", "openai_compatible").strip().lower()
    )
    LLM_TRANSLATION_MODEL = os.getenv("LLM_TRANSLATION_MODEL", "").strip()
    TRANSLATION_BASE_URL = os.getenv("TRANSLATION_BASE_URL", "").strip()
    TRANSLATION_API_KEY = os.getenv("TRANSLATION_API_KEY", "").strip()
    TRANSLATION_TEMPERATURE = float(os.getenv("TRANSLATION_TEMPERATURE", "0.1"))
    DEEPL_API_KEY = os.getenv("DEEPL_API_KEY", "").strip()
    DEEPL_API_URL = os.getenv("DEEPL_API_URL", "").strip()
    TRANSLATION_MAX_CONCURRENCY = max(
        1, min(10, int(os.getenv("TRANSLATION_MAX_CONCURRENCY", "3")))
    )
    TRANSLATION_BATCH_MAX_BLOCKS = max(
        1, min(20, int(os.getenv("TRANSLATION_BATCH_MAX_BLOCKS", "8")))
    )

    # DeepAgent M4 Features (Subagent, Skills, Long-Term Memory)
    DEEPAGENT_SUBAGENT_ENABLED = (
        os.getenv("DEEPAGENT_SUBAGENT_ENABLED", "TRUE").upper() == "TRUE"
    )
    LLM_RESEARCH_MODEL = os.getenv("LLM_RESEARCH_MODEL", "").strip()
    LLM_RESEARCH_TEMPERATURE = float(os.getenv("LLM_RESEARCH_TEMPERATURE", "0.1"))
    SKILLS_ENABLED = os.getenv("SKILLS_ENABLED", "TRUE").upper() == "TRUE"
    LONG_TERM_MEMORY_ENABLED = (
        os.getenv("LONG_TERM_MEMORY_ENABLED", "FALSE").upper() == "TRUE"
    )

    # Book Writing Studio (v0.4.0)
    WRITING_ENABLED = os.getenv("WRITING_ENABLED", "TRUE").upper() == "TRUE"
    WRITING_AI_ENABLED = os.getenv("WRITING_AI_ENABLED", "TRUE").upper() == "TRUE"
    WRITING_EXPORT_ENABLED = (
        os.getenv("WRITING_EXPORT_ENABLED", "TRUE").upper() == "TRUE"
    )
    LLM_WRITING_MODEL = os.getenv("LLM_WRITING_MODEL", "").strip()
    WRITING_BASE_URL = os.getenv("WRITING_BASE_URL", "").strip()
    WRITING_API_KEY = os.getenv("WRITING_API_KEY", "").strip()
    WRITING_TEMPERATURE = float(os.getenv("WRITING_TEMPERATURE", "0.4"))
    WRITING_EXPORT_DIR = os.getenv(
        "WRITING_EXPORT_DIR",
        str(BASE_DIR / "books_exports"),
    ).strip()
    WRITING_MAX_SNAPSHOTS_PER_CHAPTER = max(
        10, min(500, int(os.getenv("WRITING_MAX_SNAPSHOTS_PER_CHAPTER", "50")))
    )

    # Validation Checks
    # Check embedding dimension
    if (
        hasattr(embedding_model_instance, "dimension")
        and embedding_model_instance.dimension > 2000
    ):
        raise ValueError(
            f"Embedding dimension for Model: {EMBEDDING_MODEL} "
            f"has {embedding_model_instance.dimension} dimensions, which "
            f"exceeds the maximum of 2000 allowed by PGVector."
        )

    @classmethod
    def get_settings(cls):
        """Get all settings as a dictionary."""
        return {
            key: value
            for key, value in cls.__dict__.items()
            if not key.startswith("_") and not callable(value)
        }


# Create a config instance
config = Config()
