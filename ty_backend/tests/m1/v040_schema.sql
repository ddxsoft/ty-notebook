-- Frozen from 3c752f0:ty_backend/app/db.py, JWT, 768 dimensions, default PAGES_LIMIT.

CREATE TYPE newchatmessagerole AS ENUM ('USER', 'ASSISTANT', 'SYSTEM');

CREATE TYPE documenttype AS ENUM ('FILE', 'NOTE');

CREATE TYPE loglevel AS ENUM ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL');

CREATE TYPE logstatus AS ENUM ('IN_PROGRESS', 'SUCCESS', 'FAILED');

CREATE TABLE "user" (
	pages_limit INTEGER DEFAULT '999999999' NOT NULL,
	pages_used INTEGER DEFAULT '0' NOT NULL,
	id UUID NOT NULL,
	email VARCHAR(320) NOT NULL,
	hashed_password VARCHAR(1024) NOT NULL,
	is_active BOOLEAN NOT NULL,
	is_superuser BOOLEAN NOT NULL,
	is_verified BOOLEAN NOT NULL,
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX ix_user_email ON "user" (email);

CREATE TABLE searchspaces (
	name VARCHAR(100) NOT NULL,
	description VARCHAR(500),
	citations_enabled BOOLEAN NOT NULL,
	qna_custom_instructions TEXT,
	zenkb_collection_ids JSONB,
	user_id UUID NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id) REFERENCES "user" (id) ON DELETE CASCADE
);

CREATE INDEX ix_searchspaces_created_at ON searchspaces (created_at);

CREATE INDEX ix_searchspaces_name ON searchspaces (name);

CREATE INDEX ix_searchspaces_id ON searchspaces (id);

CREATE TABLE new_chat_threads (
	title VARCHAR(500) NOT NULL,
	archived BOOLEAN NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	search_space_id INTEGER NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE
);

CREATE INDEX ix_new_chat_threads_created_at ON new_chat_threads (created_at);

CREATE INDEX ix_new_chat_threads_updated_at ON new_chat_threads (updated_at);

CREATE INDEX ix_new_chat_threads_title ON new_chat_threads (title);

CREATE INDEX ix_new_chat_threads_id ON new_chat_threads (id);

CREATE TABLE documents (
	title VARCHAR NOT NULL,
	document_type documenttype NOT NULL,
	document_metadata JSON,
	content TEXT NOT NULL,
	content_hash VARCHAR NOT NULL,
	unique_identifier_hash VARCHAR,
	embedding VECTOR(768),
	blocknote_document JSONB,
	content_needs_reindexing BOOLEAN DEFAULT false NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE,
	search_space_id INTEGER NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE
);

CREATE INDEX ix_documents_created_at ON documents (created_at);

CREATE INDEX ix_documents_updated_at ON documents (updated_at);

CREATE UNIQUE INDEX ix_documents_unique_identifier_hash ON documents (unique_identifier_hash);

CREATE INDEX ix_documents_title ON documents (title);

CREATE UNIQUE INDEX ix_documents_content_hash ON documents (content_hash);

CREATE INDEX ix_documents_id ON documents (id);

CREATE TABLE podcasts (
	title VARCHAR(500) NOT NULL,
	podcast_transcript JSONB,
	file_location TEXT,
	search_space_id INTEGER NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE
);

CREATE INDEX ix_podcasts_id ON podcasts (id);

CREATE INDEX ix_podcasts_created_at ON podcasts (created_at);

CREATE TABLE logs (
	level loglevel NOT NULL,
	status logstatus NOT NULL,
	message TEXT NOT NULL,
	source VARCHAR(200),
	log_metadata JSON,
	search_space_id INTEGER NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE
);

CREATE INDEX ix_logs_id ON logs (id);

CREATE INDEX ix_logs_created_at ON logs (created_at);

CREATE INDEX ix_logs_status ON logs (status);

CREATE INDEX ix_logs_level ON logs (level);

CREATE INDEX ix_logs_source ON logs (source);

CREATE TABLE search_space_roles (
	name VARCHAR(100) NOT NULL,
	description VARCHAR(500),
	permissions VARCHAR[] NOT NULL,
	is_default BOOLEAN NOT NULL,
	is_system_role BOOLEAN NOT NULL,
	search_space_id INTEGER NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_searchspace_role_name UNIQUE (search_space_id, name),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE
);

