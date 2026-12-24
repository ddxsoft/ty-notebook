def test_loopback(probe):
    print(
        probe("""
import time
started=time.perf_counter()
import socket
import httpx
import psutil
import uvicorn
from app.app import app

async def measure():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        server=uvicorn.Server(uvicorn.Config(app,log_level="warning",access_log=False))
        running=asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                assert not running.done()
                await asyncio.sleep(0.02)
            async with httpx.AsyncClient(trust_env=False) as client:
                result=await client.get("http://127.0.0.1:%s/verify-token"%sock.getsockname()[1])
                assert result.status_code==401,result.status_code
            print("ready_seconds",round(time.perf_counter()-started,3))
            await asyncio.sleep(2)
            print("idle_rss_mib",round(psutil.Process().memory_info().rss/1048576,2))
        finally:
            server.should_exit=True
            await running
asyncio.run(measure())
""")
    )
