#!/usr/bin/env python3
"""
asiair_sim.py -- a pretend ASIAir guider, for testing multicammer without the sky.

It speaks the ASIAir guider's language on TCP port 4400, the way your real
ASIAir Pro does: the "ASI AIR guider" version line, answers to test_connection /
get_app_state / get_lock_position, a hang-up after 15 s of silence, and a
stream of guiding events. Meanwhile it plays a master imaging sequence,
compressed into minutes:

    start guiding -> settle -> expose -> dither -> settle -> expose -> ...
    now and then: guide star lost and re-selected mid-exposure
    now and then: guiding stopped on purpose to "re-centre", then restarted

Every step is printed with a time stamp, so you can compare it with what
multicammer's control page shows.

    python3 asiair_sim.py                     # 30 s master exposures, with settle events
    python3 asiair_sim.py --no-events         # lock jumps only (like before ZWO's names are known)
    python3 asiair_sim.py --exposure 60 --settle 8 20

Then point multicammer at it:  python3 multicammer.py --config test_config.json

Settle events use PHD2's names (SettleBegin / SettleDone) until we know ZWO's.
"""

import argparse
import json
import math
import random
import socket
import threading
import time
from datetime import datetime

IDLE_HANGUP_S = 15.0     # the real ASIAir drops a silent client after ~15 s


def say(msg):
    print(f"{datetime.now():%H:%M:%S.%f}"[:-3] + f"  {msg}", flush=True)


