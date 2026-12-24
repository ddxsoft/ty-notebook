from __future__ import annotations

import logging
from pathlib import Path

from fastapi_users.password import PasswordHelper
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.config import config
from app.db import User
from app.users import get_jwt_strategy

logger = logging.getLogger(__name__)


def _update_env_file(path: Path, key: str, value: str) -> None:
    if not path.exists():
        path.write_text(f"{key}={value}\n", encoding="utf-8")
        return

    lines = path.read_text(encoding="utf-8").splitlines()
    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.startswith(f"{key}="):
            new_lines.append(f"{key}={value}")
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        new_lines.append(f"{key}={value}")
    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


async def ensure_dev_user_token(session: AsyncSession) -> str:
    if not config.DEV_AUTO_USER_EMAIL or not config.DEV_AUTO_USER_PASSWORD:
        raise ValueError("DEV_AUTO_USER_EMAIL and DEV_AUTO_USER_PASSWORD are required.")

    result = await session.execute(
        select(User).where(User.email == config.DEV_AUTO_USER_EMAIL)
    )
    user = result.scalars().first()
    if not user:
        password_helper = PasswordHelper()
        hashed_password = password_helper.hash(config.DEV_AUTO_USER_PASSWORD)
        user = User(
            email=config.DEV_AUTO_USER_EMAIL,
            hashed_password=hashed_password,
            is_active=True,
            is_superuser=config.DEV_AUTO_USER_IS_SUPERUSER,
            is_verified=True,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

    strategy = get_jwt_strategy()
    token = await strategy.write_token(user)

    if config.DEV_AUTO_USER_TOKEN_PATH:
        token_path = Path(config.DEV_AUTO_USER_TOKEN_PATH)
        token_path.write_text(token + "\n", encoding="utf-8")

    if config.DEV_AUTO_WRITE_FRONTEND_ENV and config.DEV_FRONTEND_ENV_PATH:
        env_path = Path(config.DEV_FRONTEND_ENV_PATH)
        _update_env_file(env_path, "NEXT_PUBLIC_AUTH_TOKEN", token)

    logger.info("Dev user email: %s", config.DEV_AUTO_USER_EMAIL)
    logger.info("Dev token issued for configured development user")
    logger.info(
        "Frontend token path: %s",
        config.DEV_FRONTEND_ENV_PATH
        if config.DEV_AUTO_WRITE_FRONTEND_ENV
        else "disabled",
    )

    return token