CREATE INDEX ix_search_space_roles_id ON search_space_roles (id);

CREATE INDEX ix_search_space_roles_name ON search_space_roles (name);

CREATE INDEX ix_search_space_roles_created_at ON search_space_roles (created_at);

CREATE TABLE reader_items (
	search_space_id INTEGER NOT NULL,
	source_type VARCHAR(32) NOT NULL,
	source_id VARCHAR(255) NOT NULL,
	source_collection_id VARCHAR(128),
	source_revision_id VARCHAR(128),
	title VARCHAR(500) NOT NULL,
	author VARCHAR(300),
	kind VARCHAR(16) NOT NULL,
	format VARCHAR(32) NOT NULL,
	source_lang VARCHAR(16) NOT NULL,
	parse_status VARCHAR(32) NOT NULL,
	parse_error TEXT,
	total_chapters INTEGER NOT NULL,
	total_blocks INTEGER NOT NULL,
	item_metadata JSONB,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_reader_item_source UNIQUE (search_space_id, source_type, source_id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE
);

CREATE INDEX ix_reader_items_source_type ON reader_items (source_type);

CREATE INDEX ix_reader_items_updated_at ON reader_items (updated_at);

CREATE INDEX ix_reader_items_search_space_id ON reader_items (search_space_id);

CREATE INDEX ix_reader_items_parse_status ON reader_items (parse_status);

CREATE INDEX ix_reader_items_id ON reader_items (id);

CREATE INDEX ix_reader_items_created_at ON reader_items (created_at);

CREATE TABLE new_chat_messages (
	role newchatmessagerole NOT NULL,
	content JSONB NOT NULL,
	thread_id INTEGER NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(thread_id) REFERENCES new_chat_threads (id) ON DELETE CASCADE
);

CREATE INDEX ix_new_chat_messages_created_at ON new_chat_messages (created_at);

CREATE INDEX ix_new_chat_messages_thread_id ON new_chat_messages (thread_id);

CREATE INDEX ix_new_chat_messages_id ON new_chat_messages (id);

CREATE TABLE chunks (
	content TEXT NOT NULL,
	embedding VECTOR(768),
	document_id INTEGER NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_chunks_created_at ON chunks (created_at);

CREATE INDEX ix_chunks_id ON chunks (id);

CREATE TABLE search_space_invites (
	invite_code VARCHAR(64) NOT NULL,
	search_space_id INTEGER NOT NULL,
	role_id INTEGER,
	created_by_id UUID,
	expires_at TIMESTAMP WITH TIME ZONE,
	max_uses INTEGER,
	uses_count INTEGER NOT NULL,
	is_active BOOLEAN NOT NULL,
	name VARCHAR(100),
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE,
	FOREIGN KEY(role_id) REFERENCES search_space_roles (id) ON DELETE SET NULL,
	FOREIGN KEY(created_by_id) REFERENCES "user" (id) ON DELETE SET NULL
);

CREATE INDEX ix_search_space_invites_created_at ON search_space_invites (created_at);

CREATE INDEX ix_search_space_invites_id ON search_space_invites (id);

CREATE UNIQUE INDEX ix_search_space_invites_invite_code ON search_space_invites (invite_code);

CREATE TABLE reader_chapters (
	reader_item_id INTEGER NOT NULL,
	parent_id INTEGER,
	chapter_key VARCHAR(128) NOT NULL,
	order_index INTEGER NOT NULL,
	level INTEGER NOT NULL,
	title VARCHAR(500) NOT NULL,
	locator JSONB,
	block_count INTEGER NOT NULL,
	char_count INTEGER NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(reader_item_id) REFERENCES reader_items (id) ON DELETE CASCADE,
	FOREIGN KEY(parent_id) REFERENCES reader_chapters (id) ON DELETE CASCADE
);

CREATE INDEX ix_reader_chapters_item_order ON reader_chapters (reader_item_id, order_index);

CREATE INDEX ix_reader_chapters_id ON reader_chapters (id);

CREATE INDEX ix_reader_chapters_created_at ON reader_chapters (created_at);

CREATE TABLE reading_progress (
	user_id UUID NOT NULL,
	reader_item_id INTEGER NOT NULL,
	last_chapter_id INTEGER,
	last_block_id INTEGER,
	progress_percent FLOAT NOT NULL,
	bookmarks JSONB NOT NULL,
	view_prefs JSONB NOT NULL,
	last_read_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_user_reader_progress UNIQUE (user_id, reader_item_id),
	FOREIGN KEY(user_id) REFERENCES "user" (id) ON DELETE CASCADE,
	FOREIGN KEY(reader_item_id) REFERENCES reader_items (id) ON DELETE CASCADE
);

CREATE INDEX ix_reading_progress_created_at ON reading_progress (created_at);

CREATE INDEX ix_reading_progress_id ON reading_progress (id);

CREATE INDEX ix_reading_progress_reader_item_id ON reading_progress (reader_item_id);

CREATE TABLE reader_glossary_terms (
	search_space_id INTEGER NOT NULL,
	reader_item_id INTEGER,
	source_term VARCHAR(500) NOT NULL,
	target_term VARCHAR(500) NOT NULL,
	notes TEXT,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE,
	FOREIGN KEY(reader_item_id) REFERENCES reader_items (id) ON DELETE CASCADE
);

CREATE INDEX ix_reader_glossary_terms_id ON reader_glossary_terms (id);

CREATE UNIQUE INDEX uq_reader_glossary_term ON reader_glossary_terms (search_space_id, coalesce(reader_item_id, 0), lower(source_term));

CREATE INDEX ix_reader_glossary_terms_created_at ON reader_glossary_terms (created_at);

CREATE INDEX ix_reader_glossary_terms_search_space_id ON reader_glossary_terms (search_space_id);

CREATE TABLE books (
	search_space_id INTEGER NOT NULL,
	created_by_id UUID,
	title VARCHAR(500) NOT NULL,
	subtitle VARCHAR(500),
	author VARCHAR(300),
	book_type VARCHAR(32) DEFAULT 'nonfiction' NOT NULL,
	language VARCHAR(16) DEFAULT 'zh-CN' NOT NULL,
	status VARCHAR(32) DEFAULT 'planning' NOT NULL,
	description TEXT,
	target_audience VARCHAR(500),
	target_word_count INTEGER DEFAULT '50000' NOT NULL,
	style_guide JSONB DEFAULT '{}'::jsonb NOT NULL,
	source_scope JSONB DEFAULT '{}'::jsonb NOT NULL,
	cover_config JSONB DEFAULT '{}'::jsonb NOT NULL,
	linked_reader_item_id INTEGER,
	total_chapters INTEGER DEFAULT '0' NOT NULL,
	total_word_count INTEGER DEFAULT '0' NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE,
	FOREIGN KEY(created_by_id) REFERENCES "user" (id) ON DELETE SET NULL,
	FOREIGN KEY(linked_reader_item_id) REFERENCES reader_items (id) ON DELETE SET NULL
);

CREATE INDEX ix_books_space_updated ON books (search_space_id, updated_at DESC);

CREATE INDEX ix_books_id ON books (id);

CREATE INDEX ix_books_search_space_id ON books (search_space_id);

CREATE INDEX ix_books_created_at ON books (created_at);

CREATE INDEX ix_books_updated_at ON books (updated_at);

CREATE TABLE search_space_memberships (
	user_id UUID NOT NULL,
	search_space_id INTEGER NOT NULL,
	role_id INTEGER,
	is_owner BOOLEAN NOT NULL,
	joined_at TIMESTAMP WITH TIME ZONE NOT NULL,
	invited_by_invite_id INTEGER,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_user_searchspace_membership UNIQUE (user_id, search_space_id),
	FOREIGN KEY(user_id) REFERENCES "user" (id) ON DELETE CASCADE,
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE,
	FOREIGN KEY(role_id) REFERENCES search_space_roles (id) ON DELETE SET NULL,
	FOREIGN KEY(invited_by_invite_id) REFERENCES search_space_invites (id) ON DELETE SET NULL
);

CREATE INDEX ix_search_space_memberships_created_at ON search_space_memberships (created_at);

CREATE INDEX ix_search_space_memberships_id ON search_space_memberships (id);

CREATE TABLE reader_blocks (
	reader_item_id INTEGER NOT NULL,
	chapter_id INTEGER NOT NULL,
	order_index INTEGER NOT NULL,
	block_type VARCHAR(32) NOT NULL,
	source_text TEXT NOT NULL,
	content_hash VARCHAR(64) NOT NULL,
	locator JSONB,
	translatable BOOLEAN DEFAULT true NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(reader_item_id) REFERENCES reader_items (id) ON DELETE CASCADE,
	FOREIGN KEY(chapter_id) REFERENCES reader_chapters (id) ON DELETE CASCADE
);

CREATE INDEX ix_reader_blocks_chapter_order ON reader_blocks (chapter_id, order_index);

CREATE INDEX ix_reader_blocks_content_hash ON reader_blocks (content_hash);

CREATE INDEX ix_reader_blocks_item_hash ON reader_blocks (reader_item_id, content_hash);

CREATE INDEX ix_reader_blocks_id ON reader_blocks (id);

CREATE INDEX ix_reader_blocks_created_at ON reader_blocks (created_at);

CREATE TABLE translation_jobs (
	search_space_id INTEGER NOT NULL,
	reader_item_id INTEGER NOT NULL,
	chapter_id INTEGER,
	target_lang VARCHAR(16) NOT NULL,
	style VARCHAR(32) NOT NULL,
	status VARCHAR(32) NOT NULL,
	total_blocks INTEGER NOT NULL,
	completed_blocks INTEGER NOT NULL,
	skipped_blocks INTEGER NOT NULL,
	failed_blocks INTEGER NOT NULL,
	celery_task_id VARCHAR(255),
	error_message TEXT,
	created_by_id UUID,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE,
	FOREIGN KEY(reader_item_id) REFERENCES reader_items (id) ON DELETE CASCADE,
	FOREIGN KEY(chapter_id) REFERENCES reader_chapters (id) ON DELETE SET NULL,
	FOREIGN KEY(created_by_id) REFERENCES "user" (id) ON DELETE SET NULL
);

CREATE INDEX ix_translation_jobs_id ON translation_jobs (id);

CREATE INDEX ix_translation_jobs_created_at ON translation_jobs (created_at);

CREATE INDEX ix_translation_jobs_reader_item_id ON translation_jobs (reader_item_id);

CREATE INDEX ix_translation_jobs_status ON translation_jobs (status);

CREATE INDEX ix_translation_jobs_search_space_id ON translation_jobs (search_space_id);

CREATE INDEX ix_translation_jobs_updated_at ON translation_jobs (updated_at);

CREATE TABLE book_chapters (
	book_id INTEGER NOT NULL,
	parent_id INTEGER,
	chapter_key VARCHAR(128) NOT NULL,
	node_kind VARCHAR(16) DEFAULT 'chapter' NOT NULL,
	order_index INTEGER DEFAULT '0' NOT NULL,
	level INTEGER DEFAULT '1' NOT NULL,
	title VARCHAR(500) NOT NULL,
	status VARCHAR(32) DEFAULT 'idea' NOT NULL,
	outline_brief TEXT,
	beat_sheet JSONB DEFAULT '[]'::jsonb NOT NULL,
	content_md TEXT DEFAULT '' NOT NULL,
	summary TEXT,
	summary_is_manual BOOLEAN DEFAULT false NOT NULL,
	citations_json JSONB DEFAULT '{}'::jsonb NOT NULL,
	word_count INTEGER DEFAULT '0' NOT NULL,
	target_word_count INTEGER,
	content_hash VARCHAR(64) DEFAULT '' NOT NULL,
	version INTEGER DEFAULT '1' NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_book_chapter_key UNIQUE (book_id, chapter_key),
	FOREIGN KEY(book_id) REFERENCES books (id) ON DELETE CASCADE,
	FOREIGN KEY(parent_id) REFERENCES book_chapters (id) ON DELETE CASCADE
);

CREATE INDEX ix_book_chapters_id ON book_chapters (id);

CREATE INDEX ix_book_chapters_updated_at ON book_chapters (updated_at);

CREATE INDEX ix_book_chapters_book_order ON book_chapters (book_id, order_index);

CREATE INDEX ix_book_chapters_created_at ON book_chapters (created_at);

CREATE TABLE book_entities (
	book_id INTEGER NOT NULL,
	entity_type VARCHAR(32) NOT NULL,
	name VARCHAR(300) NOT NULL,
	aliases JSONB DEFAULT '[]'::jsonb NOT NULL,
	summary TEXT DEFAULT '' NOT NULL,
	attributes JSONB DEFAULT '{}'::jsonb NOT NULL,
	chapter_ids JSONB DEFAULT '[]'::jsonb NOT NULL,
	is_always_inject BOOLEAN DEFAULT false NOT NULL,
	sort_order INTEGER DEFAULT '0' NOT NULL,
	source_refs JSONB DEFAULT '[]'::jsonb NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_book_entity_name UNIQUE (book_id, entity_type, name),
	FOREIGN KEY(book_id) REFERENCES books (id) ON DELETE CASCADE
);

CREATE INDEX ix_book_entities_updated_at ON book_entities (updated_at);

CREATE INDEX ix_book_entities_created_at ON book_entities (created_at);

CREATE INDEX ix_book_entities_book_type ON book_entities (book_id, entity_type);

CREATE INDEX ix_book_entities_id ON book_entities (id);

CREATE TABLE block_translations (
	block_id INTEGER NOT NULL,
	reader_item_id INTEGER NOT NULL,
	chapter_id INTEGER NOT NULL,
	content_hash VARCHAR(64) NOT NULL,
	target_lang VARCHAR(16) NOT NULL,
	style VARCHAR(32) NOT NULL,
	translated_text TEXT NOT NULL,
	provider VARCHAR(32) NOT NULL,
	model_name VARCHAR(128) NOT NULL,
	is_user_edited BOOLEAN DEFAULT false NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_block_translation UNIQUE (block_id, target_lang, style),
	FOREIGN KEY(block_id) REFERENCES reader_blocks (id) ON DELETE CASCADE,
	FOREIGN KEY(reader_item_id) REFERENCES reader_items (id) ON DELETE CASCADE,
	FOREIGN KEY(chapter_id) REFERENCES reader_chapters (id) ON DELETE CASCADE
);

CREATE INDEX ix_block_translations_created_at ON block_translations (created_at);

CREATE INDEX ix_block_translations_hash_lookup ON block_translations (content_hash, target_lang, provider);

CREATE INDEX ix_block_translations_content_hash ON block_translations (content_hash);

CREATE INDEX ix_block_translations_id ON block_translations (id);

CREATE INDEX ix_block_translations_updated_at ON block_translations (updated_at);

CREATE TABLE book_chapter_snapshots (
	book_id INTEGER NOT NULL,
	chapter_id INTEGER NOT NULL,
	version INTEGER DEFAULT '1' NOT NULL,
	trigger VARCHAR(32) NOT NULL,
	label VARCHAR(200),
	title VARCHAR(500) NOT NULL,
	outline_brief TEXT,
	content_md TEXT DEFAULT '' NOT NULL,
	word_count INTEGER DEFAULT '0' NOT NULL,
	created_by_id UUID,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(book_id) REFERENCES books (id) ON DELETE CASCADE,
	FOREIGN KEY(chapter_id) REFERENCES book_chapters (id) ON DELETE CASCADE,
	FOREIGN KEY(created_by_id) REFERENCES "user" (id) ON DELETE SET NULL
);

CREATE INDEX ix_book_snapshots_chapter_created ON book_chapter_snapshots (chapter_id, created_at);

CREATE INDEX ix_book_chapter_snapshots_id ON book_chapter_snapshots (id);

CREATE INDEX ix_book_chapter_snapshots_created_at ON book_chapter_snapshots (created_at);

CREATE TABLE book_chapter_sources (
	book_id INTEGER NOT NULL,
	chapter_id INTEGER,
	source_type VARCHAR(32) NOT NULL,
	source_ref_id VARCHAR(255),
	citation_key VARCHAR(64),
	title VARCHAR(500) NOT NULL,
	excerpt TEXT DEFAULT '' NOT NULL,
	locator JSONB,
	usage_role VARCHAR(32) DEFAULT 'evidence' NOT NULL,
	author_note TEXT,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(book_id) REFERENCES books (id) ON DELETE CASCADE,
	FOREIGN KEY(chapter_id) REFERENCES book_chapters (id) ON DELETE CASCADE
);

CREATE INDEX ix_book_chapter_sources_created_at ON book_chapter_sources (created_at);

CREATE INDEX ix_book_chapter_sources_id ON book_chapter_sources (id);

CREATE INDEX ix_book_sources_book_chapter ON book_chapter_sources (book_id, chapter_id);

CREATE TABLE book_jobs (
	search_space_id INTEGER NOT NULL,
	book_id INTEGER NOT NULL,
	chapter_id INTEGER,
	job_type VARCHAR(32) NOT NULL,
	status VARCHAR(32) DEFAULT 'queued' NOT NULL,
	params JSONB DEFAULT '{}'::jsonb NOT NULL,
	progress_current INTEGER DEFAULT '0' NOT NULL,
	progress_total INTEGER DEFAULT '0' NOT NULL,
	progress_message VARCHAR(500),
	result_payload JSONB,
	artifact_path VARCHAR(500),
	celery_task_id VARCHAR(255),
	error_message TEXT,
	created_by_id UUID,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_space_id) REFERENCES searchspaces (id) ON DELETE CASCADE,
	FOREIGN KEY(book_id) REFERENCES books (id) ON DELETE CASCADE,
	FOREIGN KEY(chapter_id) REFERENCES book_chapters (id) ON DELETE SET NULL,
	FOREIGN KEY(created_by_id) REFERENCES "user" (id) ON DELETE SET NULL
);

CREATE INDEX ix_book_jobs_created_at ON book_jobs (created_at);

CREATE INDEX ix_book_jobs_status ON book_jobs (status);

CREATE INDEX ix_book_jobs_updated_at ON book_jobs (updated_at);

CREATE INDEX ix_book_jobs_search_space_id ON book_jobs (search_space_id);

CREATE INDEX ix_book_jobs_book_status ON book_jobs (book_id, status);

CREATE INDEX ix_book_jobs_id ON book_jobs (id);

CREATE TABLE book_proposals (
	book_id INTEGER NOT NULL,
	chapter_id INTEGER,
	proposal_type VARCHAR(32) NOT NULL,
	target_id INTEGER,
	title VARCHAR(300) NOT NULL,
	rationale TEXT DEFAULT '' NOT NULL,
	payload JSONB DEFAULT '{}'::jsonb NOT NULL,
	status VARCHAR(32) DEFAULT 'pending' NOT NULL,
	source_job_id INTEGER,
	reviewed_by_id UUID,
	reviewed_at TIMESTAMP WITH TIME ZONE,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(book_id) REFERENCES books (id) ON DELETE CASCADE,
	FOREIGN KEY(chapter_id) REFERENCES book_chapters (id) ON DELETE CASCADE,
	FOREIGN KEY(source_job_id) REFERENCES book_jobs (id) ON DELETE SET NULL,
	FOREIGN KEY(reviewed_by_id) REFERENCES "user" (id) ON DELETE SET NULL
);

CREATE INDEX ix_book_proposals_created_at ON book_proposals (created_at);

CREATE INDEX ix_book_proposals_book_status ON book_proposals (book_id, status);

CREATE INDEX ix_book_proposals_id ON book_proposals (id);

CREATE TABLE book_consistency_reports (
	book_id INTEGER NOT NULL,
	scope VARCHAR(32) DEFAULT 'chapter' NOT NULL,
	target_chapter_ids JSONB DEFAULT '[]'::jsonb NOT NULL,
	summary TEXT DEFAULT '' NOT NULL,
	issues JSONB DEFAULT '[]'::jsonb NOT NULL,
	error_count INTEGER DEFAULT '0' NOT NULL,
	warning_count INTEGER DEFAULT '0' NOT NULL,
	job_id INTEGER,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(book_id) REFERENCES books (id) ON DELETE CASCADE,
	FOREIGN KEY(job_id) REFERENCES book_jobs (id) ON DELETE SET NULL
);

CREATE INDEX ix_book_consistency_reports_created_at ON book_consistency_reports (created_at);

CREATE INDEX ix_book_consistency_reports_id ON book_consistency_reports (id);

CREATE INDEX ix_book_consistency_reports_book_id ON book_consistency_reports (book_id);
