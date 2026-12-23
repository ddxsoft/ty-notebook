import argparse
import asyncio
import logging
import sys

from app.bootstrap import bootstrap

# Fix for Windows: psycopg requires SelectorEventLoop, not ProactorEventLoop
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# 先完成唯一的数据库引导：模式冲突或标识不合法时，在创建服务器、
# 引擎和任何目录之前退出。
bootstrap()

if __name__ == "__main__":
    import uvicorn

    from app.config.uvicorn import load_uvicorn_config

    parser = argparse.ArgumentParser(description="Run the Taiyi application")
    parser.add_argument("--reload", action="store_true", help="Enable hot reloading")
    args = parser.parse_args()

    config_kwargs = load_uvicorn_config(args)
    config = uvicorn.Config(**config_kwargs)
    server = uvicorn.Server(config)

    server.run()
