"""Shared pytest configuration for ty_backend tests."""

import asyncio
import os
import sys

# Keep tests hermetic: .env may enable LangSmith, whose input serialization
# would traverse and consume the fake chat model's messages iterator.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

# Align with main.py: psycopg async requires SelectorEventLoop on Windows
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def _normalize_no_proxy() -> None:
    """Strip IPv6 brackets that httpx 0.28 cannot parse in NO_PROXY entries."""
    for name in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(name)
        if not raw:
            continue
        entries = []
        for item in raw.split(","):
            item = item.strip()
            if item.startswith("[") and item.endswith("]"):
                item = item[1:-1]
            if item:
                entries.append(item)
        os.environ[name] = ",".join(entries)


_normalize_no_proxy()
