"""应用配置。

导入本模块时只读取环境变量并复用 ``app.bootstrap`` 的数据库解析结果；
嵌入模型、分块器、重排器与 FFmpeg 探测全部延后到首次使用，
因此 ``import app.config`` 不会下载模型或建立连接。
"""

import os
import shutil
from pathlib import Path
from types import MappingProxyType

from app.bootstrap import bootstrap, current_settings
from app.config import models
from app.infrastructure.local_settings import FIELD_GROUP

# Get the base directory of the project
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env_file = BASE_DIR / ".env"

_UNSET = object()

_ffmpeg_ready = False

# 唯一引导：解析数据库运行模式，并把选定环境文件补进进程环境。
_settings = current_settings() or bootstrap()


def is_ffmpeg_installed():
    """
    Check if ffmpeg is installed on the current system.

    Returns:
        bool: True if ffmpeg is installed, False otherwise.
    """
    return shutil.which("ffmpeg") is not None


def ensure_ffmpeg() -> None:
    """首次需要 FFmpeg 时探测 <DataDir>/tools/ffmpeg、系统 PATH，最后按需回退到 static_ffmpeg。"""
    global _ffmpeg_ready
    if _ffmpeg_ready:
        return
    if not is_ffmpeg_installed():
        from app.services.local_tools import resolve_ffmpeg_binary

        resolved, _source = resolve_ffmpeg_binary()
        if resolved:
            bin_dir = str(Path(resolved).parent)
            os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
            _ffmpeg_ready = True
            return
        try:
            import static_ffmpeg
        except ImportError as exc:
            raise ValueError(
                "当前未检测到 FFmpeg，请在「设置 → 运行与维护」一键下载或安装系统 FFmpeg 后重试。"
            ) from exc

        # ffmpeg installed on first call to add_paths(), threadsafe.
        static_ffmpeg.add_paths()
        # check if ffmpeg is installed again
        if not is_ffmpeg_installed():
            raise ValueError(
                "当前未检测到 FFmpeg，请在「设置 → 运行与维护」一键下载或安装系统 FFmpeg 后重试。"
            )
    _ffmpeg_ready = True


class Config:
    # Database：来自唯一引导解析器，导入期不会建目录或连接。
    APP_PROFILE = _settings.profile
    DATABASE_URL = _settings.url
    DATABASE_TARGET_ID = _settings.target_id
    DATABASE_CHECKPOINT_PATH = _settings.checkpoint_path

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
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "auto").strip().lower()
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
        os.getenv("DEV_AUTO_WRITE_FRONTEND_ENV", "FALSE").upper() == "TRUE"
    )
    DEV_FRONTEND_ENV_PATH = os.getenv(
        "DEV_FRONTEND_ENV_PATH",
        str(BASE_DIR.parent / "ty_web" / ".env.local"),
    )
    # Azure OpenAI credentials from environment variables
    AZURE_OPENAI_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT")
    AZURE_OPENAI_API_KEY = os.getenv("AZURE_OPENAI_API_KEY")

    # Reranker's Configuration | Pinecode, Cohere etc.
    RERANKERS_ENABLED = os.getenv("RERANKERS_ENABLED", "FALSE").upper() == "TRUE"
    RERANKERS_MODEL_NAME = os.getenv("RERANKERS_MODEL_NAME")
    RERANKERS_MODEL_TYPE = os.getenv("RERANKERS_MODEL_TYPE")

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
    TTS_BASE_URL = os.getenv("TTS_BASE_URL", "").strip()
    TTS_API_KEY = os.getenv("TTS_API_KEY", "").strip()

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

    # 惰性构造的模型相关对象：首次访问前保持未初始化。
    _embedding_model_instance = _UNSET
    _chunkers = None
    _reranker_instance = _UNSET

    @property
    def is_local(self) -> bool:
        return self.APP_PROFILE == "local"

    @property
    def embedding_dimension(self) -> int:
        """向量维度：优先使用显式配置，Server 缺省时才求值模型。"""
        if self.OPENAI_EMBEDDING_DIMENSION:
            return int(self.OPENAI_EMBEDDING_DIMENSION)
        if self.is_local:
            return 0
        return int(getattr(self.embedding_model_instance, "dimension", 0) or 0)

    @property
    def embedding_model_instance(self):
        """首次访问时才构造嵌入模型。"""
        if self._embedding_model_instance is _UNSET:
            self._embedding_model_instance = models.build_embedding_model(self)
        return self._embedding_model_instance

    def _get_chunkers(self):
        if self._chunkers is None:
            embedding_model = None
            if not self.is_local:
                embedding_model = self.embedding_model_instance
            self._chunkers = models.build_chunkers(embedding_model)
        return self._chunkers

    @property
    def chunker_instance(self):
        return self._get_chunkers()[0]

    @property
    def code_chunker_instance(self):
        return self._get_chunkers()[1]

    @property
    def reranker_instance(self):
        if self._reranker_instance is _UNSET:
            self._reranker_instance = models.build_reranker(self)
        return self._reranker_instance

    def apply_runtime_settings(self, values):
        updated = {k: values[k] for k in FIELD_GROUP if k in values}
        updated["LLM_SUMMARY_MODEL"] = updated.get(
            "LLM_SUMMARY_MODEL", self.LLM_SUMMARY_MODEL
        ) or updated.get("LLM_MODEL", self.LLM_MODEL)
        changed = {k for k, v in updated.items() if getattr(self, k) != v}
        self.__dict__.update(updated)
        return changed

    @classmethod
    def get_settings(cls):
        """Get all scalar settings as a dictionary without building models."""
        return {
            key: value
            for key, value in cls.__dict__.items()
            if not key.startswith("_")
            and not isinstance(value, property)
            and not callable(value)
        }


# Create a config instance
config = Config()

_ENV_BASELINE = MappingProxyType(
    {k: getattr(config, k) for k in FIELD_GROUP}
    | {"LLM_SUMMARY_MODEL": os.getenv("LLM_SUMMARY_MODEL")}
)
