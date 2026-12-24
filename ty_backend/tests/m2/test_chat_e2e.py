from pathlib import Path


def test_restart(probe):
    code = Path(__file__).with_name("chat_probe.py").read_text(encoding="utf8")
    for turn in ("1", "2"):
        print(probe(code, TURN=turn))
