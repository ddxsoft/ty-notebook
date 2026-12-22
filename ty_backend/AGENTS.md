# Repository Guidelines
Answer in Chinese
This repository hosts a FastAPI backend for Taiyi, combining async PostgreSQL, Celery workers, and LLM-driven agents for search, chat, and podcast workflows.

## Project Structure & Module Organization
- `app/` is the main source tree (API routes, services, agents, schemas, and utilities).
- `app/routes/` defines REST endpoints aggregated in `app/routes/__init__.py`.
- `app/agents/` and `app/retriever/` contain agent logic and hybrid retrieval.
- `app/tasks/` and `app/celery_app.py` define background tasks and scheduling.
- `app/db.py` holds SQLAlchemy models and DB setup (pgvector, RBAC, search spaces).
- `alembic/` and `alembic.ini` are present for migrations if needed.
- `scripts/docker/entrypoint.sh` starts API + Celery worker + Celery beat.

## Build, Test, and Development Commands
- `python main.py --reload` runs the API with reload using env-based config.
- `celery -A app.celery_app worker --loglevel=info` starts async workers.
- `celery -A app.celery_app beat --loglevel=info` runs the scheduler.
- `bash scripts/docker/entrypoint.sh` mirrors the container startup flow.

## Coding Style & Naming Conventions
- Python 3.12, 4-space indentation, and 88-char line length.
- Ruff is the configured linter/formatter (see `pyproject.toml`).
  - Format: `python -m ruff format .`
  - Lint: `python -m ruff check .`
- Use snake_case for modules/functions and PascalCase for classes.

## Testing Guidelines
- No test suite is included in this checkout. If adding tests, create a `tests/` directory and document the runner (e.g., `pytest`) in this file.

## Commit & Pull Request Guidelines
- No Git history is available here, so no enforced commit convention is known.
- Use concise, imperative commit subjects (e.g., "Add document ingestion pipeline").
- PRs should describe API changes, new env vars, DB migrations, and any task impacts.

## Security & Configuration Tips
- Copy `.env.example` to `.env` and set `DATABASE_URL`, `SECRET_KEY`, and OAuth keys.
- `EMBEDDING_MODEL` is required; `config` validates embedding dimension for pgvector.
- FFmpeg is required for podcasting; the app will attempt `static_ffmpeg` fallback.
