"""Measure scheduling on a simulated adapter with a real-time kick train."""
from math import sin, tau
from statistics import median
from threading import Event
import time
from unittest.mock import patch

import engine
from music_engine import RATE, HOP
from music_visuals import Renderer


def measure(offset=0, transfer=0.):
    starts = [.63 + .5*i for i in range(16)]
    calls = []
    start = time.monotonic()

    class Adapter:
        def api(self, cmd, **body):
            if cmd == "status":
                return engine.DEVICE
            if cmd == "diy_upload":
                time.sleep(transfer)
                calls.append(time.monotonic() - start)

    def feed(stop):
        samples = [0] * (9 * RATE)
        for when in starts:
            at = round(when * RATE)
            for k in range(900):
                samples[at+k] = round(15000 * sin(tau * 80 * k / RATE))
        for i in range(0, len(samples), HOP):
            stop.wait(max(0., start + (i+HOP)/RATE - time.monotonic()))
            yield samples[i:i+HOP]

    class Monitor(engine.Sync):
        def update(self, **fields):
            if "zones" in fields:
                calls[-1] = (calls[-1], fields["features"]["hit"], fields["features"]["lit"])
            super().update(**fields)

    service = Monitor(Adapter())
    service.command("settings", options={"mode":"Фиксированная сцена", "scene":"Пульс",
                                         "offset":offset})
    with patch("sources.live_audio", feed), patch("engine.Renderer", lambda: Renderer(seed=7)):
        service.run_music(Event())
    # Compare actual dispatched accent frames to the planted kicks.
    lit = {}
    for when, hit, active in calls:
        if active:
            lit.setdefault(hit, when)
    delays = [round(1000*(lit[i] - beat)) for i,beat in enumerate(starts,1) if i in lit]
    print("transfer", transfer, "hits", len(delays), "ms", delays, "median", median(delays),
          "settled", median(delays[6:]), "min", min(delays), "max", max(delays))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--transfer-ms", type=int, default=0)
    args = parser.parse_args()
    measure(transfer=args.transfer_ms / 1000)
