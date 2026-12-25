import sys


def offline(event, args):
    if event == "socket.connect" and args[1][0] != "127.0.0.1":
        raise ConnectionRefusedError("offline test")


sys.addaudithook(offline)
from app.bootstrap import bootstrap  # noqa: E402 - install offline guard first

settings = bootstrap()
assert settings.is_local


from seed_data import seed as seed  # noqa: E402 - bootstrap before database imports
