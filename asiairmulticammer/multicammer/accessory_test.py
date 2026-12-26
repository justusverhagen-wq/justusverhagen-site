#!/usr/bin/env python3
"""Check ZWO focusers (EAF), filter wheels (EFW) and rotators (CAA) on this Pi.

Stop multicammer first, so it isn't using them:
    sudo systemctl stop multicammer
    venv/bin/python accessory_test.py            # list them, read them, small moves
    venv/bin/python accessory_test.py --no-move  # only list and read
    sudo systemctl start multicammer

Moves: the focuser goes out 200 steps and back; the wheel goes to slot 2 and
back to where it was; the rotator turns 5 degrees and back.
"""
import argparse
import sys
import time

import devices


def step(name, fn):
    print(f"-- {name}")
    try:
        out = fn()
        print("   PASS")
        return out
    except Exception as e:
        print(f"   FAIL: {e}")
        return None


def wait(dev, what, timeout=120):
    t0 = time.monotonic()
    time.sleep(0.3)
    devices.wait_until(lambda: not dev.moving(), timeout, what)
    return time.monotonic() - t0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--lib-dir", default="/usr/local/lib", help="where ZWO's libraries are")
    ap.add_argument("--no-move", action="store_true", help="don't move anything")
    a = ap.parse_args()
    pool = devices.AccessoryPool(lib_dir=a.lib_dir)
    found = 0
    for kind, label in (("focuser", "ZWO EAF focusers"), ("wheel", "ZWO EFW filter wheels"),
                        ("rotator", "ZWO CAA rotators")):
        listing = step(f"list {label}", lambda: pool.zwo_listing(kind))
        for cid, name, serial, _ in listing or []:
            found += 1
            print(f"   {name}  serial {serial or 'unknown'}  (ZWO id {cid})")
            dev = step(f"open {name}", lambda: pool.open(kind, "zwo", serial or "", "", "test"))
            if dev is None:
                continue
            if kind == "focuser":
                step("read position and temperature", lambda: print(
                    f"   position {dev.position()} of {dev.max_step}, temperature "
                    f"{dev.temperature() if dev.temperature() is not None else 'no sensor'}"))
                if not a.no_move:
                    start = dev.position()

                    def move():
                        dev.move_to(start + 200)
                        t = wait(dev, "the focuser")
                        print(f"   out 200 steps: now {dev.position()} ({t:.1f} s)")
                        dev.move_to(start)
                        wait(dev, "the focuser")
                        print(f"   back: now {dev.position()}")
                        if abs(dev.position() - start) > 2:
                            raise RuntimeError("didn't return to the starting position")
                    step("move out 200 steps and back", move)
            elif kind == "wheel":
                step("read slots and position", lambda: print(
                    f"   {dev.slots} slots, now at slot {dev.position()}"))
                if not a.no_move:
                    start = dev.position() or 1

                    def turn():
                        target = 2 if start != 2 else 1
                        dev.move_to(target)
                        t = wait(dev, "the wheel", 60)
                        print(f"   to slot {target}: now {dev.position()} ({t:.1f} s)")
                        dev.move_to(start)
                        wait(dev, "the wheel", 60)
                        print(f"   back: now slot {dev.position()}")
                        if dev.position() != start:
                            raise RuntimeError("didn't return to its slot")
                    step("turn to another slot and back", turn)
            else:
                step("read angle", lambda: print(f"   angle {dev.angle()} degrees"))
                if not a.no_move:
                    start = dev.angle()

                    def rotate():
                        dev.move_to(start + 5)
                        wait(dev, "the rotator")
                        print(f"   +5 degrees: now {dev.angle()}")
                        dev.move_to(start)
                        wait(dev, "the rotator")
                        print(f"   back: now {dev.angle()}")
                    step("turn 5 degrees and back", rotate)
            pool.release(kind, dev)
    if not found:
        print("\nNo ZWO focuser, filter wheel or rotator found. Is it plugged in (and the EAF powered)?")
        sys.exit(1)


if __name__ == "__main__":
    main()