class Guider:
    def __init__(self, a):
        self.a = a
        self.t0 = time.monotonic()
        self.state = "Stopped"
        self.lock = None
        self.clients = []
        self.clients_lock = threading.Lock()
        self.frame = 0

    def ts(self):
        return f"{time.monotonic() - self.t0 + 1000:.3f}"

    # --- clients -----------------------------------------------------------
    def serve(self):
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.a.host, self.a.port))
        srv.listen(5)
        say(f"simulated ASIAir guider listening on {self.a.host}:{self.a.port}")
        while True:
            conn, addr = srv.accept()
            send_lock = threading.Lock()
            with self.clients_lock:
                self.clients.append((conn, send_lock))
            say(f"client connected from {addr[0]}")
            self.send(conn, send_lock, {"Event": "Version", "Timestamp": self.ts(),
                                        "name": "ASI AIR guider (simulated)",
                                        "svr_ver_string": "1.0", "svr_ver_int": 12})
            threading.Thread(target=self.client_loop, args=(conn, send_lock), daemon=True).start()

    def send(self, conn, send_lock, msg):
        try:
            with send_lock:
                conn.sendall((json.dumps(msg) + "\r\n").encode())
        except OSError:
            self.drop(conn)

    def drop(self, conn):
        with self.clients_lock:
            self.clients = [c for c in self.clients if c[0] is not conn]
        try:
            conn.close()
        except OSError:
            pass

    def client_loop(self, conn, send_lock):
        conn.settimeout(1.0)
        last_rx = time.monotonic()
        buf = b""
        while True:
            try:
                data = conn.recv(4096)
                if not data:
                    break
                last_rx = time.monotonic()
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self.reply(conn, send_lock, line)
            except socket.timeout:
                if time.monotonic() - last_rx > IDLE_HANGUP_S:
                    say("client silent for 15 s: hanging up (like the real ASIAir)")
                    break
            except OSError:
                break
        self.drop(conn)

    def reply(self, conn, send_lock, line):
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            return
        m, rid = req.get("method"), req.get("id")
        answers = {
            "test_connection": "server connected!",
            "get_app_state": self.state,
            "get_lock_position": list(self.lock) if self.lock else None,
            "get_paused": False,
            "get_pixel_scale": 3.055778,
            "get_exposure": 1000,
        }
        base = {"jsonrpc": "2.0", "Timestamp": self.ts(), "method": m, "id": rid}
        if m == "dither":
            p = req.get("params")
            if self.a.dither_positional_only and not isinstance(p, list):
                return self.send(conn, send_lock, {**base, "error": "expected positional params", "code": 1})
            amount = p.get("amount") if isinstance(p, dict) else (p[0] if p else None)
            if self.state != "Guiding":
                return self.send(conn, send_lock, {**base, "error": "cannot dither when not guiding", "code": 1})
            self.send(conn, send_lock, {**base, "result": 0, "code": 0})
            say(f"dither command received ({amount} px)")
            threading.Thread(target=self.dither, args=(float(amount or 3),), daemon=True).start()
            return
        if m in answers:
            self.send(conn, send_lock, {**base, "result": answers[m], "code": 0})
        else:
            self.send(conn, send_lock, {**base, "error": "method not found", "code": 1})

    def event(self, name, quiet=False, **fields):
        msg = {"Event": name, "Timestamp": self.ts(), "Host": "asiair-sim", "Inst": 1, **fields}
        with self.clients_lock:
            clients = list(self.clients)
        for conn, send_lock in clients:
            self.send(conn, send_lock, msg)
        if not quiet:
            say(f"   event {name}")

    # --- the master sequence -------------------------------------------------
    def wait(self, seconds, during=None):
        """Let time pass, sending a GuideStep each second while guiding.
        `during` = (at_seconds, function) runs once partway through."""
        end = time.monotonic() + seconds
        next_step = time.monotonic()
        done_during = during is None
        start = time.monotonic()
        while time.monotonic() < end:
            if not done_during and time.monotonic() - start >= during[0]:
                done_during = True
                during[1]()
            if self.state == "Guiding" and time.monotonic() >= next_step:
                self.frame += 1
                self.event("GuideStep", quiet=True, Frame=self.frame, dx=round(random.gauss(0, .3), 3),
                           dy=round(random.gauss(0, .3), 3), StarMass=12000, SNR=40.0)
                next_step += 1.0
            time.sleep(0.05)

    def set_state(self, state, lock="keep"):
        if lock != "keep":
            self.lock = lock
        if state != self.state:
            say(f"state {self.state} -> {state}" + (f", lock {self.fmt_lock()}" if self.lock else ""))
        self.state = state

    def fmt_lock(self):
        return f"({self.lock[0]:.1f}, {self.lock[1]:.1f})" if self.lock else "none"

    def settle(self, why):
        secs = random.uniform(*self.a.settle)
        if self.a.events:
            self.event("SettleBegin")
        say(f"SETTLING after {why}: {secs:.0f} s")
        t_end = time.monotonic() + secs
        while time.monotonic() < t_end:
            left = t_end - time.monotonic()
            if self.a.events:
                self.event("Settling", quiet=True, Distance=round(max(.2, left / 3), 2),
                           Time=round(secs - left, 1), SettleTime=round(secs, 1), StarLocked=True)
            self.wait(min(1.0, left))
        if self.a.events:
            self.event("SettleDone", Status=0, TotalFrames=int(secs), DroppedFrames=0)

    def start_guiding(self):
        self.set_state("Guiding", lock=(random.uniform(300, 1500), random.uniform(200, 900)))
        self.event("StartGuiding")
        self.settle("start of guiding")

    def dither(self, amount=None):
        ang = random.uniform(0, 2 * math.pi)
        r = amount if amount else random.uniform(1.0, 5.0)
        self.lock = (self.lock[0] + r * math.cos(ang), self.lock[1] + r * math.sin(ang))
        say(f"DITHER: lock moved {r:.2f} px to {self.fmt_lock()}")
        if self.a.events:
            self.event("GuidingDithered", dx=round(r * math.cos(ang), 3), dy=round(r * math.sin(ang), 3))
        self.settle("dither")

    def star_loss(self):
        say("GUIDE STAR LOST (the master keeps exposing)")
        self.set_state("LostLock")
        self.event("StarLost")
        self.wait(8)
        self.set_state("Stopped", lock=None)
        self.wait(3)
        self.set_state("Guiding", lock=(random.uniform(300, 1500), random.uniform(200, 900)))
        self.event("StartGuiding")
        say("guide star re-selected, guiding again (no settle, exposure continues)")

    def run(self):
        a = self.a
        say(f"master plan: {a.exposure:.0f} s exposures, dither every frame, "
            f"settle {a.settle[0]:.0f}-{a.settle[1]:.0f} s, settle events {'ON' if a.events else 'OFF'}")
        self.wait(a.startup)
        self.start_guiding()
        if a.manual:
            say("manual mode: guiding only, waiting for dither commands")
            while True:
                self.wait(3600)
        n = 0
        while True:
            n += 1
            during = None
            if a.star_loss_every and n % a.star_loss_every == 0:
                during = (a.exposure / 3, self.star_loss)
            say(f"MASTER exposure {n} START ({a.exposure:.0f} s)")
            self.wait(a.exposure, during)
            say(f"MASTER exposure {n} END")
            self.wait(1.0)                                     # download
            if a.end_after and n >= a.end_after:
                say("PLAN FINISHED: stop guiding, cooling off, mount home (like the real end of night)")
                self.set_state("Stopped", lock=None)
                self.event("GuidingStopped")
                while True:
                    self.wait(3600)
            if a.recenter_every and n % a.recenter_every == 0:
                say("STOP GUIDING ON PURPOSE: re-centring, mount slewing")
                self.set_state("Stopped", lock=None)
                self.event("GuidingStopped")
                self.wait(20)
                self.start_guiding()
                continue
            self.dither()


def main():
    ap = argparse.ArgumentParser(description="Pretend ASIAir guider for testing multicammer")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to reach it from another computer")
    ap.add_argument("--port", type=int, default=4400)
    ap.add_argument("--exposure", type=float, default=30, help="master exposure, seconds")
    ap.add_argument("--settle", type=float, nargs=2, default=[5, 15], metavar=("MIN", "MAX"))
    ap.add_argument("--no-events", dest="events", action="store_false", help="lock jumps only")
    ap.add_argument("--star-loss-every", type=int, default=4, help="every N exposures (0 = never)")
    ap.add_argument("--recenter-every", type=int, default=6, help="every N exposures (0 = never)")
    ap.add_argument("--startup", type=float, default=8, help="seconds before guiding starts")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--end-after", type=int, default=0,
                    help="finish the plan after N exposures and stop guiding for good (end of night)")
    ap.add_argument("--manual", action="store_true",
                    help="just guide and wait for dither commands (like the indoor test)")
    ap.add_argument("--dither-positional-only", action="store_true",
                    help="refuse PHD2's named dither parameters (tests the helper's fallback)")
    a = ap.parse_args()
    if a.seed is not None:
        random.seed(a.seed)
    g = Guider(a)
    threading.Thread(target=g.serve, daemon=True).start()
    try:
        g.run()
    except KeyboardInterrupt:
        say("simulator stopped")


if __name__ == "__main__":
    main()
