#!/usr/bin/env python3
"""
camera_test.py -- check multicammer's camera code against your real ZWO camera.

Runs the exact camera code the Pi will use (ZwoCamera in multicammer.py), on your
Mac or on the Pi. Plug the camera in by USB first. 12 V is only needed for the
cooling test (--cool).

    python3 camera_test.py                         # connect, expose, abort, save
    python3 camera_test.py --cool                  # also test the cooler (needs 12 V)
    python3 camera_test.py --lib /usr/local/lib/libASICamera2.so   # on the Pi
    python3 camera_test.py --index 1               # test the second camera on USB

It starts by listing every connected ZWO camera with its serial number, which
is how multicammer tells identical cameras apart.

Writes camera_test.fits and camera_test.jpg next to this file.
"""

import argparse
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import multicammer  # noqa: E402  (same folder)

results = []


def step(name, fn):
    print(f"\n-- {name}")
    try:
        out = fn()
        results.append((name, "PASS", ""))
        return out
    except Exception as e:
        results.append((name, "FAIL", str(e)))
        print(f"   FAILED: {e}")
        return None


def wait_done(cam, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = cam.poll()
        if s == "done":
            return time.time() - t0
        if s == "failed":
            raise RuntimeError("camera reported a failed exposure")
        time.sleep(0.1)
    raise RuntimeError(f"exposure not finished after {timeout:.0f} s")


def main():
    ap = argparse.ArgumentParser()
    default_lib = HERE / "libASICamera2.dylib"
    ap.add_argument("--lib", default=str(default_lib), help="path to ZWO's libASICamera2")
    ap.add_argument("--exposure", type=float, default=2.0)
    ap.add_argument("--gain", type=int, default=100)
    ap.add_argument("--offset", type=int, default=50)
    ap.add_argument("--cool", action="store_true", help="also test cooling (needs 12 V on the camera)")
    ap.add_argument("--index", type=int, default=0, help="which camera to test (USB #, from the list)")
    a = ap.parse_args()

    if not Path(a.lib).exists():
        sys.exit(f"ZWO library not found at {a.lib}. See the download line in README section 9.")

    ids = []

    def listing():
        cams = multicammer.ZwoSdk.cameras(a.lib)
        if not cams:
            raise RuntimeError("no ZWO cameras found")
        for i, (cid, name, _) in enumerate(cams):
            ids.append(cid)
            c = multicammer.ZwoCamera(a.lib, cid)
            print(f"   USB #{i}: {c.name}  serial {c.serial or 'unknown'}  (ZWO id {cid})")
            c.close()
    step("list connected cameras", listing)

    def connect():
        if a.index >= len(ids):
            raise RuntimeError(f"there is no USB #{a.index}")
        return multicammer.ZwoCamera(a.lib, ids[a.index])
    cam = step(f"connect to camera USB #{a.index}", connect)
    if cam is None:
        return report()
    print(f"   {cam.name}: {cam.width} x {cam.height}, pixel {cam.pixel_um} um, "
          f"colour={cam.color} ({cam.bayer}), cooled={cam.cooled}, serial {cam.serial or 'unknown'}")

    def controls():
        ctl = cam.cam.get_controls()
        asi = cam.asi
        want = {"Temperature": "ASI_TEMPERATURE", "CoolPowerPerc": "ASI_COOLER_POWER_PERC",
                "TargetTemp": "ASI_TARGET_TEMP", "CoolerOn": "ASI_COOLER_ON",
                "Gain": "ASI_GAIN", "Offset": "ASI_BRIGHTNESS"}
        bad = []
        for name, const in want.items():
            c = ctl.get(name)
            lib_id = getattr(asi, const, None)
            if c is None:
                print(f"   {name:<16} not offered by this camera")
                continue
            match = "ok" if c.get("ControlType") == lib_id else f"MISMATCH (library uses {lib_id})"
            print(f"   {name:<16} id {c.get('ControlType')}  range {c.get('MinValue')}..{c.get('MaxValue')}"
                  f"  default {c.get('DefaultValue')}  {match}")
            if match != "ok":
                bad.append(name)
        dew = ctl.get("AntiDewHeater")
        print(f"   {'AntiDewHeater':<16} " + (f"id {dew.get('ControlType')}  (anti-dew heater present)"
                                              if dew else "not on this camera (fine)"))
        if bad:
            raise RuntimeError("control id mismatch: " + ", ".join(bad))
    step("camera's own list of settings", controls)

    step("set gain and offset", lambda: cam.apply(a.gain, a.offset, 0, False))

    temps = []

    def read_temp(label):
        t, p = cam.readings()
        temps.append(t)
        print(f"   {label}: sensor {'not measured yet' if t is None else f'{t} C'}, cooler power {p}%")
    step("read temperature right after connecting", lambda: read_temp("now"))

    def expose():
        cam.start(a.exposure)
        took = wait_done(cam, a.exposure + 30)
        img = cam.read()
        print(f"   {a.exposure} s exposure finished in {took:.1f} s; frame {img.shape}, "
              f"min {img.min()}, median {int(multicammer.np.median(img[::4, ::4]))}, max {img.max()}")
        return img
    img = step(f"take a {a.exposure:.0f} s exposure", expose)

    def abort():
        cam.start(10)
        time.sleep(1.5)
        cam.abort()
        time.sleep(0.5)
        cam.start(0.5)                      # camera must still work after an abort
        wait_done(cam, 15)
        cam.read()
        print("   10 s exposure aborted after 1.5 s; next exposure worked")
    step("abort mid-exposure, then expose again", abort)

    def temp_series():
        for i in range(4):
            read_temp(f"after exposures, +{i * 3} s")
            time.sleep(3)
        if all(t is None for t in temps):
            raise RuntimeError("no temperature reading ever arrived")
    step("read temperature again after exposures", temp_series)

    if img is not None:
        def save():
            from astropy.io import fits
            fits.writeto(HERE / "camera_test.fits", img, overwrite=True)
            (HERE / "camera_test.jpg").write_bytes(multicammer.make_preview(img, cam.bayer))
            print(f"   wrote {HERE / 'camera_test.fits'} and camera_test.jpg")
        step("save FITS and preview", save)

    if a.cool:
        def cool():
            start = cam.readings()[0]
            target = round(start - 5) if start is not None else -5
            cam.apply(a.gain, a.offset, target, True, True)
            print(f"   cooler on, target {target} C; watching 60 s")
            readings = []
            for _ in range(12):
                time.sleep(5)
                temp, power = cam.readings()
                readings.append((temp, power))
                print(f"   {'?' if temp is None else f'{temp:5.1f}'} C, cooler {power}%")
            cam.apply(a.gain, a.offset, target, False, True)
            print("   cooler off again")
            if not any((p or 0) > 0 for _, p in readings):
                raise RuntimeError("cooler power stayed at 0%: is 12 V reaching the camera?")
            real = [t for t, _ in readings if t is not None]
            # Passes if it cooled, or if a sensor that was warming up (e.g. pre-cooled
            # by multicammer earlier) turned round and started falling.
            if len(real) < 2 or (real[-1] > real[0] - 0.5 and max(real) - real[-1] < 0.3):
                raise RuntimeError("temperature reading didn't drop while the cooler ran")
        step("cooler", cool)

    cam.close()
    report()


def report():
    print("\n== Summary")
    for name, verdict, why in results:
        print(f"   {verdict}  {name}{'  (' + why + ')' if why else ''}")
    print("\nKeep this summary if you need to report a problem.")


if __name__ == "__main__":
    main()
