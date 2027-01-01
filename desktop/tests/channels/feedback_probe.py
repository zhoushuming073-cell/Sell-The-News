"""One click on the two review examples with no access to live feedback."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def probe(worker, signals, symbol, date):
    with tempfile.TemporaryDirectory(prefix="feedback-probe-") as tmp:
        path = Path(tmp) / "Reversal/v7"
        path.mkdir(parents=True)
        (path / "signals.sqlite").symlink_to(signals)
        with subprocess.Popen(
            [sys.executable, "-IBu", str(worker), "--reader"],
            env={**os.environ, "STN_CHANNEL_BASE": tmp},
            cwd=tmp,
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as client:

            def call(op, **kw):
                payload = dict(
                    version=7, op=op, symbol=symbol, day=date, pool="fixed", **kw
                )
                print(json.dumps(payload), file=client.stdin, flush=True)
                reply = json.loads(client.stdout.readline())
                assert "error" not in reply, reply.get("error")
                return reply

            before = call("card")
            state = call(
                "save",
                request="feedback-probe-save",
                stamp=before["stamp"],
                rev=0,
                doc={"tags": ["通道太窄"]},
            )
            after = call("card")
            assert state["state"]["total"] == 1 and "宽度" in state["review"]["targets"]
            assert after["model"] == before["model"]
            a, b = before["personal"], after["personal"]
            assert b["shape"] < a["shape"] and a["entry"] == b["entry"]
            call(
                "undo",
                request="feedback-probe-undo",
                stamp=before["stamp"],
                rev=after["review"]["id"],
            )
            restored = call("card")
            assert restored["personal"] == a and call("center")["state"]["total"] == 0
            client.stdin.close()
            assert client.wait(5) == 0
            return {
                "symbol": symbol,
                "date": date,
                "shape": a["shape"],
                "revised": b["shape"],
                "entry": a["entry"],
                "undo": restored["personal"]["shape"],
                "neighbor": state["related"][:1],
            }


if __name__ == "__main__":
    script, fixed = (Path(s).resolve(strict=True) for s in sys.argv[1:3])
    if len(sys.argv) < 4:
        raise SystemExit("usage: feedback_probe.py worker.py signals.sqlite SYMBOL@YYYY-MM-DD ...")
    print(
        json.dumps(
            [
                probe(script, fixed, s, d)
                for s, d in (arg.split("@") for arg in sys.argv[3:])
            ],
            ensure_ascii=False,
        )
    )
