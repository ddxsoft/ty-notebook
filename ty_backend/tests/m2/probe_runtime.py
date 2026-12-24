import sys


def offline(event, args):
    if event == "socket.connect" and args[1][0] != "127.0.0.1":
        raise ConnectionRefusedError("offline test")


sys.addaudithook(offline)
from app.bootstrap import bootstrap

settings = bootstrap()
assert settings.is_local


from seed_data import seed as seed
