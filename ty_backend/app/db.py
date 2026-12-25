import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from enum import Enum

from fastapi import Depends
from fastapi_users_db_sqlalchemy import (
    SQLAlchemyBaseUserTableUUID,
    SQLAlchemyUserDatabase,
)
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Enum as SQLAlchemyEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, relationship

from app.bootstrap import bootstrap
from app.config import config
from app.infrastructure.database.engine import make_engine
from app.infrastructure.database.types import (
    GUID,
    UTCDateTime,
    embedding_type,
    json_type,
    string_array_type,
    uuid_string_type,
)

if config.AUTH_TYPE == "GOOGLE":
    from fastapi_users_db_sqlalchemy import SQLAlchemyBaseOAuthAccountTableUUID

DATABASE_URL = config.DATABASE_URL
_settings = bootstrap()


def _embedding_column():
    """Local 不生成向量：保留可空占位列；Server 使用配置维度。"""
    return Column(embedding_type(), nullable=True)


class DocumentType(str, Enum):
    FILE = "FILE"
    NOTE = "NOTE"


class LogLevel(str, Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LogStatus(str, Enum):
    IN_PROGRESS = "IN_PROGRESS"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


class Permission(str, Enum):
    """
    Granular permissions for search space resources.
    Use '*' (FULL_ACCESS) to grant all permissions.
    """

    # Documents
    DOCUMENTS_CREATE = "documents:create"
    DOCUMENTS_READ = "documents:read"
    DOCUMENTS_UPDATE = "documents:update"
    DOCUMENTS_DELETE = "documents:delete"

    READER_READ = "reader:read"
    READER_UPDATE = "reader:update"
    BOOKS_READ = "books:read"
    BOOKS_UPDATE = "books:update"

    # Chats
    CHATS_CREATE = "chats:create"
    CHATS_READ = "chats:read"
    CHATS_UPDATE = "chats:update"
    CHATS_DELETE = "chats:delete"

    # Podcasts
    PODCASTS_CREATE = "podcasts:create"
    PODCASTS_READ = "podcasts:read"
    PODCASTS_UPDATE = "podcasts:update"
    PODCASTS_DELETE = "podcasts:delete"

    # Logs
    LOGS_READ = "logs:read"
    LOGS_DELETE = "logs:delete"

    # Members
    MEMBERS_INVITE = "members:invite"
    MEMBERS_VIEW = "members:view"
    MEMBERS_REMOVE = "members:remove"
    MEMBERS_MANAGE_ROLES = "members:manage_roles"

    # Roles
    ROLES_CREATE = "roles:create"
    ROLES_READ = "roles:read"
    ROLES_UPDATE = "roles:update"
    ROLES_DELETE = "roles:delete"

    # Search Space Settings
    SETTINGS_VIEW = "settings:view"
    SETTINGS_UPDATE = "settings:update"
    SETTINGS_DELETE = "settings:delete"  # Delete the entire search space

    # Full access wildcard
    FULL_ACCESS = "*"


# Predefined role permission sets for convenience
DEFAULT_ROLE_PERMISSIONS = {
    "Owner": [Permission.FULL_ACCESS.value],
    "Admin": [
        # Documents
        Permission.DOCUMENTS_CREATE.value,
        Permission.DOCUMENTS_READ.value,
        Permission.DOCUMENTS_UPDATE.value,
        Permission.DOCUMENTS_DELETE.value,
        # Chats
        Permission.CHATS_CREATE.value,
        Permission.CHATS_READ.value,
        Permission.CHATS_UPDATE.value,
        Permission.CHATS_DELETE.value,
        # Podcasts
        Permission.PODCASTS_CREATE.value,
        Permission.PODCASTS_READ.value,
        Permission.PODCASTS_UPDATE.value,
        Permission.PODCASTS_DELETE.value,
        # Logs
        Permission.LOGS_READ.value,
        Permission.LOGS_DELETE.value,
        # Members
        Permission.MEMBERS_INVITE.value,
        Permission.MEMBERS_VIEW.value,
        Permission.MEMBERS_REMOVE.value,
        Permission.MEMBERS_MANAGE_ROLES.value,
        # Roles
        Permission.ROLES_CREATE.value,
        Permission.ROLES_READ.value,
        Permission.ROLES_UPDATE.value,
        Permission.ROLES_DELETE.value,
        # Settings (no delete)
        Permission.SETTINGS_VIEW.value,
        Permission.SETTINGS_UPDATE.value,
    ],
    "Editor": [
        # Documents
        Permission.DOCUMENTS_CREATE.value,
        Permission.DOCUMENTS_READ.value,
        Permission.DOCUMENTS_UPDATE.value,
        Permission.DOCUMENTS_DELETE.value,
        # Chats
        Permission.CHATS_CREATE.value,
        Permission.CHATS_READ.value,
        Permission.CHATS_UPDATE.value,
        Permission.CHATS_DELETE.value,
        # Podcasts
        Permission.PODCASTS_CREATE.value,
        Permission.PODCASTS_READ.value,
        Permission.PODCASTS_UPDATE.value,
        Permission.PODCASTS_DELETE.value,
        # Logs
        Permission.LOGS_READ.value,
        # Members (view only)
        Permission.MEMBERS_VIEW.value,
        # Roles (read only)
        Permission.ROLES_READ.value,
        # Settings (view only)
        Permission.SETTINGS_VIEW.value,
    ],
    "Viewer": [
        # Documents (read only)
        Permission.DOCUMENTS_READ.value,
        # Chats (read only)
        Permission.CHATS_READ.value,
        # Podcasts (read only)
        Permission.PODCASTS_READ.value,
        # Logs (read only)
        Permission.LOGS_READ.value,
        # Members (view only)
        Permission.MEMBERS_VIEW.value,
        # Roles (read only)
        Permission.ROLES_READ.value,
        # Settings (view only)
        Permission.SETTINGS_VIEW.value,
    ],
}


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    @declared_attr
    def created_at(cls):  # noqa: N805
        return Column(
            UTCDateTime(),
            nullable=False,
            default=lambda: datetime.now(UTC),
            index=True,
        )


class BaseModel(Base):
    __abstract__ = True
    __allow_unmapped__ = True

    id = Column(Integer, primary_key=True, index=True)


class NewChatMessageRole(str, Enum):
    """Role enum for new chat messages."""

    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class NewChatThread(BaseModel, TimestampMixin):
    """
    Thread model for the new chat feature using assistant-ui.
    Each thread represents a conversation with message history.
    LangGraph checkpointer uses thread_id for state persistence.
    """

    __tablename__ = "new_chat_threads"

    title = Column(String(500), nullable=False, default="New Chat", index=True)
    archived = Column(Boolean, nullable=False, default=False)

    if _settings.is_local:
        # Local 会话身份：整数 ID 会被复用，删除后新会话不得读到旧 Saver 状态。
        session_uuid = Column(
            uuid_string_type(),
            nullable=False,
            unique=True,
            default=uuid.uuid4,
        )

    updated_at = Column(
        UTCDateTime(),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )

    # Foreign keys
    search_space_id = Column(
        Integer, ForeignKey("searchspaces.id", ondelete="CASCADE"), nullable=False
    )

    # Relationships
    search_space = relationship("SearchSpace", back_populates="new_chat_threads")
    messages = relationship(
        "NewChatMessage",
        back_populates="thread",
        order_by=lambda: (NewChatMessage.created_at, NewChatMessage.id),
        cascade="all, delete-orphan",
    )


class NewChatMessage(BaseModel, TimestampMixin):
    """
    Message model for the new chat feature.
    Stores individual messages in assistant-ui format.
    """

    __tablename__ = "new_chat_messages"

    role = Column(SQLAlchemyEnum(NewChatMessageRole), nullable=False)
    # Content stored as JSONB to support rich content (text, tool calls, etc.)
    content = Column(json_type(), nullable=False)

    # Foreign key to thread
    thread_id = Column(
        Integer,
        ForeignKey("new_chat_threads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Relationship
    thread = relationship("NewChatThread", back_populates="messages")


class Document(BaseModel, TimestampMixin):
    __tablename__ = "documents"

    title = Column(String, nullable=False, index=True)
    document_type = Column(SQLAlchemyEnum(DocumentType), nullable=False)
    document_metadata = Column(JSON, nullable=True)

    content = Column(Text, nullable=False)
    content_hash = Column(String, nullable=False, index=True, unique=True)
    unique_identifier_hash = Column(String, nullable=True, index=True, unique=True)
    embedding = _embedding_column()

    # BlockNote live editing state (NULL when never edited)
    blocknote_document = Column(json_type(), nullable=True)

    # blocknote background reindex flag
    content_needs_reindexing = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    # Track when document was last updated by indexers, processors, or editor
    updated_at = Column(UTCDateTime(), nullable=True, index=True)

    search_space_id = Column(
        Integer, ForeignKey("searchspaces.id", ondelete="CASCADE"), nullable=False
    )
    search_space = relationship("SearchSpace", back_populates="documents")
    chunks = relationship(
        "Chunk", back_populates="document", cascade="all, delete-orphan"
    )


class Chunk(BaseModel, TimestampMixin):
    __tablename__ = "chunks"

    content = Column(Text, nullable=False)
    embedding = _embedding_column()

    document_id = Column(
        Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    document = relationship("Document", back_populates="chunks")


class Podcast(BaseModel, TimestampMixin):
    """Podcast model for storing generated podcasts."""

    __tablename__ = "podcasts"

    title = Column(String(500), nullable=False)
    podcast_transcript = Column(
        json_type(), nullable=True
    )  # List of transcript entries
    file_location = Column(Text, nullable=True)  # Path to the audio file

    search_space_id = Column(
        Integer, ForeignKey("searchspaces.id", ondelete="CASCADE"), nullable=False
    )
    search_space = relationship("SearchSpace", back_populates="podcasts")


class SearchSpace(BaseModel, TimestampMixin):
    __tablename__ = "searchspaces"

    name = Column(String(100), nullable=False, index=True)
    description = Column(String(500), nullable=True)

    citations_enabled = Column(
        Boolean, nullable=False, default=True
    )  # Enable/disable citations
    qna_custom_instructions = Column(
        Text, nullable=True, default=""
    )  # User's custom instructions
    zenkb_collection_ids = Column(
        json_type(none_as_null=True), nullable=True, default=None
    )  # None=inherit global, []=disabled, [uuid,...]=bound collections

    user_id = Column(GUID(), ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    user = relationship("User", back_populates="search_spaces")

    documents = relationship(
        "Document",
        back_populates="search_space",
        order_by="Document.id",
        cascade="all, delete-orphan",
    )
    new_chat_threads = relationship(
        "NewChatThread",
        back_populates="search_space",
        order_by="NewChatThread.updated_at.desc()",
        cascade="all, delete-orphan",
    )
    podcasts = relationship(
        "Podcast",
        back_populates="search_space",
        order_by="Podcast.id.desc()",
        cascade="all, delete-orphan",
    )
    logs = relationship(
        "Log",
        back_populates="search_space",
        order_by="Log.id",
        cascade="all, delete-orphan",
    )

    # RBAC relationships
    roles = relationship(
        "SearchSpaceRole",
        back_populates="search_space",
        order_by="SearchSpaceRole.id",
        cascade="all, delete-orphan",
    )
    memberships = relationship(
        "SearchSpaceMembership",
        back_populates="search_space",
        order_by="SearchSpaceMembership.id",
        cascade="all, delete-orphan",
    )
    invites = relationship(
        "SearchSpaceInvite",
        back_populates="search_space",
        order_by="SearchSpaceInvite.id",
        cascade="all, delete-orphan",
    )


class Log(BaseModel, TimestampMixin):
    __tablename__ = "logs"

    level = Column(SQLAlchemyEnum(LogLevel), nullable=False, index=True)
    status = Column(SQLAlchemyEnum(LogStatus), nullable=False, index=True)
    message = Column(Text, nullable=False)
    source = Column(
        String(200), nullable=True, index=True
    )  # Service/component that generated the log
    log_metadata = Column(JSON, nullable=True, default={})  # Additional context data

    search_space_id = Column(
        Integer, ForeignKey("searchspaces.id", ondelete="CASCADE"), nullable=False
    )
    search_space = relationship("SearchSpace", back_populates="logs")


class SearchSpaceRole(BaseModel, TimestampMixin):
    """
    Custom roles that can be defined per search space.
    Each search space can have multiple roles with different permission sets.
    """

    __tablename__ = "search_space_roles"
    __table_args__ = (
        UniqueConstraint(
            "search_space_id",
            "name",
            name="uq_searchspace_role_name",
        ),
    )

    name = Column(String(100), nullable=False, index=True)
    description = Column(String(500), nullable=True)
    # List of Permission enum values (e.g., ["documents:read", "chats:create"])
    permissions = Column(string_array_type(), nullable=False, default=list)
    # Whether this role is assigned to new members by default when they join via invite
    is_default = Column(Boolean, nullable=False, default=False)
    # System roles (Owner, Admin, Editor, Viewer) cannot be deleted
    is_system_role = Column(Boolean, nullable=False, default=False)

    search_space_id = Column(
        Integer, ForeignKey("searchspaces.id", ondelete="CASCADE"), nullable=False
    )
    search_space = relationship("SearchSpace", back_populates="roles")

    memberships = relationship(
        "SearchSpaceMembership", back_populates="role", passive_deletes=True
    )
    invites = relationship(
        "SearchSpaceInvite", back_populates="role", passive_deletes=True
    )


class SearchSpaceMembership(BaseModel, TimestampMixin):
    """
    Tracks user membership in search spaces with their assigned role.
    Each user can be a member of multiple search spaces with different roles.
    """

    __tablename__ = "search_space_memberships"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "search_space_id",
            name="uq_user_searchspace_membership",
        ),
    )

    user_id = Column(GUID(), ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    search_space_id = Column(
        Integer, ForeignKey("searchspaces.id", ondelete="CASCADE"), nullable=False
    )
    role_id = Column(
        Integer,
        ForeignKey("search_space_roles.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Indicates if this user is the original creator/owner of the search space
    is_owner = Column(Boolean, nullable=False, default=False)
    # Timestamp when the user joined (via invite or as creator)
    joined_at = Column(
        UTCDateTime(),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    # Reference to the invite used to join (null if owner/creator)
    invited_by_invite_id = Column(
        Integer,
        ForeignKey("search_space_invites.id", ondelete="SET NULL"),
        nullable=True,
    )

    user = relationship("User", back_populates="search_space_memberships")
    search_space = relationship("SearchSpace", back_populates="memberships")
    role = relationship("SearchSpaceRole", back_populates="memberships")
    invited_by_invite = relationship(
        "SearchSpaceInvite", back_populates="used_by_memberships"
    )


class SearchSpaceInvite(BaseModel, TimestampMixin):
    """
    Invite links for search spaces.
    Users can create invite links with specific roles that others can use to join.
    """

    __tablename__ = "search_space_invites"

    # Unique invite code (used in invite URLs)
    invite_code = Column(String(64), nullable=False, unique=True, index=True)

    search_space_id = Column(
        Integer, ForeignKey("searchspaces.id", ondelete="CASCADE"), nullable=False
    )
    # Role to assign when invite is used (null means use default role)
    role_id = Column(
        Integer,
        ForeignKey("search_space_roles.id", ondelete="SET NULL"),
        nullable=True,
    )
    # User who created this invite
    created_by_id = Column(
        GUID(),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Expiration timestamp (null means never expires)
    expires_at = Column(UTCDateTime(), nullable=True)
    # Maximum number of times this invite can be used (null means unlimited)
    max_uses = Column(Integer, nullable=True)
    # Number of times this invite has been used
    uses_count = Column(Integer, nullable=False, default=0)
    # Whether this invite is currently active
    is_active = Column(Boolean, nullable=False, default=True)
    # Optional custom name/label for the invite
    name = Column(String(100), nullable=True)

    search_space = relationship("SearchSpace", back_populates="invites")
    role = relationship("SearchSpaceRole", back_populates="invites")
    created_by = relationship("User", back_populates="created_invites")
    used_by_memberships = relationship(
        "SearchSpaceMembership",
        back_populates="invited_by_invite",
        passive_deletes=True,
    )


if config.AUTH_TYPE == "GOOGLE":

    class OAuthAccount(SQLAlchemyBaseOAuthAccountTableUUID, Base):
        pass

    class User(SQLAlchemyBaseUserTableUUID, Base):
        oauth_accounts: Mapped[list[OAuthAccount]] = relationship(
            "OAuthAccount",
            lazy="joined",
            cascade="all, delete-orphan",
            passive_deletes=True,
        )
        search_spaces = relationship("SearchSpace", back_populates="user")

        # RBAC relationships
        search_space_memberships = relationship(
            "SearchSpaceMembership",
            back_populates="user",
            cascade="all, delete-orphan",
        )
        created_invites = relationship(
            "SearchSpaceInvite",
            back_populates="created_by",
            passive_deletes=True,
        )

        # Page usage tracking for ETL services
        pages_limit = Column(
            Integer,
            nullable=False,
            default=config.PAGES_LIMIT,
            server_default="500" if _settings.is_local else str(config.PAGES_LIMIT),
        )
        pages_used = Column(Integer, nullable=False, default=0, server_default="0")

else:

    class User(SQLAlchemyBaseUserTableUUID, Base):
        search_spaces = relationship("SearchSpace", back_populates="user")

        # RBAC relationships
        search_space_memberships = relationship(
            "SearchSpaceMembership",
            back_populates="user",
            cascade="all, delete-orphan",
        )
        created_invites = relationship(
            "SearchSpaceInvite",
            back_populates="created_by",
            passive_deletes=True,
        )

        # Page usage tracking for ETL services
        pages_limit = Column(
            Integer,
            nullable=False,
            default=config.PAGES_LIMIT,
            server_default="500" if _settings.is_local else str(config.PAGES_LIMIT),
        )
        pages_used = Column(Integer, nullable=False, default=0, server_default="0")


# ---------------------------------------------------------------------------
# Reader Layer (v0.3.0 M2)
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    return datetime.now(UTC)


class ReaderItem(BaseModel, TimestampMixin):
    """A unified library entry backed by ZenKB, a local document, upload or URL."""

    __tablename__ = "reader_items"
    __table_args__ = (
        UniqueConstraint(
            "search_space_id",
            "source_type",
            "source_id",
            name="uq_reader_item_source",
        ),
    )

    search_space_id = Column(
        Integer,
        ForeignKey("searchspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_type = Column(String(32), nullable=False, index=True)
    source_id = Column(String(255), nullable=False)
    source_collection_id = Column(String(128), nullable=True)
    source_revision_id = Column(String(128), nullable=True)
    title = Column(String(500), nullable=False)
    author = Column(String(300), nullable=True)
    kind = Column(String(16), nullable=False, default="article")
    format = Column(String(32), nullable=False)
    source_lang = Column(String(16), nullable=False, default="auto")
    parse_status = Column(String(32), nullable=False, default="pending", index=True)
    parse_error = Column(Text, nullable=True)
    total_chapters = Column(Integer, nullable=False, default=0)
    total_blocks = Column(Integer, nullable=False, default=0)
    item_metadata = Column(json_type(), nullable=True)
    updated_at = Column(
        UTCDateTime(),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        index=True,
    )


class ReaderChapter(BaseModel, TimestampMixin):
    """A node in a Reader item's flat-ordered, multi-level table of contents."""

    __tablename__ = "reader_chapters"
    __table_args__ = (
        Index("ix_reader_chapters_item_order", "reader_item_id", "order_index"),
    )

    reader_item_id = Column(
        Integer,
        ForeignKey("reader_items.id", ondelete="CASCADE"),
        nullable=False,
    )
    parent_id = Column(
        Integer,
        ForeignKey("reader_chapters.id", ondelete="CASCADE"),
        nullable=True,
    )
    chapter_key = Column(String(128), nullable=False)
    order_index = Column(Integer, nullable=False, default=0)
    level = Column(Integer, nullable=False, default=1)
    title = Column(String(500), nullable=False)
    locator = Column(json_type(), nullable=True)
    block_count = Column(Integer, nullable=False, default=0)
    char_count = Column(Integer, nullable=False, default=0)


class ReaderBlock(BaseModel, TimestampMixin):
    """An ordered, translatable unit of a Reader chapter."""

    __tablename__ = "reader_blocks"
    __table_args__ = (
        Index("ix_reader_blocks_chapter_order", "chapter_id", "order_index"),
        Index("ix_reader_blocks_item_hash", "reader_item_id", "content_hash"),
    )

    reader_item_id = Column(
        Integer,
        ForeignKey("reader_items.id", ondelete="CASCADE"),
        nullable=False,
    )
    chapter_id = Column(
        Integer,
        ForeignKey("reader_chapters.id", ondelete="CASCADE"),
        nullable=False,
    )
    order_index = Column(Integer, nullable=False, default=0)
    block_type = Column(String(32), nullable=False, default="paragraph")
    source_text = Column(Text, nullable=False)
    content_hash = Column(String(64), nullable=False, index=True)
    locator = Column(json_type(), nullable=True)
    translatable = Column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class BlockTranslation(BaseModel, TimestampMixin):
    """Cached or user-edited translation for one block and language/style pair."""

    __tablename__ = "block_translations"
    __table_args__ = (
        UniqueConstraint(
            "block_id", "target_lang", "style", name="uq_block_translation"
        ),
        Index(
            "ix_block_translations_hash_lookup",
            "content_hash",
            "target_lang",
            "provider",
        ),
    )

    block_id = Column(
        Integer,
        ForeignKey("reader_blocks.id", ondelete="CASCADE"),
        nullable=False,
    )
    reader_item_id = Column(
        Integer,
        ForeignKey("reader_items.id", ondelete="CASCADE"),
        nullable=False,
    )
    chapter_id = Column(
        Integer,
        ForeignKey("reader_chapters.id", ondelete="CASCADE"),
        nullable=False,
    )
    content_hash = Column(String(64), nullable=False, index=True)
    target_lang = Column(String(16), nullable=False)
    style = Column(String(32), nullable=False, default="standard")
    translated_text = Column(Text, nullable=False)
    provider = Column(String(32), nullable=False)
    model_name = Column(String(128), nullable=False)
    is_user_edited = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    updated_at = Column(
        UTCDateTime(),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        index=True,
    )


class ReadingProgress(BaseModel, TimestampMixin):
    """Per-user reading position, bookmarks and typography preferences."""

    __tablename__ = "reading_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "reader_item_id", name="uq_user_reader_progress"),
    )

    user_id = Column(
        GUID(),
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
    )
    reader_item_id = Column(
        Integer,
        ForeignKey("reader_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    last_chapter_id = Column(Integer, nullable=True)
    last_block_id = Column(Integer, nullable=True)
    progress_percent = Column(Float, nullable=False, default=0.0)
    bookmarks = Column(json_type(), nullable=False, default=list)
    view_prefs = Column(json_type(), nullable=False, default=dict)
    last_read_at = Column(UTCDateTime(), nullable=False, default=_utcnow)


class ReaderGlossaryTerm(BaseModel, TimestampMixin):
    """A space-wide (reader_item_id NULL) or per-book terminology mapping."""

    __tablename__ = "reader_glossary_terms"
    __table_args__ = (
        Index(
            "uq_reader_glossary_term",
            "search_space_id",
            func.coalesce(text("reader_item_id"), 0),
            func.lower(text("source_term")),
            unique=True,
        ),
    )

    search_space_id = Column(
        Integer,
        ForeignKey("searchspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reader_item_id = Column(
        Integer,
        ForeignKey("reader_items.id", ondelete="CASCADE"),
        nullable=True,
    )
    source_term = Column(String(500), nullable=False)
    target_term = Column(String(500), nullable=False)
    notes = Column(Text, nullable=True)


class TranslationJob(BaseModel, TimestampMixin):
    """Persistent status for a background chapter/book translation job."""

    __tablename__ = "translation_jobs"

    search_space_id = Column(
        Integer,
        ForeignKey("searchspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reader_item_id = Column(
        Integer,
        ForeignKey("reader_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chapter_id = Column(
        Integer,
        ForeignKey("reader_chapters.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_lang = Column(String(16), nullable=False)
    style = Column(String(32), nullable=False, default="standard")
    status = Column(String(32), nullable=False, default="queued", index=True)
    total_blocks = Column(Integer, nullable=False, default=0)
    completed_blocks = Column(Integer, nullable=False, default=0)
    skipped_blocks = Column(Integer, nullable=False, default=0)
    failed_blocks = Column(Integer, nullable=False, default=0)
    celery_task_id = Column(String(255), nullable=True)
    error_message = Column(Text, nullable=True)
    created_by_id = Column(
        GUID(),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at = Column(
        UTCDateTime(),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        index=True,
    )


class ReaderAnnotation(BaseModel, TimestampMixin):
    """A reader highlight and annotation card attached to a block (v0.7.0 M1)."""

    __tablename__ = "reader_annotations"
    __table_args__ = (
        Index("ix_reader_annotations_space_item", "search_space_id", "reader_item_id"),
        Index("ix_reader_annotations_item_chapter", "reader_item_id", "chapter_id"),
        Index("ix_reader_annotations_item_hash", "reader_item_id", "content_hash"),
    )

    search_space_id = Column(
        Integer,
        ForeignKey("searchspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reader_item_id = Column(
        Integer,
        ForeignKey("reader_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chapter_id = Column(
        Integer,
        ForeignKey("reader_chapters.id", ondelete="SET NULL"),
        nullable=True,
    )
    block_id = Column(
        Integer,
        ForeignKey("reader_blocks.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_id = Column(
        GUID(),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    target_side = Column(
        String(16), nullable=False, default="source", server_default="source"
    )
    target_lang = Column(String(16), nullable=True)
    translation_style = Column(String(32), nullable=True)
    quote_text = Column(Text, nullable=False)
    content_hash = Column(String(64), nullable=False, index=True)
    start_offset = Column(Integer, nullable=True)
    end_offset = Column(Integer, nullable=True)
    color = Column(String(16), nullable=False, default="amber", server_default="amber")
    kind = Column(String(32), nullable=False, default="note", server_default="note")
    note_text = Column(Text, nullable=False, default="", server_default="")
    tags = Column(
        json_type(), nullable=False, default=list, server_default=text("'[]'")
    )
    is_orphaned = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    updated_at = Column(
        UTCDateTime(),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        index=True,
    )


# ---------------------------------------------------------------------------
# Book Writing Studio (v0.4.0 M1)
# ---------------------------------------------------------------------------


class Book(BaseModel, TimestampMixin):
    """A book project scoped to exactly one search space."""

    __tablename__ = "books"
    __table_args__ = (
        Index("ix_books_space_updated", "search_space_id", text("updated_at DESC")),
    )

    search_space_id = Column(
        Integer,
        ForeignKey("searchspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_by_id = Column(
        GUID(),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    title = Column(String(500), nullable=False)
    subtitle = Column(String(500), nullable=True)
    author = Column(String(300), nullable=True)
    book_type = Column(
        String(32), nullable=False, default="nonfiction", server_default="nonfiction"
    )
    language = Column(
        String(16), nullable=False, default="zh-CN", server_default="zh-CN"
    )
    status = Column(
        String(32), nullable=False, default="planning", server_default="planning"
    )
    description = Column(Text, nullable=True)
    target_audience = Column(String(500), nullable=True)
    target_word_count = Column(
        Integer, nullable=False, default=50000, server_default="50000"
    )
    style_guide = Column(
        json_type(),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    source_scope = Column(
        json_type(),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    cover_config = Column(
        json_type(),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    linked_reader_item_id = Column(
        Integer,
        ForeignKey("reader_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    total_chapters = Column(Integer, nullable=False, default=0, server_default="0")
    total_word_count = Column(Integer, nullable=False, default=0, server_default="0")
    updated_at = Column(
        UTCDateTime(),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        index=True,
    )


class BookChapter(BaseModel, TimestampMixin):
    """A node of the multi-level卷/章/节 outline tree with its Markdown body."""

    __tablename__ = "book_chapters"
    __table_args__ = (
        UniqueConstraint("book_id", "chapter_key", name="uq_book_chapter_key"),
        Index("ix_book_chapters_book_order", "book_id", "order_index"),
    )

    book_id = Column(
        Integer,
        ForeignKey("books.id", ondelete="CASCADE"),
        nullable=False,
    )
    parent_id = Column(
        Integer,
        ForeignKey("book_chapters.id", ondelete="CASCADE"),
        nullable=True,
    )
    chapter_key = Column(String(128), nullable=False)
    node_kind = Column(
        String(16), nullable=False, default="chapter", server_default="chapter"
    )
    order_index = Column(Integer, nullable=False, default=0, server_default="0")
    level = Column(Integer, nullable=False, default=1, server_default="1")
    title = Column(String(500), nullable=False)
    status = Column(String(32), nullable=False, default="idea", server_default="idea")
    outline_brief = Column(Text, nullable=True)
    beat_sheet = Column(
        json_type(),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    content_md = Column(Text, nullable=False, default="", server_default="")
    summary = Column(Text, nullable=True)
    summary_is_manual = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    citations_json = Column(
        json_type(),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    word_count = Column(Integer, nullable=False, default=0, server_default="0")
    target_word_count = Column(Integer, nullable=True)
    content_hash = Column(String(64), nullable=False, default="", server_default="")
    version = Column(Integer, nullable=False, default=1, server_default="1")
    updated_at = Column(
        UTCDateTime(),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        index=True,
    )


class BookChapterSnapshot(BaseModel, TimestampMixin):
    """An immutable snapshot of one chapter, used for diffing and rollback."""

    __tablename__ = "book_chapter_snapshots"
    __table_args__ = (
        Index("ix_book_snapshots_chapter_created", "chapter_id", "created_at"),
    )

    book_id = Column(
        Integer,
        ForeignKey("books.id", ondelete="CASCADE"),
        nullable=False,
    )
    chapter_id = Column(
        Integer,
        ForeignKey("book_chapters.id", ondelete="CASCADE"),
        nullable=False,
    )
    version = Column(Integer, nullable=False, default=1, server_default="1")
    trigger = Column(String(32), nullable=False)
    label = Column(String(200), nullable=True)
    title = Column(String(500), nullable=False)
    outline_brief = Column(Text, nullable=True)
    content_md = Column(Text, nullable=False, default="", server_default="")
    word_count = Column(Integer, nullable=False, default=0, server_default="0")
    created_by_id = Column(
        GUID(),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )


class BookEntity(BaseModel, TimestampMixin):
    """The unified dual-mode truth library (glossary/concept/argument or character/world)."""

    __tablename__ = "book_entities"
    __table_args__ = (
        UniqueConstraint("book_id", "entity_type", "name", name="uq_book_entity_name"),
        Index("ix_book_entities_book_type", "book_id", "entity_type"),
    )

    book_id = Column(
        Integer,
        ForeignKey("books.id", ondelete="CASCADE"),
        nullable=False,
    )
    entity_type = Column(String(32), nullable=False)
    name = Column(String(300), nullable=False)
    aliases = Column(
        json_type(), nullable=False, default=list, server_default=text("'[]'")
    )
    summary = Column(Text, nullable=False, default="", server_default="")
    attributes = Column(
        json_type(), nullable=False, default=dict, server_default=text("'{}'")
    )
    chapter_ids = Column(
        json_type(), nullable=False, default=list, server_default=text("'[]'")
    )
    is_always_inject = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")
    source_refs = Column(
        json_type(), nullable=False, default=list, server_default=text("'[]'")
    )
    updated_at = Column(
        UTCDateTime(),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        index=True,
    )


class BookChapterSource(BaseModel, TimestampMixin):
    """A reader excerpt, note or ZenKB chunk bound to a chapter or the whole book."""

    __tablename__ = "book_chapter_sources"
    __table_args__ = (Index("ix_book_sources_book_chapter", "book_id", "chapter_id"),)

    book_id = Column(
        Integer,
        ForeignKey("books.id", ondelete="CASCADE"),
        nullable=False,
    )
    chapter_id = Column(
        Integer,
        ForeignKey("book_chapters.id", ondelete="CASCADE"),
        nullable=True,
    )
    source_type = Column(String(32), nullable=False)
    source_ref_id = Column(String(255), nullable=True)
    citation_key = Column(String(64), nullable=True)
    title = Column(String(500), nullable=False)
    excerpt = Column(Text, nullable=False, default="", server_default="")
    locator = Column(json_type(), nullable=True)
    usage_role = Column(
        String(32), nullable=False, default="evidence", server_default="evidence"
    )
    author_note = Column(Text, nullable=True)


class BookJob(BaseModel, TimestampMixin):
    """A background drafting, consistency-check, bible-sync or export job."""

    __tablename__ = "book_jobs"
    __table_args__ = (Index("ix_book_jobs_book_status", "book_id", "status"),)

    search_space_id = Column(
        Integer,
        ForeignKey("searchspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    book_id = Column(
        Integer,
        ForeignKey("books.id", ondelete="CASCADE"),
        nullable=False,
    )
    chapter_id = Column(
        Integer,
        ForeignKey("book_chapters.id", ondelete="SET NULL"),
        nullable=True,
    )
    job_type = Column(String(32), nullable=False)
    status = Column(
        String(32),
        nullable=False,
        default="queued",
        server_default="queued",
        index=True,
    )
    params = Column(
        json_type(), nullable=False, default=dict, server_default=text("'{}'")
    )
    progress_current = Column(Integer, nullable=False, default=0, server_default="0")
    progress_total = Column(Integer, nullable=False, default=0, server_default="0")
    progress_message = Column(String(500), nullable=True)
    result_payload = Column(json_type(), nullable=True)
    artifact_path = Column(String(500), nullable=True)
    celery_task_id = Column(String(255), nullable=True)
    error_message = Column(Text, nullable=True)
    created_by_id = Column(
        GUID(),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at = Column(
        UTCDateTime(),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        index=True,
    )


class BookProposal(BaseModel, TimestampMixin):
    """A human-in-the-loop proposal awaiting author approval."""

    __tablename__ = "book_proposals"
    __table_args__ = (Index("ix_book_proposals_book_status", "book_id", "status"),)

    book_id = Column(
        Integer,
        ForeignKey("books.id", ondelete="CASCADE"),
        nullable=False,
    )
    chapter_id = Column(
        Integer,
        ForeignKey("book_chapters.id", ondelete="CASCADE"),
        nullable=True,
    )
    proposal_type = Column(String(32), nullable=False)
    target_id = Column(Integer, nullable=True)
    title = Column(String(300), nullable=False)
    rationale = Column(Text, nullable=False, default="", server_default="")
    payload = Column(
        json_type(), nullable=False, default=dict, server_default=text("'{}'")
    )
    status = Column(
        String(32), nullable=False, default="pending", server_default="pending"
    )
    source_job_id = Column(
        Integer,
        ForeignKey("book_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_by_id = Column(
        GUID(),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at = Column(UTCDateTime(), nullable=True)


class BookConsistencyReport(BaseModel, TimestampMixin):
    """A cross-chapter consistency audit result."""

    __tablename__ = "book_consistency_reports"

    book_id = Column(
        Integer,
        ForeignKey("books.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    scope = Column(
        String(32), nullable=False, default="chapter", server_default="chapter"
    )
    target_chapter_ids = Column(
        json_type(), nullable=False, default=list, server_default=text("'[]'")
    )
    summary = Column(Text, nullable=False, default="", server_default="")
    issues = Column(
        json_type(), nullable=False, default=list, server_default=text("'[]'")
    )
    error_count = Column(Integer, nullable=False, default=0, server_default="0")
    warning_count = Column(Integer, nullable=False, default=0, server_default="0")
    job_id = Column(
        Integer,
        ForeignKey("book_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )


engine = make_engine(_settings)
async_session_maker = async_sessionmaker(engine, expire_on_commit=False)


async def setup_indexes(target_engine=None):
    """创建 PG 专属向量/全文索引；显式传入引擎时不使用模块级引擎。"""
    async with (target_engine or engine).begin() as conn:
        # Create indexes
        # Document Summary Indexes
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS document_vector_index ON documents USING hnsw (embedding public.vector_cosine_ops)"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS document_search_index ON documents USING gin (to_tsvector('english', content))"
            )
        )
        # Document Chuck Indexes
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS chucks_vector_index ON chunks USING hnsw (embedding public.vector_cosine_ops)"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS chucks_search_index ON chunks USING gin (to_tsvector('english', content))"
            )
        )


async def create_db_and_tables():
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    await setup_indexes()


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_maker() as session:
        yield session


if config.AUTH_TYPE == "GOOGLE":

    async def get_user_db(session: AsyncSession = Depends(get_async_session)):
        yield SQLAlchemyUserDatabase(session, User, OAuthAccount)

else:

    async def get_user_db(session: AsyncSession = Depends(get_async_session)):
        yield SQLAlchemyUserDatabase(session, User)


def has_permission(user_permissions: list[str], required_permission: str) -> bool:
    """
    Check if the user has the required permission.
    Supports wildcard (*) for full access.

    Args:
        user_permissions: List of permission strings the user has
        required_permission: The permission string to check for

    Returns:
        True if user has the permission, False otherwise
    """
    if not user_permissions:
        return False

    # Full access wildcard grants all permissions
    if Permission.FULL_ACCESS.value in user_permissions:
        return True

    return required_permission in user_permissions


def has_any_permission(
    user_permissions: list[str], required_permissions: list[str]
) -> bool:
    """
    Check if the user has any of the required permissions.

    Args:
        user_permissions: List of permission strings the user has
        required_permissions: List of permission strings to check for (any match)

    Returns:
        True if user has at least one of the permissions, False otherwise
    """
    if not user_permissions:
        return False

    if Permission.FULL_ACCESS.value in user_permissions:
        return True

    return any(perm in user_permissions for perm in required_permissions)


def has_all_permissions(
    user_permissions: list[str], required_permissions: list[str]
) -> bool:
    """
    Check if the user has all of the required permissions.

    Args:
        user_permissions: List of permission strings the user has
        required_permissions: List of permission strings to check for (all must match)

    Returns:
        True if user has all of the permissions, False otherwise
    """
    if not user_permissions:
        return False

    if Permission.FULL_ACCESS.value in user_permissions:
        return True

    return all(perm in user_permissions for perm in required_permissions)


def get_default_roles_config() -> list[dict]:
    """
    Get the configuration for default system roles.
    These roles are created automatically when a search space is created.

    Returns:
        List of role configurations with name, description, permissions, and flags
    """
    return [
        {
            "name": "Owner",
            "description": "Full access to all search space resources and settings",
            "permissions": DEFAULT_ROLE_PERMISSIONS["Owner"],
            "is_default": False,
            "is_system_role": True,
        },
        {
            "name": "Admin",
            "description": "Can manage most resources except deleting the search space",
            "permissions": DEFAULT_ROLE_PERMISSIONS["Admin"],
            "is_default": False,
            "is_system_role": True,
        },
        {
            "name": "Editor",
            "description": "Can create and edit documents, chats, and podcasts",
            "permissions": DEFAULT_ROLE_PERMISSIONS["Editor"],
            "is_default": True,  # Default role for new members via invite
            "is_system_role": True,
        },
        {
            "name": "Viewer",
            "description": "Read-only access to search space resources",
            "permissions": DEFAULT_ROLE_PERMISSIONS["Viewer"],
            "is_default": False,
            "is_system_role": True,
        },
    ]
