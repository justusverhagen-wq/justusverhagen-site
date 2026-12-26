#!/usr/bin/env python3
"""
multicammer.py -- Raspberry Pi controller for one or more extra imaging cameras
that follow the ASIAir's dithers.

What it does
  * Talks to the ASIAir guider on TCP 4400 (read-only questions plus a
    keep-alive). Detects dithers two ways: ZWO's settle events (once their
    names are known) and jumps in the guider's lock position (always on).
  * Works out when the master camera is exposing between dithers and only
    starts a sub on the second camera when that sub will finish before the
    next dither. If a dither happens anyway, the sub is aborted and dropped.
  * Drives one or more ZWO cameras (ASI533MC Pro / ASI2600MC Pro, any ZWO
    really), each with its own exposure, gain, offset and cooling; saves FITS
    with full headers into a folder per camera.
  * Tells identical cameras apart by their serial numbers: the first time a
    camera slot gets a camera, that camera's serial is saved into the slot.
  * Serves a control page on http://<pi-name>.local:8080 for Mac or iPad.

Run on the Pi (the installer sets this up to start at boot):
    python3 multicammer.py
Try it on any computer without a camera (two identical simulated cameras):
    python3 multicammer.py --simulate-camera 2
"""

import argparse
import ctypes
import io
import ipaddress
import json
import math
import shutil
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

import numpy as np

import autofocus
import devices
from autofocus import AutofocusAbort
from devices import DeviceError

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"

DEFAULTS = {
    # ASIAir
    "asiair_ip": "",               # the followed ASIAir's address (kept in step with the list)
    # Your ASIAirs: nickname, last known address, and the hardware (MAC) address
    # multicammer learns on first contact, so it can find one again if its IP changes.
    "asiairs": [],               # [{"name": "RASA", "ip": "192.168.1.50", "mac": "..."}]
    "asiair_name": "",           # which one this Pi follows
    "asiair_port": 4400,
    # What all the cameras image
    "object": "target",
    # One entry per camera; see DEFAULT_CAMERA below for what each holds
    "cameras": None,
    # Shared camera behaviour
    "wait_for_cooling": True,    # hold the first sub until the sensor reaches the target
    "cooling_tolerance_c": 1.0,
    "cooling_timeout_min": 15.0, # stop waiting after this (a warm night may not reach target)
    "image_dir": str(HERE / "images"),
    "sdk_lib": "/usr/local/lib/libASICamera2.so",
    # The master (ASIAir) sequence
    "master_exposure_s": 300.0,
    "master_dither_every": 1,    # ASIAir dithers every N frames
    # Timing rules, from logged ASIAir sessions
    "settle_wait_s": 45.0,       # lock-only mode: wait this long after a dither
    "min_settle_s": 8.0,         # shortest master settle seen (~10 s), minus a little
    "margin_s": 6.0,             # download + safety before the next dither
    "max_settle_s": 130.0,       # ASIAir gives up settling after ~120 s
    # Guider protocol (update after the clear-night capture)
    "dither_begin_events": ["SettleBegin", "GuidingDithered"],
    "resume_events": ["SettleDone"],
    "dither_max_px": 20.0,       # bigger lock jumps are a new guide star, not a dither
    # End of the night: once the ASIAir has guided since Start, this many minutes
    # without guiding means its plan has ended (typical meridian-flip waits are
    # 11-15 min, so 30 leaves margin). Then multicammer stops and switches the
    # coolers off. 0 = never stop by itself.
    "end_of_night_min": 30.0,
    # Guiding back after a pause at least this long counts as a meridian flip
    # (typical flip waits are 11-15 min; re-centring and ASIAir autofocus are shorter)
    "flip_pause_min": 8.0,
    # Saved state
    "running": False,            # remembered, so a reboot mid-night resumes
    "precool": False,            # "Cool now": coolers on without imaging
    "web_port": 8080,
}

# Settings each camera has for itself. "match" says which physical camera a
# slot gets: "" = first free one, a model name such as "2600", or a serial
# number (16 hex characters). A slot with "" saves its camera's serial the
# first time, so identical cameras can't swap scopes between nights.
DEFAULT_CAMERA = {
    "label": "cam1",
    "match": "",
    "enabled": True,
    "exposure_s": 250.0,         # fits in the window even in lock-only mode (see README)
    "gain": 100,
    "offset": 50,
    "target_temp_c": -10.0,
    "cooler_on": True,           # cool while running or pre-cooling (never while stopped)
    "anti_dew": True,            # the camera's anti-dew heater: on all the time when ticked
    "kind": "zwo",               # "zwo": an astro camera on USB; "photo": a photo camera fired by GPIO
    # Focuser and autofocus
    "foc_dev": "none",           # none | zwo | indi:<driver> | sim
    "foc_which": "",             # ZWO: serial number (filled in on first connect)
    "foc_port": "",              # INDI: serial port, e.g. /dev/serial/by-id/...
    "af_auto": True,             # refocus by itself on the triggers below
    "af_at_start": True,
    "af_temp_delta": 1.5,        # C change since the last focus; 0 = never
    "af_after_flip": True,
    "af_step": 100,              # focuser steps between autofocus points
    "af_points": 9,
    "af_exposure_s": 3.0,
    "af_frames": 1,              # frames per autofocus point (median): 2-3 in wind or bad seeing
    "af_backlash": 0,            # extra steps to always arrive moving outward; 0 = none
    "foc_zero": 0,               # the focuser's own step count shown as 0 on the card ("Set zero here")
    # Filter wheel
    "fw_dev": "none", "fw_which": "", "fw_port": "",
    "filter_names": "L,R,G,B,Ha,OIII,SII",   # by slot, for wheels that don't store names
    "filter_plan": "",           # e.g. "L:4, R:2, G:2, B:2" (subs each, then repeat); empty = don't move
    "filter_offsets": "",        # e.g. "R:15, G:10, B:25" focuser steps relative to the autofocus filter
    "af_filter": "",             # filter to autofocus with; empty = first in the plan
    # Rotator
    "rot_dev": "none", "rot_which": "", "rot_port": "",
    "rot_angle": "",             # degrees; empty = leave it where it is
    # Photo camera (kind "photo")
    "brand": "Fujifilm",
    "shutter_pin": 17,           # GPIO (BCM) number driving the shutter optocoupler
    "focus_pin": 27,             # GPIO for the focus (half-press) line; -1 = not wired
    "busy_s": 3.0,               # time the camera needs to write a frame
}

ACC_KINDS = (("focuser", "foc"), ("wheel", "fw"), ("rotator", "rot"))


def parse_plan(text):
    """'L:4, R:2, Ha' -> [('L', 4), ('R', 2), ('Ha', 1)]"""
    out = []
    for item in str(text or "").replace(";", ",").split(","):
        item = item.strip()
        if not item:
            continue
        name, _, n = item.partition(":")
        try:
            count = max(1, int(n)) if n.strip() else 1
        except ValueError:
            raise ValueError(f"filter plan: '{item}' should look like L:4")
        out.append((name.strip(), count))
    return out


def parse_offsets(text):
    """'R:15, G:-10' -> {'r': 15, 'g': -10} (names lower-case)"""
    out = {}
    for item in str(text or "").replace(";", ",").split(","):
        if item.strip():
            name, _, n = item.partition(":")
            try:
                out[name.strip().lower()] = int(float(n))
            except ValueError:
                raise ValueError(f"focus offsets: '{item.strip()}' should look like R:15")
    return out
CAMERA_KEYS_OLD = ("exposure_s", "gain", "offset", "target_temp_c", "cooler_on")

POLL_S = 1.0                     # guider state / lock polling, also the keep-alive

# ---------------------------------------------------------------------------
# Config and log
# ---------------------------------------------------------------------------
_cfg_lock = threading.Lock()


def load_config():
    cfg = dict(DEFAULTS)
    saved = {}
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text())
        except (OSError, json.JSONDecodeError) as e:
            print(f"config.json unreadable ({e}); using defaults")
    # Older single-camera settings: move them into the first camera slot
    old = {k: saved.pop(k) for k in CAMERA_KEYS_OLD if k in saved}
    cfg.update(saved)
    cams = cfg.get("cameras") or [dict(DEFAULT_CAMERA, **old)]
    cfg["cameras"] = [dict(DEFAULT_CAMERA, **c) for c in cams]
    # Older single-ASIAir settings: start the list with that one
    airs = [dict({"name": "", "ip": "", "mac": ""}, **a) for a in cfg.get("asiairs") or []]
    if not airs:
        airs = [{"name": "ASIAir", "ip": cfg["asiair_ip"], "mac": ""}]
    cfg["asiairs"] = airs
    active = next((a for a in airs if a["name"] == cfg.get("asiair_name")), airs[0])
    cfg["asiair_name"], cfg["asiair_ip"] = active["name"], active["ip"]
    return cfg


CFG = load_config()


def cfg(key):
    with _cfg_lock:
        return CFG[key]


def cfg_path(key):
    """A path setting; relative paths are relative to multicammer's folder."""
    p = Path(cfg(key)).expanduser()
    return p if p.is_absolute() else HERE / p


def cam_cfg(slot, key):
    """One camera slot's setting."""
    with _cfg_lock:
        cams = CFG["cameras"]
        return cams[slot].get(key, DEFAULT_CAMERA[key]) if slot < len(cams) else DEFAULT_CAMERA[key]


def camera_count():
    with _cfg_lock:
        return len(CFG["cameras"])


def _coerce(key, v, default):
    try:
        if isinstance(default, bool):
            return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
        if isinstance(default, int):
            return int(float(v))
        if isinstance(default, float):
            return float(v)
        if isinstance(default, list):
            if isinstance(v, str):
                v = [x.strip() for x in v.split(",") if x.strip()]
            return [str(x) for x in v]
        return str(v).strip()
    except (TypeError, ValueError):
        raise ValueError(f"bad value for {key}: {v!r}")


def update_config(changes):
    """Validate and save shared settings coming from the web page."""
    clean = {}
    for k, v in changes.items():
        if k not in DEFAULTS or k in ("running", "precool", "cameras",
                                      "asiairs", "asiair_name", "asiair_ip"):
            continue
        clean[k] = _coerce(k, v, DEFAULTS[k])
    with _cfg_lock:
        CFG.update(clean)
        save_config_locked()
    return clean


def update_camera(slot, changes):
    """Validate and save one camera slot's settings."""
    clean = {k: _coerce(k, v, DEFAULT_CAMERA[k]) for k, v in changes.items() if k in DEFAULT_CAMERA}
    if "filter_plan" in clean:
        parse_plan(clean["filter_plan"])
    if "filter_offsets" in clean:
        parse_offsets(clean["filter_offsets"])
    if "rot_angle" in clean and clean["rot_angle"]:
        try:
            float(clean["rot_angle"])
        except ValueError:
            raise ValueError("rotator angle: a number of degrees, or empty")
    if "label" in clean and not clean["label"]:
        raise ValueError("label can't be empty")
    with _cfg_lock:
        if not 0 <= slot < len(CFG["cameras"]):
            raise ValueError(f"no camera slot {slot}")
        if "label" in clean and any(i != slot and c["label"] == clean["label"]
                                    for i, c in enumerate(CFG["cameras"])):
            raise ValueError(f"label {clean['label']!r} is already used")
        CFG["cameras"][slot].update(clean)
        save_config_locked()
    return clean


def add_camera_slot(kind="zwo"):
    with _cfg_lock:
        used = {c["label"] for c in CFG["cameras"]}
        base = "photo" if kind == "photo" else "cam"
        n = 1 if kind == "photo" else len(CFG["cameras"]) + 1
        while f"{base}{n}" in used:
            n += 1
        extra = {"exposure_s": 120, "enabled": True} if kind == "photo" else {}
        CFG["cameras"].append(dict(DEFAULT_CAMERA, label=f"{base}{n}", kind=kind, **extra))
        save_config_locked()
        return len(CFG["cameras"]) - 1


def remove_camera_slot(slot):
    """Delete a camera slot; its capture thread lets the camera go."""
    with _captures_lock:
        with _cfg_lock:
            cams = CFG["cameras"]
            if not 0 <= slot < len(cams):
                raise ValueError(f"no camera slot {slot + 1}")
            if len(cams) == 1:
                raise ValueError("keep at least one camera slot (untick 'Use this camera' to pause it)")
            label = cams.pop(slot)["label"]
            cap = CAPTURES.pop(slot)
            cap.retire(label)
            for later in CAPTURES[slot:]:
                later.slot -= 1          # under _cfg_lock: they never read a wrong slot
            save_config_locked()
    return label


def set_running(flag):
    with _cfg_lock:
        CFG["running"] = bool(flag)
        save_config_locked()


def set_precool(flag):
    with _cfg_lock:
        CFG["precool"] = bool(flag)
        save_config_locked()


def cooling_wanted():
    """Coolers run only while imaging or pre-cooling."""
    return bool(cfg("running") or cfg("precool"))


def save_config_locked():
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(CFG, indent=2))
    tmp.replace(CONFIG_PATH)


LOG = deque(maxlen=200)
_log_lock = threading.Lock()


def log(msg):
    line = f"{datetime.now():%H:%M:%S}  {msg}"
    with _log_lock:                   # several cameras log at once: one line at a time
        LOG.append(line)
        print(line, flush=True)


# ---------------------------------------------------------------------------
# Coordinator: decides when the second camera may expose
# ---------------------------------------------------------------------------
class Coordinator:
    def __init__(self):
        self.lock = threading.Lock()
        self.connected = False
        self.app_state = None
        self.dither_count = 0        # bumps on every dither: aborts a running sub
        self.stop_count = 0          # bumps when guiding is stopped on purpose: aborts too
        self.t_lostlock = None
        self.t_restart = None
        self.last_stop_star_loss = False
        self.t_last_guiding = None       # for the end-of-night watch
        self.t_guiding_end = None        # when guiding last stopped
        self.long_pauses = 0             # guiding back after a long pause (meridian flip)
        self.session = 0                 # bumps on every Start
        self.session_guided = False      # has the ASIAir guided since Start?
        self.t_disturb = None
        self.window_start = None     # monotonic times
        self.window_end = None
        self.window_source = None    # "event" or "timer"
        self.resume_events_work = False
        self.last_disturb_reason = ""

    def cycle(self):
        return cfg("master_dither_every") * (cfg("master_exposure_s") + 1.5)

    # --- inputs from the guider link ---
    def on_connection(self, up):
        with self.lock:
            self.connected = up
            if not up:
                self.app_state = None

    def on_state(self, state):
        now = time.monotonic()
        flip_s = cfg("flip_pause_min") * 60
        long_pause = None
        with self.lock:
            prev, self.app_state = self.app_state, state
            if prev in ("Guiding", "LostLock") and state not in ("Guiding", "LostLock"):
                self.t_guiding_end = now
            if (state == "Guiding" and prev not in ("Guiding", "LostLock")
                    and self.t_guiding_end is not None and now - self.t_guiding_end >= flip_s):
                self.long_pauses += 1
                long_pause = now - self.t_guiding_end
                self.t_guiding_end = None
            if state == "LostLock":
                self.t_lostlock = now
            if state == "Guiding":
                self.t_last_guiding = now
                self.session_guided = True
            guiding_before = prev in ("Guiding", "LostLock")
            stopped_now = state not in ("Guiding", "LostLock")
            # A stop straight after "lost lock" is the ASIAir re-selecting a star
            # (it keeps exposing, mount not moving). Any other stop is deliberate:
            # re-centre, flip, autofocus or end of night.
            star_loss = prev == "LostLock" or (
                self.t_lostlock is not None and now - self.t_lostlock < 12)
            if guiding_before and stopped_now:
                self.last_stop_star_loss = star_loss
                if not star_loss:
                    self.stop_count += 1
        if state == prev:
            return
        log(f"guider state: {prev} -> {state}")
        if long_pause:
            log(f"guiding back after a {long_pause / 60:.1f} min pause: treated as a meridian flip")
        if guiding_before and stopped_now:
            log("guide star lost, ASIAir re-selecting (mount not moving)" if star_loss
                else "guiding stopped on purpose (ASIAir may slew, flip or re-centre)")
        if state == "Guiding" and prev not in (None, "Guiding", "LostLock"):
            if self.last_stop_star_loss and self._resume_after_star_loss():
                return
            self._disturb("guiding (re)started", restart=True)

    def _resume_after_star_loss(self):
        """Guide star re-acquired mid-exposure: the master keeps its schedule,
        so keep the current window and allow subs straight away."""
        now = time.monotonic()
        with self.lock:
            self.t_restart = now
            self.last_stop_star_loss = False
            if not self.window_end or self.window_end <= now:
                return False             # no schedule to keep: treat as a restart
            if self.window_start is None or self.window_start > now:
                self.window_start = now
        log("guiding resumed on a new star; keeping the master's schedule")
        return True

    def is_guiding(self):
        return self.app_state == "Guiding"

    def start_session(self):
        with self.lock:
            self.session += 1
            self.session_guided = self.app_state == "Guiding"
            if self.session_guided:
                self.t_last_guiding = time.monotonic()

    def guiding_gap(self):
        """Seconds without guiding, or None if it hasn't guided since Start."""
        with self.lock:
            if not self.session_guided:
                return None
            if self.app_state == "Guiding":
                return 0.0
            return time.monotonic() - self.t_last_guiding

    def on_dither(self, reason):
        self._disturb(reason, restart=False)

    def _disturb(self, reason, restart):
        now = time.monotonic()
        with self.lock:
            # The same dither can arrive as an event and as a lock jump: merge
            if self.t_disturb and now - self.t_disturb < 4 and not restart:
                return
            self.t_disturb = now
            if restart:
                self.t_restart = now
            else:
                self.dither_count += 1
            self.last_disturb_reason = reason
            noticed = now - POLL_S       # we may have seen it up to one poll late
            if self.resume_events_work:
                self.window_start = None                  # wait for the event...
                self.window_source = "event"
            else:
                self.window_start = now + cfg("settle_wait_s")
                self.window_source = "timer"
            new_end = noticed + cfg("min_settle_s") + self.cycle()
            self.window_end = new_end
        log(f"dither/disturbance: {reason}")

    def on_resume(self, event_name):
        now = time.monotonic()
        with self.lock:
            if self.t_disturb and now - self.t_disturb > cfg("max_settle_s") + 20:
                return
            if not self.resume_events_work:
                log(f"'{event_name}' marks the master resuming: using events from now on")
            self.resume_events_work = True
            self.window_start = now
            self.window_end = now + self.cycle()
            self.window_source = "event"
        log(f"master resumed ({event_name})")

    # --- questions from the capture thread ---
    def can_start(self, exposure_s):
        now = time.monotonic()
        with self.lock:
            if not self.connected:
                return False, "waiting for the ASIAir"
            if self.app_state != "Guiding":
                return False, f"guider is {self.app_state or 'unknown'}, not guiding"
            if self.t_disturb is None:
                return False, "waiting for the first dither to learn the master's timing"
            if self.window_start is None:
                if now - self.t_disturb > cfg("max_settle_s"):
                    self.window_start = now      # settle event never came: go anyway
                    self.window_end = now + self.cycle()
                else:
                    return False, "master settling after dither"
            if now < self.window_start:
                return False, f"settle wait: {self.window_start - now:.0f} s"
            room = self.window_end - now - cfg("margin_s")
            if exposure_s > room:
                if room < 0:
                    return False, "window closed, waiting for next dither"
                return False, f"only {room:.0f} s left before next dither"
            return True, f"window open, {room:.0f} s left"

    def snapshot(self):
        now = time.monotonic()
        with self.lock:
            return {
                "connected": self.connected,
                "app_state": self.app_state,
                "source": self.window_source,
                "events_known": self.resume_events_work,
                "since_dither_s": None if self.t_disturb is None else round(now - self.t_disturb),
                "last_reason": self.last_disturb_reason,
                "opens_in_s": None if self.window_start is None else round(self.window_start - now),
                "closes_in_s": None if self.window_end is None else round(self.window_end - now),
                "dither_count": self.dither_count,
                "guided_since_start": self.session_guided,
                "long_pauses": self.long_pauses,
                "session": self.session,
                "no_guiding_s": (None if not self.session_guided else
                                 0 if self.app_state == "Guiding" else round(now - self.t_last_guiding)),
                "stop_count": self.stop_count,
            }


COORD = Coordinator()


# ---------------------------------------------------------------------------
# Your ASIAirs: nicknames, addresses, and finding them on the network
# ---------------------------------------------------------------------------
MAC_RE_ZERO = "00:00:00:00:00:00"


def arp_mac(ip):
    """The hardware address the Pi has seen for an IP (after talking to it)."""
    try:
        for line in Path("/proc/net/arp").read_text().splitlines()[1:]:
            f = line.split()
            if len(f) >= 4 and f[0] == ip and f[3] != MAC_RE_ZERO:
                return f[3].lower()
    except OSError:
        pass
    return ""


def active_asiair():
    with _cfg_lock:
        return dict(next((a for a in CFG["asiairs"] if a["name"] == CFG["asiair_name"]),
                         CFG["asiairs"][0]))


def _set_active_locked(name):
    air = next(a for a in CFG["asiairs"] if a["name"] == name)
    CFG["asiair_name"], CFG["asiair_ip"] = air["name"], air["ip"]


def select_asiair(name):
    with _cfg_lock:
        if not any(a["name"] == name for a in CFG["asiairs"]):
            raise ValueError(f"no ASIAir called {name!r}")
        _set_active_locked(name)
        save_config_locked()


def save_asiair(name, ip, old_name=None):
    """Add an ASIAir, or rename / readdress one (old_name)."""
    name, ip = str(name).strip(), str(ip).strip()
    if not name:
        raise ValueError("give the ASIAir a name")
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        raise ValueError(f"{ip!r} is not an IP address (it looks like 192.168.1.50)") from None
    with _cfg_lock:
        airs = CFG["asiairs"]
        if any(a["name"] == name and a["name"] != old_name for a in airs):
            raise ValueError(f"the name {name!r} is already used")
        air = next((a for a in airs if a["name"] == old_name), None) if old_name else None
        if air is None:
            air = {"name": name, "ip": ip, "mac": arp_mac(ip)}
            airs.append(air)
        else:
            if air["ip"] != ip:
                air["mac"] = arp_mac(ip)          # typed a new address: learn it afresh
            if CFG["asiair_name"] == air["name"]:
                CFG["asiair_name"] = name
            air["name"], air["ip"] = name, ip
        _set_active_locked(CFG["asiair_name"])
        save_config_locked()


def remove_asiair(name):
    with _cfg_lock:
        airs = CFG["asiairs"]
        if len(airs) == 1:
            raise ValueError("keep at least one ASIAir in the list")
        CFG["asiairs"] = [a for a in airs if a["name"] != name]
        if CFG["asiair_name"] == name:
            _set_active_locked(CFG["asiairs"][0]["name"])
        save_config_locked()


def learn_mac(ip, mac):
    """Remember the followed ASIAir's hardware address. Returns False if the
    device at this IP is a different one than last time."""
    if not mac:
        return True
    with _cfg_lock:
        air = next((a for a in CFG["asiairs"] if a["name"] == CFG["asiair_name"]), None)
        if air is None or air["ip"] != ip:
            return True
        if not air["mac"]:
            air["mac"] = mac
            save_config_locked()
            return True
        return air["mac"] == mac


def local_network():
    """The Pi's own address and the network to search (at most a /22)."""
    override = os.environ.get("MULTICAMMER_SCAN_NET")         # for tests
    if override:
        return None, ipaddress.ip_network(override, strict=False)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
        u.connect((cfg("asiair_ip") or "192.168.1.1", 9))     # picks the route; sends nothing
        me = u.getsockname()[0]
    prefix = 24
    try:
        out = subprocess.run(["ip", "-o", "-4", "addr", "show"], capture_output=True,
                             text=True, timeout=3).stdout
        for line in out.splitlines():
            f = line.split()
            if "inet" in f and f[f.index("inet") + 1].split("/")[0] == me:
                prefix = int(f[f.index("inet") + 1].split("/")[1])
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return me, ipaddress.ip_interface(f"{me}/{max(prefix, 22)}").network   # Deco uses a /22


def _port_open(ip, port, timeout=0.5):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe(ip, port):
    """Ask an ASIAir guider what it is doing (to help tell them apart)."""
    info = {"ip": ip, "state": None, "guide_cam": None}
    try:
        with socket.create_connection((ip, port), timeout=2) as s:
            s.settimeout(0.5)
            for i, m in enumerate(("get_app_state", "get_connected"), 1):
                s.sendall((json.dumps({"method": m, "id": i}) + "\r\n").encode())
            buf, end = b"", time.monotonic() + 2
            while time.monotonic() < end:
                try:
                    chunk = s.recv(8192)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf += chunk
                for line in buf.split(b"\n"):
                    try:
                        msg = json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if msg.get("id") == 1:
                        info["state"] = msg.get("result")
                    elif msg.get("id") == 2 and isinstance(msg.get("result"), str):
                        info["guide_cam"] = msg["result"]
                if info["state"] is not None and info["guide_cam"] is not None:
                    break
    except OSError:
        pass
    info["mac"] = arp_mac(ip)
    return info


_scan_lock = threading.Lock()


def scan_asiairs():
    """Find every ASIAir guider on the network; update moved ones in the list."""
    with _scan_lock:
        port = cfg("asiair_port")
        me, net = local_network()
        hosts = [str(h) for h in net.hosts() if str(h) != me]
        with ThreadPoolExecutor(128) as ex:
            open_ = [h for h, ok in zip(hosts, ex.map(lambda h: _port_open(h, port), hosts)) if ok]
            found = list(ex.map(lambda h: _probe(h, port), open_)) if open_ else []
        moved = []
        with _cfg_lock:
            for f in found:
                air = (next((a for a in CFG["asiairs"] if f["mac"] and a["mac"] == f["mac"]), None)
                       or next((a for a in CFG["asiairs"] if not a["mac"] and a["ip"] == f["ip"]), None))
                f["name"] = air["name"] if air else None
                if air and air["ip"] != f["ip"]:
                    moved.append((air["name"], air["ip"], f["ip"]))
                    air["ip"] = f["ip"]
                if air and not air["mac"]:
                    air["mac"] = f["mac"]
            _set_active_locked(CFG["asiair_name"])
            save_config_locked()
        for name, old, new in moved:
            log(f"ASIAir {name!r} has moved from {old} to {new}; address updated")
        log(f"network search ({net}): found {len(found)} ASIAir" + ("" if len(found) == 1 else "s"))
        return found


# ---------------------------------------------------------------------------
# Guider link (ASIAir TCP 4400)
# ---------------------------------------------------------------------------
class GuiderLink(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.pending = {}
        self.next_id = 0
        self.lock_pos = None
        self.events_seen = {}

    def run(self):
        failures, last_search = 0, 0.0
        while True:
            ip, port = cfg("asiair_ip"), cfg("asiair_port")
            name = cfg("asiair_name")
            sock = None
            stop = threading.Event()
            try:
                sock = socket.create_connection((ip, port), timeout=10)
                sock.settimeout(1.0)
                if not learn_mac(ip, arp_mac(ip)):
                    failures = 99          # someone else has this address now: search
                    raise ConnectionError(f"a different device now answers at {ip}, "
                                          f"not {name!r}")
                failures = 0
                COORD.on_connection(True)
                log(f"connected to ASIAir {name!r} guider at {ip}:{port}")
                threading.Thread(target=self.poll, args=(sock, stop), daemon=True).start()
                buf = b""
                while True:
                    if cfg("asiair_ip") != ip:
                        raise ConnectionError(f"switching to ASIAir {cfg('asiair_name')!r}")
                    try:
                        chunk = sock.recv(8192)
                    except socket.timeout:
                        continue
                    if not chunk:
                        raise ConnectionError("ASIAir closed the connection")
                    buf += chunk
                    while b"\n" in buf:
                        raw, buf = buf.split(b"\n", 1)
                        self.handle(raw.strip().decode("utf-8", "replace"))
            except OSError as e:
                failures += 1
                if failures in (1, 99) or failures % 20 == 0:
                    log(f"ASIAir {name!r} link down ({e}); retrying")
            finally:
                stop.set()
                COORD.on_connection(False)
                if sock:
                    try:
                        sock.close()
                    except OSError:
                        pass
            # It may have a new address: search the network by its hardware address
            if failures >= 3 and active_asiair()["mac"] and time.monotonic() - last_search > 120:
                last_search = time.monotonic()
                try:
                    scan_asiairs()
                except Exception as e:       # never let a search kill the link
                    log(f"network search failed: {e}")
                if failures == 99:
                    failures = 3
                if cfg("asiair_ip") != ip:
                    continue
            time.sleep(3)

    def poll(self, sock, stop):
        """Keep-alive and sensors: ask state + lock position every POLL_S."""
        while not stop.is_set():
            for method in ("test_connection", "get_app_state", "get_lock_position"):
                self.next_id += 1
                self.pending[self.next_id] = method
                try:
                    sock.sendall((json.dumps({"method": method, "id": self.next_id}) + "\r\n").encode())
                except OSError:
                    return
            stop.wait(POLL_S)

    def handle(self, line):
        if not line:
            return
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            return
        if "Event" in msg:
            name = msg["Event"]
            self.events_seen[name] = self.events_seen.get(name, 0) + 1
            if name in cfg("dither_begin_events"):
                COORD.on_dither(f"event {name}")
            elif name in cfg("resume_events"):
                COORD.on_resume(name)
            return
        method = self.pending.pop(msg.get("id"), None)
        if method is None or msg.get("code", 0) != 0 or "error" in msg:
            return
        result = msg.get("result")
        if method == "get_app_state":
            COORD.on_state(result)
        elif method == "get_lock_position":
            self.on_lock(result)

    def on_lock(self, value):
        cur = to_xy(value)
        # Forget the lock whenever the guider isn't guiding: the first reading
        # after it resumes (possibly on the same star, a fraction of a pixel
        # away) is a new baseline, not a dither.
        if not COORD.is_guiding():
            self.lock_pos = None
            return
        prev, self.lock_pos = self.lock_pos, cur
        if prev and cur:
            d = math.dist(prev, cur)
            if d > 0.05:
                if d <= cfg("dither_max_px"):
                    COORD.on_dither(f"lock moved {d:.2f} px")
                else:
                    log(f"new guide star (lock moved {d:.0f} px)")


def to_xy(v):
    if isinstance(v, (list, tuple)) and len(v) >= 2:
        try:
            return float(v[0]), float(v[1])
        except (TypeError, ValueError):
            return None
    if isinstance(v, dict) and "x" in v and "y" in v:
        try:
            return float(v["x"]), float(v["y"])
        except (TypeError, ValueError):
            return None
    return None


GUIDER = GuiderLink()


# ---------------------------------------------------------------------------
# Cameras
# ---------------------------------------------------------------------------
BAYER = {0: "RGGB", 1: "BGGR", 2: "GRBG", 3: "GBRG"}


class _ASI_SN(ctypes.Structure):
    _fields_ = [("id", ctypes.c_ubyte * 8)]


class ZwoSdk:
    """ZWO's camera library, loaded once for the whole program."""
    asi = None
    raw = None

    @classmethod
    def load(cls, sdk_lib):
        if cls.asi is None:
            import zwoasi as asi
            asi.init(sdk_lib)
            cls.asi = asi
            try:   # zwoasi doesn't offer the serial number: ask the library directly
                cls.raw = ctypes.CDLL(sdk_lib)
                cls.raw.ASIGetSerialNumber.argtypes = [ctypes.c_int, ctypes.POINTER(_ASI_SN)]
                cls.raw.ASIGetSerialNumber.restype = ctypes.c_int
            except (OSError, AttributeError):
                cls.raw = None
        return cls.asi

    @classmethod
    def cameras(cls, sdk_lib):
        """[(camera_id, name, properties)] in USB list order.

        ZWO's camera ID, not the position in this list, is what opening a
        camera and every later call need. The two are only equal when all
        cameras were plugged in before the program started; plug one in or
        out while it runs and they differ. (zwoasi assumes they are equal.)"""
        asi = cls.load(sdk_lib)
        out = []
        for i in range(asi.get_num_cameras()):
            p = asi._get_camera_property(i)
            out.append((int(p["CameraID"]), p["Name"], p))
        return out

    @classmethod
    def names(cls, sdk_lib):
        return [name for _, name, _ in cls.cameras(sdk_lib)]

    @classmethod
    def open(cls, camera_id, prop):
        """A zwoasi Camera for ZWO camera ID camera_id (not a list position)."""
        asi = cls.asi
        cam = asi.Camera.__new__(asi.Camera)
        cam.id, cam.default_timeout, cam.closed = camera_id, -1, True
        asi._open_camera(camera_id)
        cam.closed = False
        try:
            asi._init_camera(camera_id)
        except Exception:
            cam.close()
            raise
        # zwoasi looks properties up by list position: give it the right ones
        cam.get_camera_property = lambda: dict(prop)
        return cam

    @classmethod
    def serial(cls, camera_id):
        if cls.raw is None:
            return None
        sn = _ASI_SN()
        if cls.raw.ASIGetSerialNumber(camera_id, ctypes.byref(sn)) != 0:
            return None
        return bytes(sn.id).hex()


class ZwoCamera:
    kind = "zwo"
    """One ZWO ASI camera through the zwoasi Python library."""

    def __init__(self, sdk_lib, camera_id=0):
        asi = ZwoSdk.load(sdk_lib)
        self.asi = asi
        cams = ZwoSdk.cameras(sdk_lib)
        p = next((prop for cid, _, prop in cams if cid == camera_id), None)
        if p is None:
            raise RuntimeError("no ZWO camera found on USB" if not cams
                               else f"no camera with ZWO id {camera_id}")
        self.index = camera_id           # ZWO's camera ID (the pool's key)
        self.cam = ZwoSdk.open(camera_id, p)
        self.name = p.get("Name", "ZWO camera")
        self.width, self.height = int(p["MaxWidth"]), int(p["MaxHeight"])
        self.color = bool(p.get("IsColorCam", True))
        self.bayer = BAYER.get(p.get("BayerPattern", 0), "RGGB") if self.color else None
        self.pixel_um = p.get("PixelSize")
        self.cooled = bool(p.get("IsCoolerCam", False))
        self.serial = ZwoSdk.serial(camera_id)
        controls = self._try(self.cam.get_controls) or {}
        dew = controls.get("AntiDewHeater")        # ZWO's name for it (e.g. on the 2600MC Pro)
        self.dew_ctl = dew.get("ControlType") if dew else None
        self._temp_seen = False          # the first reading after connecting is 0.0
        self.cam.set_roi(start_x=0, start_y=0, width=self.width, height=self.height,
                         bins=1, image_type=asi.ASI_IMG_RAW16)
        self._try(lambda: self.cam.set_control_value(asi.ASI_BANDWIDTHOVERLOAD, 80))
        self._try(lambda: self.cam.set_control_value(asi.ASI_HIGH_SPEED_MODE, 0))

    @staticmethod
    def _try(fn):
        try:
            return fn()
        except Exception:
            return None

    def apply(self, gain, offset, target_temp, cooler_on, anti_dew):
        a = self.asi
        self.cam.set_control_value(a.ASI_GAIN, int(gain))
        self.cam.set_control_value(getattr(a, "ASI_OFFSET", a.ASI_BRIGHTNESS), int(offset))
        if self.cooled:
            self.cam.set_control_value(a.ASI_TARGET_TEMP, int(round(target_temp)))
            self.cam.set_control_value(a.ASI_COOLER_ON, 1 if cooler_on else 0)
        if self.dew_ctl is not None:
            self.cam.set_control_value(self.dew_ctl, 1 if anti_dew else 0)

    def readings(self):
        a = self.asi
        temp = self.cam.get_control_value(a.ASI_TEMPERATURE)[0] / 10.0
        power = self._try(lambda: self.cam.get_control_value(a.ASI_COOLER_POWER_PERC)[0])
        # Tested on an ASI533MC Pro: right after connecting it reports exactly
        # 0.0 C until it has measured. Treat that as "not known yet".
        if temp == 0.0 and not self._temp_seen:
            return None, power
        self._temp_seen = True
        return temp, power

    def start(self, exposure_s):
        self.cam.set_control_value(self.asi.ASI_EXPOSURE, int(exposure_s * 1e6))
        self.cam.start_exposure()

    def poll(self):
        s = self.cam.get_exposure_status()
        a = self.asi
        return {a.ASI_EXP_SUCCESS: "done", a.ASI_EXP_FAILED: "failed"}.get(s, "working")

    def abort(self):
        self._try(self.cam.stop_exposure)

    def read(self):
        data = self.cam.get_data_after_exposure()
        return np.frombuffer(data, dtype="<u2").reshape(self.height, self.width)

    def close(self):
        self._try(self.cam.close)


class SimCamera:
    kind = "zwo"
    """Stand-in camera so the whole app can be tried without hardware.
    All simulated cameras are the same model, like two identical real ones;
    only their serial numbers differ."""
    NAME = "Simulated ASI2600MC Pro"

    def __init__(self, index=0, serial=None):
        self.index = index
        self.serial = serial or f"5e0000000000{index:04x}"
        self.name = self.NAME
        self.width, self.height = 1248, 832     # small, to keep tests quick
        self.color, self.bayer, self.pixel_um, self.cooled = True, "RGGB", 3.76, True
        self.temp, self.target, self.cooler = 18.0, -10.0, False
        self.dew_ctl, self.dew = 21, False
        self.t_end = None
        rng = np.random.default_rng(index + 1)
        self.stars = [(rng.uniform(0, self.width), rng.uniform(0, self.height), rng.uniform(500, 20000))
                      for _ in range(120)]

    def apply(self, gain, offset, target_temp, cooler_on, anti_dew):
        self.target, self.cooler, self.dew = target_temp, cooler_on, anti_dew

    def readings(self):
        goal = self.target if self.cooler else 18.0
        self.temp += (goal - self.temp) * 0.2
        return round(self.temp, 1), (60 if self.cooler else 0)

    def start(self, exposure_s):
        self.t_end = time.monotonic() + exposure_s

    def poll(self):
        return "done" if time.monotonic() >= self.t_end else "working"

    def abort(self):
        self.t_end = None

    sim_focuser = None                  # a SimFocuser on the same card blurs the stars

    def read(self):
        rng = np.random.default_rng()
        img = rng.normal(1200, 40, (self.height, self.width))
        blur = self.sim_focuser.defocus() if self.sim_focuser else 0.0
        sigma = float(np.hypot(1.4, blur))
        R = int(4 * sigma) + 2
        yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
        for x, y, f in self.stars[:40]:
            ix, iy = int(x), int(y)
            if not (R <= ix < self.width - R and R <= iy < self.height - R):
                continue
            g = np.exp(-((xx - (x - ix)) ** 2 + (yy - (y - iy)) ** 2) / (2 * sigma ** 2))
            img[iy - R:iy + R + 1, ix - R:ix + R + 1] += f * 2 * g * (1.4 / sigma) ** 2
        return np.clip(img, 0, 65535).astype(np.uint16)

    def close(self):
        pass


def is_serial(text):
    t = (text or "").strip().lower()
    return len(t) == 16 and all(c in "0123456789abcdef" for c in t)


class CameraPool:
    """Finds the connected cameras and gives each one to exactly one slot."""

    def __init__(self, simulate=0, sim_serials=None):
        self.simulate = simulate
        self.sim_serials = sim_serials or [None] * simulate
        self.lock = threading.Lock()
        self.owned = {}          # ZWO camera id -> slot label
        self.detected = {}       # ZWO camera id -> {"name", "serial"}

    def _names(self):
        """{camera id: model name} of the cameras on USB now."""
        if self.simulate:
            return {i: SimCamera.NAME for i in range(self.simulate)}
        return {cid: name for cid, name, _ in ZwoSdk.cameras(str(cfg_path("sdk_lib")))}

    def _open(self, cid):
        if self.simulate:
            return SimCamera(cid, self.sim_serials[cid])
        return ZwoCamera(str(cfg_path("sdk_lib")), cid)

    def scan(self):
        """Open each free camera briefly to learn its serial number."""
        with self.lock:
            names = self._names()
            for gone in [i for i in self.detected if i not in names and i not in self.owned]:
                del self.detected[gone]          # unplugged
            for i, name in names.items():
                if i in self.owned:
                    continue
                try:
                    cam = self._open(i)
                    self.detected[i] = {"name": cam.name, "serial": cam.serial}
                    cam.close()
                except Exception as e:
                    self.detected[i] = {"name": name, "serial": None, "error": str(e)}
            return self.listing()

    def listing(self):
        return [{"index": i, "name": d["name"], "serial": d.get("serial"),
                 "slot": self.owned.get(i)} for i, d in sorted(self.detected.items())]

    def claim(self, label, match):
        """Open the camera this slot should have. Returns (camera, warning)."""
        m = (match or "").strip()
        with self.lock:
            names = self._names()
            free = [i for i in names if i not in self.owned]
            if not names:
                raise RuntimeError("no ZWO camera found on USB")
            if is_serial(m):
                known = [i for i in free if (self.detected.get(i, {}).get("serial") or "").lower() == m.lower()]
                for i in known + [i for i in free if i not in known]:
                    cam = self._open(i)
                    self.detected[i] = {"name": cam.name, "serial": cam.serial}
                    if (cam.serial or "").lower() == m.lower():
                        self.owned[i] = label
                        return cam, None
                    cam.close()
                raise RuntimeError(f"camera with serial {m} not connected (or used by another slot)")
            if m:
                free = [i for i in free if m.lower() in names[i].lower()]
                if not free:
                    raise RuntimeError(f"no free camera matching '{m}'")
            if not free:
                raise RuntimeError("all connected cameras are already used by other slots")
            i = free[0]
            cam = self._open(i)
            self.detected[i] = {"name": cam.name, "serial": cam.serial}
            self.owned[i] = label
            warning = None
            same = [j for j in free if names[j] == names[i]]
            if len(same) > 1:
                warning = (f"{len(same)} identical {names[i]} cameras were free; this slot took "
                           f"serial {cam.serial}. If that's the wrong scope, swap the "
                           f"'Which camera' serials of the two slots.")
            return cam, warning

    def release(self, cam):
        with self.lock:
            self.owned.pop(getattr(cam, "index", None), None)
        cam.close()

    def relabel(self, old, new):
        with self.lock:
            for i, lab in self.owned.items():
                if lab == old:
                    self.owned[i] = new


POOL = None
ACC = None              # focusers, filter wheels and rotators (devices.AccessoryPool)
SIM_GPIO = False        # photo-camera triggers only pretend (simulation / tests)


# ---------------------------------------------------------------------------
# Saving and preview
# ---------------------------------------------------------------------------
def save_fits(cam, img, meta):
    from astropy.io import fits
    day = night_date()
    obj, label = safe(cfg("object")), safe(meta["label"])
    folder = cfg_path("image_dir") / day / obj / label
    test = meta.get("test", False)
    filt = safe(meta["filter"]) if meta.get("filter") else None
    if filt:
        folder = folder / filt           # one folder per filter, as stacking tools like
    if test:
        folder = folder / "test"         # kept apart, so stacking never picks them up
    folder.mkdir(parents=True, exist_ok=True)
    stamp = meta["start_utc"].astimezone().strftime("%Y%m%d-%H%M%S")   # the Pi's local time
    temp_part = "" if meta["temp"] is None else f"_{meta['temp']:.0f}C"
    exp_part = f"{meta['exposure']:g}s"
    name = (f"{obj}_{label}_{'Test' if test else 'Light'}{'_' + filt if filt else ''}_{exp_part}_g{meta['gain']}"
            f"{temp_part}_{stamp}.fits")
    h = fits.Header()
    h["IMAGETYP"] = "Test" if test else "Light Frame"
    h["OBJECT"] = cfg("object")
    h["EXPTIME"] = (meta["exposure"], "seconds")
    h["EXPOSURE"] = meta["exposure"]
    h["DATE-OBS"] = (meta["start_utc"].strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3], "UTC start")
    h["INSTRUME"] = cam.name
    if cam.serial:
        h["SERIALNO"] = (cam.serial, "camera serial number")
    h["CAMLABEL"] = (meta["label"], "multicammer camera slot")
    h["GAIN"] = meta["gain"]
    h["OFFSET"] = meta["offset"]
    if meta["temp"] is not None:
        h["CCD-TEMP"] = (meta["temp"], "C at end of exposure")
    h["SET-TEMP"] = meta["set_temp"]
    if cam.pixel_um:
        h["XPIXSZ"] = cam.pixel_um
        h["YPIXSZ"] = cam.pixel_um
    if cam.bayer:
        h["BAYERPAT"] = cam.bayer
        h["XBAYROFF"] = 0
        h["YBAYROFF"] = 0
    h["GATING"] = (meta["gating"], "how the dither window was known")
    if meta.get("filter"):
        h["FILTER"] = meta["filter"]
    if meta.get("focus_pos") is not None:
        h["FOCUSPOS"] = (meta["focus_pos"], "focuser position, steps")
        if meta.get("focus_zero") is not None:
            h["FOCUSREL"] = (meta["focus_pos"] - meta["focus_zero"], "focuser steps from the card's zero")
    if meta.get("focus_temp") is not None:
        h["FOCTEMP"] = (meta["focus_temp"], "focuser temperature, C")
    h["SWCREATE"] = "ASIAirMulticammer"
    path = folder / name
    if path.exists():                    # two test shots within a second
        path = folder / name.replace(".fits", f"_{int(time.time() * 1000) % 1000:03d}.fits")
    fits.writeto(path, img, h, overwrite=False)
    return path


def safe(s):
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in str(s)) or "target"


def night_date():
    """The date the night started: frames after midnight stay in the evening's folder."""
    return (datetime.now() - timedelta(hours=12)).strftime("%Y-%m-%d")


def frame_stats(img, bayer):
    """Histogram and numbers for the card: per colour for a colour camera."""
    a = np.asarray(img)
    if bayer and len(bayer) == 4:
        planes = {}
        for i, ch in enumerate(bayer.upper()):
            planes.setdefault(ch, []).append(a[i // 2::2, i % 2::2])
        chans = [(ch, np.concatenate([p.ravel() for p in planes[ch]])) for ch in "RGB" if ch in planes]
    else:
        chans = [("L", a.ravel())]
    step = max(1, int(a.size // 2_000_000))        # sample big frames
    chans = [(n, v[::step]) for n, v in chans]
    allv = np.concatenate([v for _, v in chans])
    p995 = float(np.percentile(allv, 99.5))
    zoom = int(min(65536, max(256, p995 * 1.5)))
    return {
        "channels": [n for n, _ in chans],
        "full": [np.histogram(v, bins=256, range=(0, 65536))[0].tolist() for _, v in chans],
        "zoom": [np.histogram(v, bins=256, range=(0, zoom))[0].tolist() for _, v in chans],
        "zoom_max": zoom,
        "median": {n: int(np.median(v)) for n, v in chans},
        "mean": round(float(allv.mean()), 1),
        "min": int(allv.min()), "max": int(allv.max()),
        "saturated_pct": round(100.0 * float((allv >= 65000).mean()), 3),
    }


def make_preview(img, bayer, max_w=900):
    from PIL import Image
    a = img.astype(np.float32)
    if bayer:
        offs = {"RGGB": ((0, 0), (1, 1)), "BGGR": ((1, 1), (0, 0)),
                "GRBG": ((0, 1), (1, 0)), "GBRG": ((1, 0), (0, 1))}[bayer]
        (ry, rx), (by, bx) = offs
        r = a[ry::2, rx::2]
        b = a[by::2, bx::2]
        g = (a[ry::2, 1 - rx::2] + a[1 - ry::2, rx::2]) / 2
        h = min(x.shape[0] for x in (r, g, b))
        w = min(x.shape[1] for x in (r, g, b))
        chans = [r[:h, :w], g[:h, :w], b[:h, :w]]
    else:
        chans = [a]
    step = max(1, math.ceil(chans[0].shape[1] / max_w))
    chans = [stretch(c[::step, ::step]) for c in chans]
    rgb = np.dstack(chans * 3 if len(chans) == 1 else chans)
    im = Image.fromarray((rgb * 255).astype(np.uint8))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=82)
    return out.getvalue()


def stretch(c, target=0.25):
    """Auto-stretch one channel (median/MAD screen-transfer, like a quick STF)."""
    med = float(np.median(c))
    mad = float(np.median(np.abs(c - med))) * 1.4826 or 1.0
    lo = max(float(c.min()), med - 2.8 * mad)
    hi = float(np.percentile(c, 99.95))
    if hi <= lo:
        hi = lo + 1
    x = np.clip((c - lo) / (hi - lo), 0, 1)
    m = mtf(target, (med - lo) / (hi - lo))
    return mtf(m, x)


def mtf(m, x):
    return ((m - 1) * x) / ((2 * m - 1) * x - m)


# ---------------------------------------------------------------------------
# Capture: one thread per camera slot
# ---------------------------------------------------------------------------
class Capture(threading.Thread):
    def __init__(self, slot):
        super().__init__(daemon=True)
        self.slot = slot
        self.cam = None
        self.lock = threading.Lock()
        self.info = {"camera": None, "serial": None, "temp": None, "cooler_power": None,
                     "cooler": False, "anti_dew": None,
                     "exposing": False, "test": False, "exp_len": None, "exp_elapsed": None,
                     "gate": "stopped", "saved": 0, "aborted": 0, "last_file": None,
                     "error": None, "warning": None,
                     "focuser": None, "wheel": None, "rotator": None, "acc_errors": {},
                     "af": None, "af_running": False, "af_points": [], "af_pending": None,
                     "filter": None, "next_filter": None}
        self.preview = None
        self.preview_version = 0
        self.applied = None
        self.stop_now = threading.Event()
        self.cooling_since = None        # when the current cooler target was set
        self.reached_target = False      # once true, small drifts don't hold subs again
        self.claimed_label = None
        self.test_req = None              # seconds, when a test shot was asked for
        self.hist = None                  # histogram of the last frame
        self.retired = threading.Event()  # its slot was removed on the page
        self.retired_label = None
        # accessories, autofocus and filters
        self.acc = {k: None for k, _ in ACC_KINDS}
        self.acc_key = {k: None for k, _ in ACC_KINDS}
        self.acc_retry = {k: 0.0 for k, _ in ACC_KINDS}
        self.acc_errs = {}
        self.acc_read = 0.0
        self.manual = deque()             # moves asked for on the page, done between subs
        self.af_req = None                # autofocus asked for on the page
        self.af_pending = None            # automatic autofocus due (the reason)
        self.af_temp = None               # focuser temperature at the last focus
        self.af_session = None
        self.af_pauses = None
        self.af_next_try = 0.0
        self.focus_ref = None             # best focus for the autofocus filter
        self.cur_filter = None
        self.plan_i = 0
        self.plan_session = None
        self.rot_done = None
        self.photo_key = None
        self.busy_until = 0.0             # photo camera still writing its last frame

    def c(self, key):
        with _cfg_lock:                   # slot and settings read together
            cams = CFG["cameras"]
            return (cams[self.slot].get(key, DEFAULT_CAMERA[key]) if self.slot < len(cams)
                    else DEFAULT_CAMERA[key])

    def request_test(self, seconds):
        seconds = float(seconds)
        if not 0.001 <= seconds <= 600:
            raise ValueError("test exposure: 0.001 to 600 s")
        with self.lock:
            if self.cam is None:
                raise ValueError("no camera connected to this card")
            if self.info["exposing"] or self.test_req:
                raise ValueError("this camera is busy with an exposure; try again when it's done")
            self.test_req = seconds

    def retire(self, label):
        """Called with the config lock held: no settings reads here."""
        self.retired_label = label
        self.retired.set()
        self.stop_now.set()

    def say(self, msg):
        label = self.retired_label if self.retired.is_set() else self.c("label")
        log(f"[{label}] {msg}")

    def _shut_down(self):
        for kind, _ in ACC_KINDS:
            if self.acc[kind] is not None:
                ACC.release(kind, self.acc[kind])
                self.acc[kind] = None
        cam, self.cam = self.cam, None
        if cam is None:
            self.say("camera slot removed")
            return
        try:
            if cam.cooled and self.applied and self.applied[3]:
                cam.apply(self.applied[0], self.applied[1], self.applied[2], False, self.applied[4])
        except Exception as e:
            self.say(f"couldn't switch the cooler off: {e}")
        POOL.release(cam)
        self.say(f"camera slot removed: {cam.name} let go, cooler off")

    def set_info(self, **kw):
        with self.lock:
            self.info.update(kw)

    def run(self):
        last_read = 0
        while True:
            if self.retired.is_set():
                self._shut_down()
                return
            try:
                if self.cam is None:
                    self.connect()
                    continue
                if not self.still_wanted():
                    self.say("camera settings changed: letting go of " + (
                        self.cam.name if self.cam.kind == "photo" else f"serial {self.cam.serial}"))
                    POOL.release(self.cam)
                    self.cam = None
                    self.applied = None
                    continue
                if self.c("label") != self.claimed_label:
                    POOL.relabel(self.claimed_label, self.c("label"))
                    self.claimed_label = self.c("label")
                photo = self.cam.kind == "photo"
                if not photo:
                    self.apply_settings()
                    self.sync_accessories()
                if time.monotonic() - last_read > 5:
                    t, p = self.cam.readings()
                    self.set_info(temp=t, cooler_power=p)
                    last_read = time.monotonic()
                if time.monotonic() < self.busy_until:
                    self.set_info(gate="photo camera still writing its frame")
                    time.sleep(0.3)
                    continue
                if self.manual:
                    self.do_manual(self.manual.popleft())
                    continue
                if not photo and self.acc["focuser"]:
                    self.check_af_triggers()
                    reason = self.af_req or (self.af_pending if cfg("running") and self.c("enabled")
                                             else None)
                    if reason and (self.af_req or time.monotonic() >= self.af_next_try):
                        if self.af_req or COORD.is_guiding():
                            self.do_autofocus(reason, manual=bool(self.af_req))
                            continue
                        self.set_info(gate=f"autofocus due ({reason}): waiting for the ASIAir to guide")
                        time.sleep(0.5)
                        continue
                if self.test_req:
                    try:
                        self.expose(test=self.test_req)
                    finally:
                        self.test_req = None
                    continue
                if not cfg("running"):
                    self.set_info(gate="cooling only, not imaging" if cfg("precool") else "stopped")
                    time.sleep(0.5)
                    continue
                if not self.c("enabled"):
                    self.set_info(gate="this camera is switched off")
                    time.sleep(0.5)
                    continue
                if not photo:
                    snap = COORD.snapshot()
                    if self.plan_session != snap["session"]:
                        self.plan_session, self.plan_i = snap["session"], 0
                    want = self.plan_filter()
                    self.set_info(next_filter=want)
                    if want and want.lower() != (self.cur_filter or "").lower():
                        self.set_filter(want, "filter plan")
                        continue
                    r = self.acc["rotator"]
                    if r is not None and r.moving():
                        self.set_info(gate="rotator turning")
                        time.sleep(0.5)
                        continue
                ok, why = self.cooling_ready()
                if ok:
                    ok, why = COORD.can_start(self.c("exposure_s"))
                self.set_info(gate=why)
                if ok:
                    self.expose()
                else:
                    time.sleep(0.5)
            except DeviceError as e:          # focuser / wheel / rotator trouble: keep the camera
                self.say(f"accessory error: {e}")
                self.set_info(warning=str(e))
                time.sleep(5)
            except Exception as e:
                self.say(f"camera error: {e}")
                traceback.print_exc()
                self.set_info(error=str(e), camera=None, exposing=False)
                if self.cam:
                    POOL.release(self.cam)
                self.cam = None
                self.applied = None
                time.sleep(5)

    def _end_turn(self):
        with _turn_cv:
            _turn["next"] = max(_turn["next"], self.slot + 1)
            _turn_cv.notify_all()

    def still_wanted(self):
        """Does this slot's 'Which camera' setting still point at our camera?"""
        if self.c("kind") == "photo" or self.cam.kind == "photo":
            return self.cam.kind == "photo" and self._photo_key() == self.photo_key
        m = (self.c("match") or "").strip().lower()
        if is_serial(m):
            return (self.cam.serial or "").lower() == m
        return not m or m in self.cam.name.lower()

    def _photo_key(self):
        fp = self.c("focus_pin")
        return (self.c("brand"), self.c("shutter_pin"), fp if fp >= 0 else None)

    def connect_photo(self):
        brand, shutter, focus = key = self._photo_key()
        for other in list(CAPTURES):
            if other is not self and other.photo_key and other.cam is not None:
                clash = {shutter, focus} & {other.photo_key[1], other.photo_key[2]} - {None}
                if clash:
                    self.set_info(camera=None, error=f"GPIO {sorted(clash)[0]} is already used by "
                                                     f"{other.c('label')}")
                    time.sleep(5)
                    return
        try:
            self.cam = devices.PhotoTrigger(brand, shutter, focus, simulate=SIM_GPIO)
        except Exception as e:
            self.set_info(camera=None, error=f"photo camera trigger: {e}")
            time.sleep(10)
            return
        self.photo_key = key
        self.claimed_label = self.c("label")
        self.say(f"photo camera ready: {self.cam.name}" + (" (simulated GPIO)" if SIM_GPIO else ""))
        self.set_info(camera=self.cam.name, serial=None, error=None, warning=None)

    def connect(self):
        if self.c("kind") == "photo":
            if not getattr(self, "_tried", False):
                self._tried = True
                self._end_turn()
            return self.connect_photo()
        first = not getattr(self, "_tried", False)
        if first:                         # wait for lower slots' first claim
            with _turn_cv:
                _turn_cv.wait_for(lambda: _turn["next"] >= self.slot, timeout=30)
        try:
            cam, warning = POOL.claim(self.c("label"), self.c("match"))
        except Exception as e:
            self.set_info(camera=None, serial=None, error=f"camera: {e}")
            if first:
                self._end_turn()
            time.sleep(10)
            return
        finally:
            self._tried = True
        if first:
            self._end_turn()
        self.cam = cam
        self.claimed_label = self.c("label")
        self.say(f"camera connected: {cam.name}, serial {cam.serial or 'unknown'}, "
                 f"{cam.width}x{cam.height}{' ' + cam.bayer if cam.bayer else ''}")
        if warning:
            self.say(warning)
        # Pin the slot to this camera so identical cameras can't swap scopes
        if cam.serial and not is_serial(self.c("match")):
            update_camera(self.slot, {"match": cam.serial})
            self.say(f"slot now pinned to serial {cam.serial}")
        self.set_info(camera=cam.name, serial=cam.serial, error=None, warning=warning)

    # --- accessories --------------------------------------------------------
    def sync_accessories(self):
        """Open, swap or let go of the focuser / wheel / rotator as the card says."""
        for kind, p in ACC_KINDS:
            dev_type = self.c(p + "_dev") or "none"
            which, port = self.c(p + "_which").strip(), self.c(p + "_port").strip()
            key = (dev_type, which.lower(), port)
            cur, old = self.acc[kind], self.acc_key[kind]
            if cur is not None and key != old:
                if old and key[0] == old[0] and key[2] == old[2] and key[1] == (cur.serial or "").lower():
                    self.acc_key[kind] = key          # just the serial being filled in
                    continue
                self.say(f"{kind}: settings changed, letting go of {cur.name}")
                ACC.release(kind, cur)
                self.acc[kind] = cur = None
                self.acc_errs.pop(kind, None)
            if cur is None:
                if dev_type == "none":
                    self.acc_key[kind] = key
                    self.acc_errs.pop(kind, None)
                    continue
                if key == old and time.monotonic() < self.acc_retry[kind]:
                    continue
                self.acc_key[kind] = key
                try:
                    dev = ACC.open(kind, dev_type, which, port, self.c("label"))
                except Exception as e:
                    if self.acc_errs.get(kind) != str(e):
                        self.say(f"{kind}: {e}")
                    self.acc_errs[kind] = str(e)
                    self.acc_retry[kind] = time.monotonic() + 30
                    continue
                self.acc[kind] = dev
                self.acc_errs.pop(kind, None)
                self.say(f"{kind} connected: {dev.name}" + (f", serial {dev.serial}" if dev.serial else ""))
                if dev_type == "zwo" and dev.serial and not which:
                    update_camera(self.slot, {p + "_which": dev.serial})
                    self.acc_key[kind] = (dev_type, dev.serial.lower(), port)
                    self.say(f"{kind} pinned to serial {dev.serial}")
                if kind == "wheel":
                    self.cur_filter = None
                if kind == "rotator":
                    self.rot_done = None
        f = self.acc["focuser"]
        if isinstance(self.cam, SimCamera):
            self.cam.sim_focuser = f if isinstance(f, devices.SimFocuser) else None
        r, want = self.acc["rotator"], self.c("rot_angle").strip()
        if r is not None and want and want != self.rot_done:
            self.say(f"rotator to {float(want):g} degrees")
            r.move_to(float(want))
            self.rot_done = want
        if time.monotonic() - self.acc_read > 2:
            self.acc_read = time.monotonic()
            self.read_accessories()

    def _lost(self, kind, e):
        dev = self.acc[kind]
        self.say(f"{kind} {dev.name if dev else ''} stopped answering ({e}); will reconnect")
        ACC.release(kind, dev)
        self.acc[kind] = None
        self.acc_errs[kind] = f"lost: {e}"
        self.acc_retry[kind] = time.monotonic() + 10

    def read_accessories(self):
        out = {"focuser": None, "wheel": None, "rotator": None}
        f = self.acc["focuser"]
        if f is not None:
            try:
                out["focuser"] = {"name": f.name, "serial": f.serial, "pos": f.position(),
                                  "moving": f.moving(), "temp": f.temperature(), "max": f.max_step}
            except Exception as e:
                self._lost("focuser", e)
        w = self.acc["wheel"]
        if w is not None:
            try:
                slot, names = w.position(), self.filter_names()
                name = names[slot - 1] if slot and slot <= len(names) else None
                if slot:
                    self.cur_filter = name
                out["wheel"] = {"name": w.name, "serial": w.serial, "slot": slot, "slots": w.slots,
                                "filter": name, "names": names}
            except Exception as e:
                self._lost("wheel", e)
        r = self.acc["rotator"]
        if r is not None:
            try:
                out["rotator"] = {"name": r.name, "serial": r.serial, "angle": r.angle(),
                                  "moving": r.moving()}
            except Exception as e:
                self._lost("rotator", e)
        self.set_info(acc_errors=dict(self.acc_errs), filter=self.cur_filter,
                      af_pending=self.af_pending, **out)

    def filter_names(self):
        w = self.acc["wheel"]
        names = (w.names() if w is not None else None) or [
            n.strip() for n in self.c("filter_names").split(",") if n.strip()]
        slots = w.slots if w is not None else len(names)
        return (names + [f"slot {i}" for i in range(len(names) + 1, slots + 1)])[:slots]

    def plan_filter(self):
        if self.acc["wheel"] is None:
            return None
        plan = parse_plan(self.c("filter_plan"))
        if not plan:
            return None
        seq = [name for name, n in plan for _ in range(n)]
        return seq[self.plan_i % len(seq)]

    def af_filter_name(self):
        if self.acc["wheel"] is None:
            return None
        plan = parse_plan(self.c("filter_plan"))
        return self.c("af_filter").strip() or (plan[0][0] if plan else None)

    def set_filter(self, name, why):
        """Turn the wheel to a filter and shift focus by its offset."""
        w = self.acc["wheel"]
        names = self.filter_names()
        low = [n.lower() for n in names]
        if name.lower() not in low:
            raise DeviceError(f"filter '{name}' isn't one of this wheel's filters ({', '.join(names)})")
        slot = low.index(name.lower()) + 1
        before = self.cur_filter
        if w.position() != slot:
            self.say(f"filter {names[slot - 1]} ({why})")
            w.move_to(slot)
            devices.wait_until(lambda: w.position() == slot, 60, "the filter wheel")
        self.cur_filter = names[slot - 1]
        self.set_info(filter=self.cur_filter)
        f, offs = self.acc["focuser"], parse_offsets(self.c("filter_offsets"))
        if f is not None and offs:
            if self.focus_ref is None:          # assume focus is right for the filter we came from
                self.focus_ref = f.position() - offs.get((before or "").lower(), 0)
            target = self.focus_ref + offs.get(self.cur_filter.lower(), 0)
            if target != f.position():
                self.say(f"focus offset for {self.cur_filter}: focuser to {target}")
                self.move_focuser(target)

    def move_focuser(self, target):
        f = self.acc["focuser"]
        back = max(0, int(self.c("af_backlash")))
        if back and target < f.position():
            f.move_to(target - back)
            devices.wait_until(lambda: not f.moving(), 120, "the focuser")
        f.move_to(target)
        time.sleep(0.2)
        devices.wait_until(lambda: not f.moving(), 120, "the focuser")

    def do_manual(self, item):
        what, value = item
        try:
            if what == "focus_by":
                f = self.acc["focuser"]
                if f is None:
                    raise DeviceError("no focuser connected")
                target = max(0, min(f.max_step, f.position() + int(value)))
                self.say(f"focuser {int(value):+d} steps to {target} (from the page)")
                self.move_focuser(target)
                self.focus_ref = None           # focus changed by hand
            elif what == "focus_to":
                f = self.acc["focuser"]
                if f is None:
                    raise DeviceError("no focuser connected")
                self.say(f"focuser to {int(value)} (from the page)")
                self.move_focuser(int(value))
                self.focus_ref = None
            elif what == "focus_zero":
                f = self.acc["focuser"]
                if f is None:
                    raise DeviceError("no focuser connected")
                pos = f.position()
                update_camera(self.slot, {"foc_zero": pos})
                self.say(f"focuser counter set to 0 here (the focuser's own step {pos})")
            elif what == "filter":
                if self.acc["wheel"] is None:
                    raise DeviceError("no filter wheel connected")
                self.set_filter(value, "from the page")
        finally:
            self.read_accessories()

    # --- autofocus ------------------------------------------------------------
    def check_af_triggers(self):
        snap = COORD.snapshot()
        auto = cfg("running") and self.c("af_auto")
        if self.af_session != snap["session"]:          # a new Start
            self.af_session, self.af_pauses, self.af_temp = snap["session"], snap["long_pauses"], None
            if auto and self.c("af_at_start"):
                self.af_pending = "start of the night"
        if self.af_pauses is None:
            self.af_pauses = snap["long_pauses"]
        if snap["long_pauses"] != self.af_pauses:
            self.af_pauses = snap["long_pauses"]
            if auto and self.c("af_after_flip"):
                self.af_pending = "after the meridian flip"
        with self.lock:
            t = (self.info["focuser"] or {}).get("temp")
        if t is not None:
            if self.af_temp is None:
                self.af_temp = t                          # baseline until the first focus
            elif (auto and not self.af_pending and self.c("af_temp_delta") > 0
                  and abs(t - self.af_temp) >= self.c("af_temp_delta")):
                self.af_pending = f"temperature {t - self.af_temp:+.1f} C since the last focus"

    def af_frame(self, exposure, check):
        """One autofocus frame; None if a dither moved the stars during it."""
        d0 = COORD.snapshot()["dither_count"]
        self.cam.start(exposure)
        t0 = time.monotonic()
        self.set_info(exposing=True, exp_len=exposure, exp_elapsed=0, test=False)
        try:
            while True:
                time.sleep(0.1)
                try:
                    check()
                except AutofocusAbort:
                    self.cam.abort()
                    raise
                if COORD.snapshot()["dither_count"] != d0:
                    self.cam.abort()
                    self.say("autofocus frame disturbed by a dither; taking it again")
                    return None
                status = self.cam.poll()
                if status == "failed":
                    return None
                if status == "done":
                    break
                self.set_info(exp_elapsed=round(time.monotonic() - t0, 1))
            img = self.cam.read()
        finally:
            self.set_info(exposing=False)
        try:
            jpg = make_preview(img, self.cam.bayer)
            stats = frame_stats(img, self.cam.bayer)
            with self.lock:
                self.preview, self.hist = jpg, stats
                self.preview_version += 1
        except Exception:
            pass
        return img

    def do_autofocus(self, reason, manual):
        self.af_req = None
        f = self.acc["focuser"]
        self.stop_now.clear()
        stops0 = COORD.snapshot()["stop_count"]
        self.set_info(af_running=True, af_points=[], af_reason=reason)
        self.say(f"autofocus: {reason}")

        def check():
            if self.retired.is_set() or self.stop_now.is_set():
                raise AutofocusAbort("stopped from the page")
            if not manual and COORD.snapshot()["stop_count"] != stops0:
                raise AutofocusAbort("the ASIAir stopped guiding (the mount may move)")
            if not self.acc["focuser"]:
                raise AutofocusAbort("the focuser went away")

        af_filter = None
        try:
            af_filter = self.af_filter_name()
            if af_filter:
                self.set_filter(af_filter, "for autofocus")
            settings = {"step": self.c("af_step"), "points": self.c("af_points"),
                        "exposure_s": self.c("af_exposure_s"), "backlash": self.c("af_backlash"),
                        "frames": self.c("af_frames")}
            res = autofocus.run_autofocus(
                f, lambda e: self.af_frame(e, check), self.cam.bayer, settings, self.say, check,
                on_point=lambda pts: self.set_info(af_points=[list(x) for x in pts]))
        except (DeviceError, AutofocusAbort) as e:
            res = {"ok": False, "reason": str(e), "aborted": isinstance(e, AutofocusAbort),
                   "points": [], "time": time.time()}
            self.say(f"autofocus failed: {e}")
        finally:
            self.set_info(af_running=False)
        now_t = f.temperature() if self.acc["focuser"] else None
        if res["ok"]:
            offs = parse_offsets(self.c("filter_offsets"))
            self.focus_ref = res["best"] - offs.get((af_filter or self.cur_filter or "").lower(), 0)
            self.af_temp = res["temp"] if res["temp"] is not None else now_t
            self.af_pending = None
        elif res.get("aborted") and not manual:
            self.af_next_try = time.monotonic() + 10     # keep it due; again once guiding is back
        else:
            self.af_pending = None                       # failed (clouds?): wait for the next trigger
            self.af_temp = now_t
        self.set_info(af={k: res.get(k) for k in ("ok", "best", "start", "coarse", "hfr", "how", "warning",
                                                  "temp", "reason")}
                      | {"when": datetime.now().strftime("%H:%M"), "why": reason,
                         "filter": af_filter, "points": [list(x) for x in res.get("points", [])]},
                      af_points=[], af_pending=self.af_pending)

    def cooling_ready(self):
        """Hold subs until the sensor is near the target (once per target)."""
        if self.reached_target or not cfg("wait_for_cooling"):
            return True, ""
        if not (self.cam.cooled and self.c("cooler_on")):
            return True, ""
        if self.cooling_since is None:
            self.cooling_since = time.monotonic()
        with self.lock:
            temp = self.info["temp"]
        target = self.c("target_temp_c")
        if temp is not None and temp <= target + cfg("cooling_tolerance_c"):
            self.reached_target = True
            self.say(f"sensor at {temp} C, target {target} C reached")
            return True, ""
        waited = time.monotonic() - (self.cooling_since or time.monotonic())
        if waited > cfg("cooling_timeout_min") * 60:
            self.reached_target = True
            self.say(f"cooler didn't reach {target} C in {cfg('cooling_timeout_min'):.0f} min "
                     f"(sensor {temp} C); starting anyway")
            return True, ""
        if temp is None:
            return False, "cooling: waiting for the first temperature reading"
        return False, f"cooling: sensor {temp} C, target {target} C ({waited / 60:.0f} min so far)"

    def apply_settings(self):
        cooler = bool(self.c("cooler_on") and cooling_wanted() and self.cam.cooled)
        want = (self.c("gain"), self.c("offset"), self.c("target_temp_c"), cooler,
                bool(self.c("anti_dew")))
        if want != self.applied:
            if self.applied is None or want[2:4] != self.applied[2:4]:
                self.cooling_since = time.monotonic()    # new target or cooler switched
                self.reached_target = False
            self.cam.apply(*want)
            heater = None if self.cam.dew_ctl is None else want[4]
            if self.applied is None or want[:2] != self.applied[:2]:
                self.say(f"gain {want[0]}, offset {want[1]}")
            if self.applied is None or want[2:4] != self.applied[2:4]:
                self.say(f"cooler on, target {want[2]} C" if cooler else
                         "cooler off" + (" (warming up)" if self.applied and self.applied[3] else ""))
            if self.applied is None or want[4] != self.applied[4]:
                self.say("anti-dew heater " + ("not on this camera" if heater is None
                                              else "on" if heater else "off"))
            self.applied = want
            self.set_info(cooler=cooler, anti_dew=heater)

    def expose(self, test=None):
        """One sub. test=seconds: a test shot, taken now whatever the ASIAir does."""
        exp = float(test) if test else float(self.c("exposure_s"))
        gain, offset, label = self.c("gain"), self.c("offset"), self.c("label")
        snap = COORD.snapshot()
        start_dithers, start_stops = snap["dither_count"], snap["stop_count"]
        start_utc = datetime.now(timezone.utc)
        foc_pos = foc_temp = None
        f = self.acc["focuser"]
        if f is not None and self.cam.kind != "photo":
            try:
                foc_pos, foc_temp = f.position(), f.temperature()   # as the sub starts
            except Exception:
                pass
        t0 = time.monotonic()
        self.cam.start(exp)
        self.stop_now.clear()
        self.set_info(exposing=True, exp_len=exp, exp_elapsed=0, test=bool(test))
        self.say(f"test shot {exp:g} s" if test else f"exposing {exp:.0f} s ({snap['source']} window)")
        while True:
            time.sleep(0.25)
            elapsed = time.monotonic() - t0
            self.set_info(exp_elapsed=round(elapsed, 1))
            s = COORD.snapshot()
            reason = None
            if test:
                if self.retired.is_set() or self.stop_now.is_set():
                    reason = "stopped by user"
            elif s["dither_count"] != start_dithers:
                reason = f"dither during exposure ({s['last_reason']})"
            elif s["stop_count"] != start_stops:
                reason = "ASIAir stopped guiding on purpose (mount may move)"
            elif self.retired.is_set():
                reason = "camera slot removed"
            elif self.stop_now.is_set() or not cfg("running") or not self.c("enabled"):
                reason = "stopped by user"
            if reason:
                self.cam.abort()
                if self.cam.kind == "photo":
                    log_photo_frame(label, start_utc, exp, elapsed, f"aborted: {reason}")
                    self.busy_until = time.monotonic() + max(0.0, self.c("busy_s"))
                self.set_info(exposing=False, test=False,
                              aborted=self.info["aborted"] + (0 if test else 1))
                self.say(f"aborted {'test shot' if test else 'sub'} after {elapsed:.0f} s: {reason}")
                return
            status = self.cam.poll()
            if status == "failed":
                self.set_info(exposing=False, test=False)
                self.say("camera reported a failed exposure")
                return
            if status == "done":
                break
        img = self.cam.read()
        if img is None:                         # photo camera: the frame is on its own card
            self.set_info(exposing=False, test=False)
            path = log_photo_frame(label, start_utc, exp, exp, "test" if test else "done")
            self.busy_until = time.monotonic() + max(0.0, self.c("busy_s"))
            if not test:
                self.set_info(saved=self.info["saved"] + 1)
            self.set_info(last_file=f"{path.name}: frame at {start_utc.astimezone().strftime('%H:%M:%S')}")
            self.say(f"photo frame done ({exp:g} s); on the camera's card")
            return
        temp, _ = self.cam.readings()
        if temp is None:
            with self.lock:
                temp = self.info["temp"]
        self.set_info(exposing=False, test=False, temp=temp)
        meta = {"exposure": exp, "gain": gain, "offset": offset, "temp": temp,
                "set_temp": self.c("target_temp_c"), "label": label, "test": bool(test),
                "start_utc": start_utc, "gating": "test shot" if test else snap["source"] or "unknown",
                "filter": self.cur_filter if self.acc["wheel"] is not None else None,
                "focus_pos": foc_pos, "focus_temp": foc_temp, "focus_zero": self.c("foc_zero")}
        path = save_fits(self.cam, img, meta)
        if not test and self.acc["wheel"] is not None:
            self.plan_i += 1
        if test:
            self.set_info(last_file="test/" + path.name)
        else:
            self.set_info(saved=self.info["saved"] + 1, last_file=path.name)
        self.say(f"saved {path.name}")
        try:
            jpg = make_preview(img, self.cam.bayer)
            stats = frame_stats(img, self.cam.bayer)
            with self.lock:
                self.preview, self.hist = jpg, stats
                self.preview_version += 1
        except Exception as e:
            self.say(f"preview failed: {e}")


def log_photo_frame(label, start_utc, planned, actual, result):
    """Photo cameras keep their frames: note each one, to match them up later."""
    import csv
    day = night_date()
    folder = cfg_path("image_dir") / day / safe(cfg("object")) / safe(label)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "frames.csv"
    new = not path.exists()
    with open(path, "a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["start_local", "start_utc", "planned_s", "actual_s", "result"])
        w.writerow([start_utc.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                    start_utc.strftime("%Y-%m-%dT%H:%M:%S"), f"{planned:g}", f"{actual:.1f}", result])
    return path


def stop_night(reason):
    """Stop imaging and switch the coolers off (heaters stay as ticked)."""
    set_running(False)
    set_precool(False)
    for cap in CAPTURES:
        cap.stop_now.set()
    log(reason)


def night_watch():
    """End the night when the ASIAir has stopped guiding for good."""
    while True:
        time.sleep(15)
        limit = cfg("end_of_night_min")
        if not cfg("running") or limit <= 0:
            continue
        gap = COORD.guiding_gap()
        if gap is not None and gap > limit * 60:
            stop_night(f"no guiding for {gap / 60:.0f} min: the ASIAir's night looks over. "
                       f"Stopped; coolers off, anti-dew heaters left as set.")


CAPTURES = []
_captures_lock = threading.Lock()
_turn = {"next": 0}                  # slots make their first claim in order
_turn_cv = threading.Condition()


def ensure_captures():
    """One capture thread per camera slot (slots added on the page start here)."""
    with _captures_lock:
        while len(CAPTURES) < camera_count():
            cap = Capture(len(CAPTURES))
            CAPTURES.append(cap)
            cap.start()


# ---------------------------------------------------------------------------
# Web page and API
# ---------------------------------------------------------------------------
def devices_json():
    """What can be picked in the cards' focuser / wheel / rotator lists."""
    out = {"indi_installed": devices.indi_installed(), "ports": devices.serial_ports(),
           "simulate": bool(POOL.simulate)}
    for kind, _ in ACC_KINDS:
        try:
            zwo = ACC.zwo_listing(kind)
        except Exception:
            zwo = []
        out[kind] = {"zwo": [{"id": i, "name": n, "serial": sn, "used_by": u} for i, n, sn, u in zwo],
                     "indi": list(devices.indi_drivers(kind))}
    return out


def status_json():
    cams = []
    for cap in list(CAPTURES):
        with cap.lock:
            info = dict(cap.info)
            pv = cap.preview_version
        with _cfg_lock:
            conf = dict(CFG["cameras"][cap.slot]) if cap.slot < len(CFG["cameras"]) else {}
        cams.append({"slot": cap.slot, "config": conf, "info": info, "preview_version": pv})
    try:
        img_dir = cfg_path("image_dir")
        free = shutil.disk_usage(img_dir if img_dir.exists() else img_dir.parent).free / 1e9
    except OSError:
        free = None
    with _cfg_lock:
        conf = {k: v for k, v in CFG.items() if k != "cameras"}
    return {
        "time": datetime.now().strftime("%H:%M:%S"),
        "clock": datetime.now().astimezone().strftime("%H:%M %Z (UTC%z)"),
        "running": conf["running"],
        "guider": COORD.snapshot(),
        "events_seen": dict(GUIDER.events_seen),
        "cameras": cams,
        "detected": POOL.listing(),
        "disk_free_gb": None if free is None else round(free, 1),
        "config": conf,
        "log": list(LOG)[-80:],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self.send(200, PAGE, "text/html; charset=utf-8")
        elif path == "/api/status":
            self.send(200, status_json())
        elif path == "/api/devices":
            self.send(200, devices_json())
        elif path.startswith("/hist/") and path.endswith(".json"):
            try:
                cap = CAPTURES[int(path[len("/hist/"):-5])]
            except (ValueError, IndexError):
                return self.send(404, {"error": "no such camera"})
            with cap.lock:
                h = cap.hist
            self.send(200, h) if h else self.send(404, {"error": "no frame yet"})
        elif path.startswith("/preview/") and path.endswith(".jpg"):
            try:
                cap = CAPTURES[int(path[len("/preview/"):-4])]
            except (ValueError, IndexError):
                return self.send(404, {"error": "no such camera"})
            with cap.lock:
                jpg = cap.preview
            self.send(200, jpg, "image/jpeg") if jpg else self.send(404, {"error": "no preview yet"})
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return self.send(400, {"error": "bad JSON"})
        try:
            if self.path == "/api/start":
                COORD.start_session()
                set_running(True)
                log("started from the web page: coolers on, imaging when the ASIAir allows")
            elif self.path == "/api/stop":
                stop_night("stopped from the web page: coolers off")
            elif self.path == "/api/precool":
                on = bool(body.get("on", True))
                set_precool(on)
                log("cool now: coolers on, not imaging yet" if on else "cool now switched off")
            elif self.path == "/api/config":
                changed = update_config(body)
                if changed:
                    log("settings changed: " + ", ".join(f"{k}={v}" for k, v in changed.items()))
            elif self.path == "/api/camera":
                slot = int(body.pop("slot"))
                changed = update_camera(slot, body)
                if changed:
                    log(f"camera slot {slot + 1} settings: " +
                        ", ".join(f"{k}={v}" for k, v in changed.items()))
            elif self.path == "/api/camera/test":
                slot = int(body["slot"])
                if not 0 <= slot < len(CAPTURES):
                    raise ValueError(f"no camera slot {slot + 1}")
                CAPTURES[slot].request_test(body.get("exposure_s", 2))
            elif self.path in ("/api/camera/af", "/api/camera/focus", "/api/camera/filter"):
                slot = int(body["slot"])
                if not 0 <= slot < len(CAPTURES):
                    raise ValueError(f"no camera slot {slot + 1}")
                cap = CAPTURES[slot]
                if self.path == "/api/camera/af":
                    if cap.acc["focuser"] is None:
                        raise ValueError("no focuser connected to this card")
                    if cap.cam is None or cap.cam.kind == "photo":
                        raise ValueError("autofocus needs a connected astro camera")
                    cap.af_req = "asked for on the page"
                elif self.path == "/api/camera/focus":
                    if cap.acc["focuser"] is None:
                        raise ValueError("no focuser connected to this card")
                    if body.get("zero"):
                        cap.manual.append(("focus_zero", None))
                    elif "to_rel" in body:
                        cap.manual.append(("focus_to", cap.c("foc_zero") + int(body["to_rel"])))
                    elif "to" in body:
                        cap.manual.append(("focus_to", int(body["to"])))
                    else:
                        cap.manual.append(("focus_by", int(body["by"])))
                else:
                    if cap.acc["wheel"] is None:
                        raise ValueError("no filter wheel connected to this card")
                    cap.manual.append(("filter", str(body["name"])))
                busy = cap.info["exposing"]
                return self.send(200, {"ok": True, "queued": bool(busy)})
            elif self.path == "/api/camera/remove":
                label = remove_camera_slot(int(body["slot"]))
                log(f"camera slot {label!r} removed from the page")
            elif self.path == "/api/camera/add":
                slot = add_camera_slot("photo" if body.get("kind") == "photo" else "zwo")
                ensure_captures()
                log(f"camera slot {slot + 1} added ({cam_cfg(slot, 'label')})")
            elif self.path == "/api/scan":
                POOL.scan()
            elif self.path == "/api/asiair/select":
                select_asiair(body["name"])
                log(f"now following ASIAir {cfg('asiair_name')!r} at {cfg('asiair_ip')}")
            elif self.path == "/api/asiair/save":
                save_asiair(body["name"], body["ip"], body.get("old_name"))
                log(f"ASIAir list: {body['name']!r} at {body['ip']} saved")
            elif self.path == "/api/asiair/remove":
                remove_asiair(body["name"])
                log(f"ASIAir list: {body['name']!r} removed")
            elif self.path == "/api/asiair/search":
                return self.send(200, {"ok": True, "found": scan_asiairs()})
            else:
                return self.send(404, {"error": "not found"})
        except (ValueError, KeyError, TypeError) as e:
            return self.send(400, {"error": str(e)})
        self.send(200, {"ok": True})


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ASIAirMulticammer</title>
<style>
:root{--bg:#0b0f17;--panel:#141b26;--line:#2a3647;--ink:#e7eef7;--dim:#8da2b8;--ok:#4ade80;
 --warn:#ffcb47;--bad:#f87171;--accent:#5fa8ff;--mono:ui-monospace,SFMono-Regular,Menlo,monospace}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
 font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
header{display:flex;align-items:center;gap:12px;padding:14px 18px;border-bottom:1px solid var(--line);flex-wrap:wrap}
h1{font-size:18px;margin:0;flex:1}
main{max-width:1200px;margin:0 auto;padding:14px;display:grid;gap:14px;grid-template-columns:1fr 1fr}
@media(max-width:860px){main{grid-template-columns:1fr}}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px;min-width:0}
.wide{grid-column:1/-1}
h2{font-size:13px;margin:0 0 10px;color:var(--dim);text-transform:uppercase;letter-spacing:.5px}
.camhead{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:8px}
.camhead b{font-size:17px}.camhead button.rm{margin-left:auto;padding:4px 10px;font-size:12px}.camhead span{font:12px var(--mono);color:var(--dim)}
.big{font-size:20px;font-weight:600}
.row{display:flex;justify-content:space-between;gap:10px;padding:4px 0;border-bottom:1px solid #1d2634}
.row span:first-child{color:var(--dim)}.row span:last-child{text-align:right;overflow-wrap:anywhere}
.pill{font:600 12px var(--mono);padding:5px 10px;border-radius:20px;border:1px solid var(--line)}
.ok{color:var(--ok);border-color:var(--ok)}.warn{color:var(--warn);border-color:var(--warn)}.bad{color:var(--bad);border-color:var(--bad)}
button{border:0;border-radius:9px;padding:10px 18px;font-weight:700;font-size:15px;cursor:pointer}
#start{background:var(--ok);color:#06170c}#stop{background:var(--bad);color:#200606}
button.save{background:var(--accent);color:#06121f;margin-top:10px}
button.save:disabled{background:#223045;color:var(--dim);cursor:default}
button.ghost{background:transparent;color:var(--ink);border:1px solid var(--line);font-weight:600;font-size:14px;padding:8px 14px}
.bar{height:10px;background:#0d131d;border-radius:6px;overflow:hidden;margin-top:8px}
.bar>div{height:100%;background:var(--accent);width:0}
.gate{font:13px var(--mono);margin-top:8px;color:var(--warn);min-height:1.4em}
.msg{font-size:13px;margin-top:6px;padding:8px 10px;border-radius:8px;background:#2a230b;color:var(--warn)}
.msg.err{background:#2a1010;color:var(--bad)}
form{display:grid;grid-template-columns:1fr 1fr;gap:8px 12px;margin-top:12px}
label{font-size:12px;color:var(--dim);display:flex;flex-direction:column;gap:3px}
label.check{flex-direction:row;align-items:center;gap:8px;font-size:13px;color:var(--ink)}
.full{grid-column:1/-1}
details.acc{grid-column:1/-1;border:1px solid var(--line);border-radius:8px;padding:8px 10px}
details.acc summary{cursor:pointer;font-size:13px;color:var(--ink)}
details.acc summary .sm{color:var(--dim);font-size:12px;margin-left:6px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:8px 12px;margin-top:10px}
.accbox{margin-top:8px}.accbox .inl{margin:6px 0}.accbox .inl button{padding:6px 10px;font-size:12px}
canvas.hist{width:100%;height:110px;display:none;background:#0b111b;border-radius:8px;margin-top:6px}
.hrow{display:none;font:12px var(--mono);color:var(--dim);margin-top:4px;justify-content:space-between;gap:8px;flex-wrap:wrap}
.hrow button{padding:2px 8px;font-size:11px}
canvas.afc{width:100%;height:120px;margin-top:6px;display:none;background:#0b111b;border-radius:8px}
.hint{font-size:12px;color:var(--dim);margin-top:8px;line-height:1.45}
input{background:#0d131d;color:var(--ink);border:1px solid var(--line);border-radius:7px;padding:8px;font:14px var(--mono);min-width:0}
input[type=checkbox]{width:18px;height:18px}
table{width:100%;border-collapse:collapse;font-size:13px}
td,th{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line)}
th{color:var(--dim);font-size:12px;text-transform:uppercase;letter-spacing:.4px}
td.sn{font-family:var(--mono);cursor:pointer;color:var(--accent)}
.log{font:12px/1.5 var(--mono);color:var(--dim);max-height:260px;overflow:auto;white-space:pre-wrap}
img.pv{width:100%;border-radius:8px;background:#000;margin-top:10px;display:none}
.note{font-size:12px;color:var(--dim);margin-top:6px}
.toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:var(--ok);color:#06121f;
 padding:10px 16px;border-radius:8px;font-weight:600;opacity:0;transition:.2s;pointer-events:none}
.toast.show{opacity:1}
button.on{background:var(--accent);color:#06121f}
select{width:100%;background:#0b111b;color:var(--ink);border:1px solid var(--line);border-radius:8px;
 padding:9px;font:inherit;margin-top:4px}
.airs td{font-size:13px}.airs td.m{font-family:var(--mono);color:var(--dim)}
.airs button{padding:4px 9px;font-size:12px}
.inl{display:flex;gap:8px;align-items:end;flex-wrap:wrap}.inl label{flex:1;min-width:120px}
</style></head><body>
<header><h1>ASIAirMulticammer</h1>
<span class="pill" id="pAir">ASIAir ...</span><span class="pill" id="pCams">cameras ...</span>
<button id="start">Start</button><button id="cool" class="ghost" title="Cool the cameras now, without imaging">Cool now</button><button id="stop">Stop</button></header>
<main id="main">
<div class="card"><h2>ASIAir</h2>
 <label>Follow this ASIAir<select id="airSel"></select></label>
 <table class="airs" id="airs" style="margin-top:10px"></table>
 <div class="inl" style="margin-top:10px">
  <label>Name<input id="airName" placeholder="RASA"></label>
  <label>IP address<input id="airIp" placeholder="192.168.1.50"></label>
  <button class="ghost" id="airSave">Add</button></div>
 <div class="note">Multicammer learns each ASIAir's hardware address the first time it connects. If the WiFi
  gives it a new IP later, it searches the network and finds it again by itself.</div>
 <div style="margin-top:10px"><button class="ghost" id="airSearch">Search the network</button></div>
 <table class="airs" id="found" style="margin-top:8px"></table></div>
<div class="card"><h2>Guider and timing</h2>
 <div class="big" id="state">...</div>
 <div class="row"><span>Guider state</span><span id="gstate"></span></div>
 <div class="row"><span>Since last dither</span><span id="since"></span></div>
 <div class="row"><span>Window</span><span id="win"></span></div>
 <div class="row"><span>Dither signal</span><span id="src"></span></div>
 <div class="row"><span>End of night</span><span id="eon"></span></div>
 <div class="row"><span>Disk free</span><span id="disk"></span></div>
 <div class="row"><span>Pi clock</span><span id="clock"></span></div>
<h2 style="margin-top:18px">Shared settings</h2>
<form id="gf">
 <label>Object<input name="object"></label>
 <label>ASIAir exposure (s)<input name="master_exposure_s" type="number" step="1"></label>
 <label>ASIAir dithers every N frames<input name="master_dither_every" type="number"></label>
 <label>Settle wait, lock mode (s)<input name="settle_wait_s" type="number" step="1"></label>
 <label>Night is over after no guiding for (min, 0 = never)<input name="end_of_night_min" type="number" step="1"></label>
</form>
<button class="save" id="gsave" disabled>Update shared settings</button>
<div class="note" id="room"></div></div>
<div id="cams" style="display:contents"></div>
<div class="card wide"><h2>Connected cameras</h2>
 <table id="det"></table>
 <div class="note">Click a serial to copy it, then paste it into a camera's "Which camera" to pin that camera to it.
 Identical cameras: plug them in one at a time the first time, to see which serial is on which scope.</div>
 <div style="display:flex;gap:8px;margin-top:10px">
  <button class="ghost" id="scan">Rescan</button><button class="ghost" id="add">Add a camera slot</button><button class="ghost" id="addp">Add a photo camera</button></div></div>
<datalist id="ports"></datalist>
<div class="card wide"><h2>Log</h2><div class="log" id="log"></div></div>
</main>
<div class="toast" id="toast"></div>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let built="",gFilled=false,gDirty=false,DEVS=null;const camDirty={},camFilled={},pvSeen={},selKey={};
function toast(m){const t=$("#toast");t.textContent=m;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),1800)}
function pill(el,cls,txt){el.className="pill "+cls;el.textContent=txt}
function fmt(s){if(s==null)return"-";s=Math.round(s);return s<0?"-":(s>=60?Math.floor(s/60)+"m "+(s%60)+"s":s+"s")}
async function post(p,b){const r=await fetch(p,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b||{})});
 const j=await r.json().catch(()=>({}));if(!r.ok){toast(j.error||"failed");return false}tick();return j||true}
$("#start").onclick=()=>post("/api/start");$("#stop").onclick=()=>post("/api/stop");
let precool=false,airsKey="",editing=null;
$("#cool").onclick=()=>post("/api/precool",{on:!precool});
$("#airSel").onchange=async e=>{const n=e.target.value;
 if(lastRunning&&!confirm("Imaging is running. Switch to ASIAir "+n+"?")){airsKey="";return}
 if(await post("/api/asiair/select",{name:n}))toast("Following "+n)};
$("#airSave").onclick=async()=>{const b={name:$("#airName").value,ip:$("#airIp").value};if(editing)b.old_name=editing;
 if(await post("/api/asiair/save",b)){toast(editing?"Saved":"Added");editing=null;$("#airName").value=$("#airIp").value="";$("#airSave").textContent="Add";airsKey=""}};
$("#airSearch").onclick=async()=>{const bt=$("#airSearch");bt.disabled=true;bt.textContent="Searching (a few seconds)...";
 try{const r=await (await fetch("/api/asiair/search",{method:"POST",body:"{}"})).json();
  $("#found").innerHTML=r.found&&r.found.length?"<tr><th>Found at</th><th>In your list as</th><th>Guider</th><th></th></tr>"+
   r.found.map(f=>`<tr><td class="m">${esc(f.ip)}</td><td>${esc(f.name||"not in list")}</td><td>${esc(f.state||"?")}${f.guide_cam?" · "+esc(f.guide_cam):""}</td>
    <td>${f.name?"":`<button class="ghost" data-ip="${esc(f.ip)}">Add</button>`}</td></tr>`).join(""):'<tr><td>No ASIAir found. Is it switched on and on this WiFi?</td></tr>';
  document.querySelectorAll("#found button").forEach(b=>b.onclick=()=>{editing=null;$("#airIp").value=b.dataset.ip;$("#airName").focus();$("#airSave").textContent="Add"});
  airsKey="";tick()}finally{bt.disabled=false;bt.textContent="Search the network"}};
let lastRunning=false;
function renderAirs(cf,g){const key=JSON.stringify([cf.asiairs,cf.asiair_name]);if(key===airsKey||document.activeElement===$("#airSel"))return;airsKey=key;
 $("#airSel").innerHTML=cf.asiairs.map(a=>`<option value="${esc(a.name)}"${a.name===cf.asiair_name?" selected":""}>${esc(a.name)} - ${esc(a.ip)}</option>`).join("");
 $("#airs").innerHTML="<tr><th>Name</th><th>IP</th><th>Hardware address</th><th></th></tr>"+cf.asiairs.map(a=>`<tr><td>${esc(a.name)}${a.name===cf.asiair_name?" ✓":""}</td>
  <td class="m">${esc(a.ip)}</td><td class="m">${esc(a.mac||"learned on first connect")}</td>
  <td style="white-space:nowrap"><button class="ghost" data-e="${esc(a.name)}">Edit</button> <button class="ghost" data-r="${esc(a.name)}">Remove</button></td></tr>`).join("");
 document.querySelectorAll("#airs button[data-e]").forEach(b=>b.onclick=()=>{const a=cf.asiairs.find(x=>x.name===b.dataset.e);
  editing=a.name;$("#airName").value=a.name;$("#airIp").value=a.ip;$("#airSave").textContent="Save";$("#airName").focus()});
 document.querySelectorAll("#airs button[data-r]").forEach(b=>b.onclick=async()=>{if(confirm("Remove "+b.dataset.r+" from the list?")&&await post("/api/asiair/remove",{name:b.dataset.r})){airsKey="";toast("Removed")}})}
document.querySelectorAll("#gf input").forEach(i=>i.oninput=()=>{gDirty=true;$("#gsave").disabled=false});
$("#gsave").onclick=async()=>{const b={};new FormData($("#gf")).forEach((v,k)=>b[k]=v);
 if(await post("/api/config",b)){gDirty=false;gFilled=false;$("#gsave").disabled=true;toast("Shared settings updated")}};
$("#scan").onclick=()=>post("/api/scan").then(()=>{loadDevs();toast("Rescanned")});
$("#add").onclick=()=>post("/api/camera/add").then(()=>toast("Camera slot added"));
$("#addp").onclick=()=>post("/api/camera/add",{kind:"photo"}).then(()=>toast("Photo camera added"));
async function loadDevs(){try{DEVS=await (await fetch("/api/devices")).json()}catch(e){return}
 $("#ports").innerHTML=DEVS.ports.map(p=>`<option value="${esc(p)}">`).join("");
 document.querySelectorAll("select[data-kind]").forEach(fillDevSel)}
const KNAME={focuser:"ZWO EAF",wheel:"ZWO EFW",rotator:"ZWO CAA"};
function fillDevSel(sel){if(!DEVS)return;const kind=sel.dataset.kind,cur=sel.value,d=DEVS[kind];
 let h=`<option value="none">None</option><option value="zwo">${KNAME[kind]} (USB)${d.zwo.length?" · "+d.zwo.length+" found":""}</option>`;
 if(DEVS.simulate)h+=`<option value="sim">Simulator (for testing)</option>`;
 if(d.indi.length)h+=`<optgroup label="Other brands (INDI)">`+d.indi.map(n=>`<option value="indi:${esc(n)}">${esc(n)}</option>`).join("")+`</optgroup>`;
 else if(!DEVS.indi_installed)h+=`<option disabled>Other brands: install INDI (see README)</option>`;
 sel.innerHTML=h;setSel(sel,cur||"none");showDev(sel)}
function setSel(sel,v){if(v==null)return;if(![...sel.options].some(o=>o.value===String(v))){const o=document.createElement("option");o.value=o.textContent=v;sel.appendChild(o)}sel.value=String(v)}
function showDev(sel){const card=sel.closest(".card"),p=sel.name.split("_")[0],v=sel.value;
 card.querySelectorAll(".zw-"+p).forEach(e=>e.style.display=v==="zwo"?"":"none");
 card.querySelectorAll(".in-"+p).forEach(e=>e.style.display=v.startsWith("indi:")?"":"none")}
const WIRING={Fujifilm:"Fujifilm X-T5 and most X / GFX bodies: 2.5 mm remote socket (as for the RR-100). Use a 2.5 mm stereo plug: tip = shutter, ring = focus, sleeve = ground (check with a multimeter). Set the shutter dial to B.",
 Canon:"Canon: 2.5 mm E3 socket (tip = shutter, ring = focus, sleeve = ground) or the 3-pin N3 socket via an N3 cable. Set the camera to Bulb.",
 Nikon:"Nikon: MC-DC2 socket or the 10-pin socket, through a cut-off cable for that socket (shutter, focus and ground wires). Set the camera to Bulb.",
 Sony:"Sony: only bodies with a wired-release socket that just shorts contacts work; many newer ones need USB or Bluetooth instead.",
 Other:"Any camera whose wired remote just shorts the focus and shutter contacts to ground. Set the camera to Bulb."};

function camCard(i,kind){if(kind==="photo")return photoCard(i);return `<div class="card" id="cam${i}">
 <div class="camhead"><b class="lab"></b><span class="model"></span><button class="ghost rm" title="Remove this camera slot">Remove</button></div>
 <div class="big st">...</div><div class="bar"><div class="prog"></div></div>
 <div class="gate"></div><div class="msgs"></div>
 <div class="row"><span>Temp / cooler power</span><span class="temp"></span></div>
 <div class="row"><span>Cooler</span><span class="cool"></span></div>
 <div class="row"><span>Anti-dew heater</span><span class="dew"></span></div>
 <div class="row"><span>Saved / aborted</span><span class="counts"></span></div>
 <div class="row"><span>Last file</span><span class="last" style="font:12px var(--mono)"></span></div>
 <div class="accbox">
  <div class="row foc-row"><span>Focuser</span><span class="foc"></span></div>
  <div class="note afinfo"></div>
  <div class="inl foc-ctl"><button class="ghost afbtn">Run autofocus now</button>
   <input class="fby" type="number" value="100" style="width:90px"><button class="ghost fminus">− steps</button><button class="ghost fplus">+ steps</button></div>
  <div class="inl foc-ctl"><button class="ghost fzero" title="Call the focuser's current position 0 from now on">Set zero here</button>
   <input class="fto" type="number" placeholder="0" style="width:90px"><button class="ghost fgoto">Go to</button></div>
  <canvas class="afc" width="560" height="130"></canvas>
  <div class="row fw-row"><span>Filter</span><span class="fw"></span></div>
  <div class="inl fw-ctl"><select class="fsel" style="width:auto;margin:0"></select><button class="ghost fgo">Move to this filter</button></div>
  <div class="row rot-row"><span>Rotator</span><span class="rot"></span></div>
 </div>
 <img class="pv" alt="no frame yet">
 <canvas class="hist" width="560" height="110"></canvas>
 <div class="hrow"><span class="hstat"></span><button class="ghost hz" type="button">Zoom</button></div>
 <form>
  <label>Label (folder and file names)<input name="label"></label>
  <label>Which camera (serial, model or empty)<input name="match"></label>
  <label>Exposure (s)<input name="exposure_s" type="number" step="1"></label>
  <label>Gain<input name="gain" type="number"></label>
  <label>Offset<input name="offset" type="number"></label>
  <label>Cooler target (C)<input name="target_temp_c" type="number" step="1"></label>
  <label class="check"><input name="cooler_on" type="checkbox"> Use the cooler (runs after Start or Cool now)</label>
  <label class="check"><input name="anti_dew" type="checkbox"> Anti-dew heater (stays on, also after Stop)</label>
  <label class="check"><input name="enabled" type="checkbox"> Use this camera</label>
  <details class="acc"><summary>Focuser and autofocus<span class="sm s-foc"></span></summary><div class="grid2">
   <label>Focuser<select name="foc_dev" data-kind="focuser"><option value="none">None</option></select></label>
   <label class="zw-foc">ZWO serial (empty = any free one)<input name="foc_which"></label>
   <label class="in-foc">Serial port (empty if USB-only)<input name="foc_port" list="ports"></label>
   <label class="check full"><input name="af_auto" type="checkbox"> Autofocus by itself, while imaging:</label>
   <label class="check"><input name="af_at_start" type="checkbox"> at Start</label>
   <label class="check"><input name="af_after_flip" type="checkbox"> after the meridian flip</label>
   <label>after a temperature change of (C, 0 = never)<input name="af_temp_delta" type="number" step="0.5"></label>
   <label>Step between points (focuser steps)<input name="af_step" type="number"></label>
   <label>Points (odd)<input name="af_points" type="number"></label>
   <label>Exposure per frame (s)<input name="af_exposure_s" type="number" step="any"></label>
   <label>Frames per point (median; 2-3 in wind)<input name="af_frames" type="number" min="1" max="5"></label>
   <label>Backlash compensation (steps, 0 = off)<input name="af_backlash" type="number"></label>
  </div></details>
  <details class="acc"><summary>Filter wheel<span class="sm s-fw"></span></summary><div class="grid2">
   <label>Filter wheel<select name="fw_dev" data-kind="wheel"><option value="none">None</option></select></label>
   <label class="zw-fw">ZWO serial (empty = any free one)<input name="fw_which"></label>
   <label class="in-fw">Serial port (empty if USB-only)<input name="fw_port" list="ports"></label>
   <label class="full">Filter names, slot 1 first (INDI wheels supply their own)<input name="filter_names"></label>
   <label class="full">Filter plan: subs per filter, then repeat (empty = stay put)<input name="filter_plan" placeholder="L:4, R:2, G:2, B:2"></label>
   <label>Focus offsets, steps from the autofocus filter<input name="filter_offsets" placeholder="R:15, G:10, B:25"></label>
   <label>Autofocus with filter (empty = first in plan)<input name="af_filter"></label>
  </div></details>
  <details class="acc"><summary>Rotator<span class="sm s-rot"></span></summary><div class="grid2">
   <label>Rotator<select name="rot_dev" data-kind="rotator"><option value="none">None</option></select></label>
   <label class="zw-rot">ZWO serial (empty = any free one)<input name="rot_which"></label>
   <label class="in-rot">Serial port (empty if USB-only)<input name="rot_port" list="ports"></label>
   <label>Angle, degrees (empty = leave it)<input name="rot_angle"></label>
  </div></details>
 </form>
 <button class="save" disabled>Update camera</button>
 <div class="inl" style="margin-top:12px">
  <label>Test shot (s)<input class="texp" type="number" step="any" min="0.001" value="2"></label>
  <button class="ghost tbtn" title="Take one frame now, whatever the ASIAir is doing">Take test shot</button></div>
 <div class="note">Saved in a <b>test</b> folder next to this camera's frames, with the current gain and offset,
  so it checks the folders and files without mixing into your lights.</div>
 <div class="note fit"></div></div>`}

function photoCard(i){return `<div class="card" id="cam${i}" data-kind="photo">
 <div class="camhead"><b class="lab"></b><span class="model"></span><button class="ghost rm" title="Remove this photo camera">Remove</button></div>
 <div class="big st">...</div><div class="bar"><div class="prog"></div></div>
 <div class="gate"></div><div class="msgs"></div>
 <div class="row"><span>Frames done / cut short</span><span class="counts"></span></div>
 <div class="row"><span>Last frame</span><span class="last" style="font:12px var(--mono)"></span></div>
 <form>
  <label>Label (folder name)<input name="label"></label>
  <label>Camera brand<select name="brand"><option>Fujifilm</option><option>Canon</option><option>Nikon</option><option>Sony</option><option>Other</option></select></label>
  <label>Exposure in Bulb (s)<input name="exposure_s" type="number" step="1"></label>
  <label>Camera needs to write a frame (s)<input name="busy_s" type="number" step="0.5"></label>
  <label>Shutter line: GPIO number<input name="shutter_pin" type="number"></label>
  <label>Focus line: GPIO number (-1 = not wired)<input name="focus_pin" type="number"></label>
  <label class="check"><input name="enabled" type="checkbox"> Use this camera</label>
 </form>
 <button class="save" disabled>Update camera</button>
 <div class="inl" style="margin-top:12px">
  <label>Test shot (s)<input class="texp" type="number" step="any" min="0.1" value="2"></label>
  <button class="ghost tbtn" title="Fire the camera now">Fire test shot</button></div>
 <div class="hint wiring"></div>
 <div class="note">The frames stay on the camera's card. Multicammer notes each one in <b>frames.csv</b> in this
  camera's folder (start time, length, and whether a dither cut it short), so set the camera's clock.
  Turn off the camera's long-exposure noise reduction, or set the write time to cover it.</div>
 <div class="note fit"></div></div>`}

const HZ={},HD={};
const HCOL={R:"#f87171",G:"#4ade80",B:"#60a5fa",L:"#cbd5e1"};
async function loadHist(i){try{const r=await fetch(`/hist/${i}.json`);if(!r.ok)return;HD[i]=await r.json();drawHist(i)}catch(e){}}
function drawHist(i){const card=$("#cam"+i),h=HD[i];if(!card||!h)return;const cv=card.querySelector("canvas.hist"),row=card.querySelector(".hrow");
 cv.style.display="block";row.style.display="flex";const zoom=!!HZ[i],data=zoom?h.zoom:h.full,top=zoom?h.zoom_max:65536;
 card.querySelector(".hz").textContent=zoom?"Full range":"Zoom";
 const W=cv.width,H=cv.height,c=cv.getContext("2d");c.clearRect(0,0,W,H);
 let mx=1;data.forEach(d=>d.forEach(v=>{if(v>mx)mx=v}));const L=Math.log10(mx+1);
 c.strokeStyle="#33435c";c.beginPath();c.moveTo(0,H-14);c.lineTo(W,H-14);c.stroke();
 h.channels.forEach((ch,k)=>{c.strokeStyle=HCOL[ch]||"#cbd5e1";c.globalAlpha=0.9;c.beginPath();
  data[k].forEach((v,b)=>{const x=b/255*(W-1),y=H-14-(Math.log10(v+1)/L)*(H-24);b?c.lineTo(x,y):c.moveTo(x,y)});c.stroke()});
 c.globalAlpha=1;c.fillStyle="#8b9bb4";c.font="11px sans-serif";c.fillText("0",2,H-2);
 const t=top>=65536?"65535":String(top);c.fillText(t+" ADU",W-c.measureText(t+" ADU").width-2,H-2);
 const med=Object.entries(h.median).map(([k,v])=>(h.channels.length>1?k+" ":"")+v).join(" · ");
 card.querySelector(".hstat").textContent=`median ${med} · mean ${h.mean} · max ${h.max}`+(h.saturated_pct>0?` · ${h.saturated_pct}% saturated`:"")}

function drawAF(cv,pts,best){if(!pts||pts.length<2){cv.style.display="none";return}cv.style.display="block";
 const W=cv.width,H=cv.height,c=cv.getContext("2d"),ok=pts.filter(p=>p[1]!=null);c.clearRect(0,0,W,H);if(ok.length<2)return;
 const xs=ok.map(p=>p[0]),ys=ok.map(p=>p[1]),x0=Math.min(...xs),x1=Math.max(...xs),y1=Math.max(...ys)*1.1;
 const X=x=>14+(x-x0)/((x1-x0)||1)*(W-28),Y=y=>H-14-(y/y1)*(H-28);
 c.strokeStyle="#33435c";c.beginPath();c.moveTo(14,H-14);c.lineTo(W-14,H-14);c.stroke();
 if(best!=null){c.strokeStyle="#4ade80";c.setLineDash([4,4]);c.beginPath();c.moveTo(X(best),8);c.lineTo(X(best),H-14);c.stroke();c.setLineDash([])}
 ok.forEach(p=>{c.fillStyle=p[3]===1?"#fbbf24":"#60a5fa";c.beginPath();c.arc(X(p[0]),Y(p[1]),p[3]===1?3:3.5,0,7);c.fill()});
 c.fillStyle="#60a5fa";c.fillText("coarse",W-120,14);c.fillStyle="#fbbf24";c.fillText("fine",W-70,14);
 c.fillStyle="#8b9bb4";c.font="11px sans-serif";c.fillText("HFR",16,14);c.fillText(x0+" – "+x1,W-120,H-2)}

function build(kinds){$("#cams").innerHTML=kinds.map((k,i)=>camCard(i,k)).join("");
 for(let i=0;i<kinds.length;i++){const card=$("#cam"+i);camDirty[i]=false;camFilled[i]=false;pvSeen[i]=-1;selKey[i]="";
  const upd=card.querySelector("button.save");
  card.querySelectorAll("select[data-kind]").forEach(sel=>{fillDevSel(sel);sel.addEventListener("change",()=>showDev(sel))});
  const q=s=>card.querySelector(s);
  if(q(".hz"))q(".hz").onclick=()=>{HZ[i]=!HZ[i];drawHist(i)};
  if(q(".afbtn")){
   q(".afbtn").onclick=async()=>{if(await post("/api/camera/af",{slot:i}))toast("Autofocus starts between subs")};
   const by=sgn=>async()=>{const n=parseInt(q(".fby").value)||0;const r=await post("/api/camera/focus",{slot:i,by:sgn*n});if(r)toast(r.queued?"Moves after the current sub":"Focuser moving")};
   q(".fminus").onclick=by(-1);q(".fplus").onclick=by(1);
   q(".fzero").onclick=async()=>{if(confirm("Call the focuser's current position 0 from now on?\n(The focuser itself doesn't move.)")&&await post("/api/camera/focus",{slot:i,zero:true})){camFilled[i]=false;toast("Focuser counter set to 0")}};
   q(".fgoto").onclick=async()=>{const v=q(".fto").value;if(v===""){toast("Enter a position (0 = your zero)");return}
    const r=await post("/api/camera/focus",{slot:i,to_rel:parseInt(v)});if(r)toast(r.queued?"Moves after the current sub":"Focuser moving")};
   q(".fgo").onclick=async()=>{const r=await post("/api/camera/filter",{slot:i,name:q(".fsel").value});if(r)toast(r.queued?"Moves after the current sub":"Filter wheel moving")}}
  card.querySelector(".tbtn").onclick=async()=>{const sec=parseFloat(card.querySelector(".texp").value);
   if(await post("/api/camera/test",{slot:i,exposure_s:sec}))toast("Test shot started")};
  card.querySelector("button.rm").onclick=async()=>{const lab=card.querySelector(".lab").textContent;
   if(confirm(`Remove camera slot "${lab}"?\n\nIts settings are deleted. If a camera is connected to it, Multicammer lets it go and switches its cooler off.`)
      &&await post("/api/camera/remove",{slot:i}))toast("Camera slot removed")};
  card.querySelectorAll("form input, form select").forEach(x=>{x.oninput=x.onchange=()=>{camDirty[i]=true;upd.disabled=false}});
  card.querySelector("button.save").onclick=async()=>{const b={slot:i};
   card.querySelectorAll("form input, form select").forEach(x=>b[x.name]=x.type==="checkbox"?x.checked:x.value);
   if(await post("/api/camera",b)){camDirty[i]=false;camFilled[i]=false;upd.disabled=true;toast("Camera updated")}}}
 built=kinds.join(",")}

async function tick(){let d;try{d=await (await fetch("/api/status")).json()}catch(e){pill($("#pAir"),"bad","Pi unreachable");return}
 const g=d.guider,cf=d.config;
 pill($("#pAir"),g.connected?(g.app_state==="Guiding"?"ok":"warn"):"bad",(cf.asiair_name||"ASIAir")+": "+(g.connected?(g.app_state||"?"):"not connected"));
 lastRunning=d.running;precool=cf.precool;renderAirs(cf,g);
 const cb=$("#cool");cb.className=precool&&!d.running?"on":"ghost";cb.textContent=precool&&!d.running?"Cooling only (click to stop)":"Cool now";
 const lim=cf.end_of_night_min;
 $("#eon").textContent=!d.running?"-":lim<=0?"off":!g.guided_since_start?"waiting for the ASIAir to guide":
  g.no_guiding_s>0?`no guiding for ${fmt(g.no_guiding_s)}; stops at ${lim} min`:`after ${lim} min without guiding`;
 const found=d.cameras.filter(c=>c.info.camera).length;
 pill($("#pCams"),found===d.cameras.length?"ok":(found?"warn":"bad"),`cameras: ${found} of ${d.cameras.length}`);
 $("#state").textContent=d.running?"Running":(cf.precool?"Cooling only":"Stopped");
 $("#gstate").textContent=g.app_state||"-";$("#since").textContent=fmt(g.since_dither_s);
 $("#win").textContent=g.opens_in_s>0?"opens in "+fmt(g.opens_in_s):(g.closes_in_s>0?"open, closes in "+fmt(g.closes_in_s):"closed");
 $("#src").textContent=g.events_known?"ZWO settle events":"lock jumps + "+cf.settle_wait_s+" s wait";
 $("#disk").textContent=d.disk_free_gb==null?"-":d.disk_free_gb+" GB";
 $("#clock").textContent=d.clock||"-";
 if(!gFilled&&!gDirty){document.querySelectorAll("#gf input").forEach(i=>i.value=cf[i.name]??"");gFilled=true}
 const room=cf.master_dither_every*(cf.master_exposure_s+1.5)-(g.events_known?0:cf.settle_wait_s-cf.min_settle_s)-cf.margin_s;
 $("#room").textContent=`Each dither window has about ${Math.floor(room)} s for subs with these settings.`;
 const kinds=d.cameras.map(c=>c.config.kind||"zwo");if(built!==kinds.join(","))build(kinds);
 d.cameras.forEach((c,i)=>{const card=$("#cam"+i),inf=c.info,k=c.config,photo=k.kind==="photo";
  const q=s=>card.querySelector(s),T=(s,t)=>{const e=q(s);if(e)e.textContent=t},show=(s,on)=>{const e=q(s);if(e)e.style.display=on?"":"none"};
  T(".lab",k.label);
  show(".rm",d.cameras.length>1);
  T(".model",inf.camera?(photo?inf.camera:`${inf.camera} · serial ${inf.serial||"unknown"}`):(photo?"trigger not ready":"no camera"));
  const what=inf.test?"Test shot":(photo?"Bulb":"Exposing");
  T(".st",inf.af_running?(()=>{const f=inf.af_points.filter(p=>p[3]===1).length;return f||inf.af_points.length>=k.af_points?`Autofocus, fine pass ${f+1}`:`Autofocus, coarse ${inf.af_points.length+1} of ${k.af_points}`})():inf.exposing&&inf.test?`${what} ${Math.round(inf.exp_elapsed)} / ${inf.exp_len} s`:!d.running?(cf.precool&&!photo?"Cooling only":"Stopped"):inf.exposing?`${what} ${Math.round(inf.exp_elapsed)} / ${inf.exp_len} s`:"Waiting");
  q(".prog").style.width=inf.exposing?(100*inf.exp_elapsed/inf.exp_len)+"%":"0";
  T(".gate",(d.running||inf.af_running)&&!inf.exposing?(inf.gate||""):"");
  const errs=Object.entries(inf.acc_errors||{}).map(([kk,v])=>`<div class="msg err">${esc(kk)}: ${esc(v)}</div>`).join("");
  q(".msgs").innerHTML=(inf.error?`<div class="msg err">${esc(inf.error)}</div>`:"")+(inf.warning?`<div class="msg">${esc(inf.warning)}</div>`:"")+errs;
  T(".temp",(inf.temp==null?"-":inf.temp+" C")+" / "+(inf.cooler_power==null?"-":inf.cooler_power+"%"));
  T(".cool",!inf.camera?"-":inf.cooler?"on, target "+k.target_temp_c+" C":(k.cooler_on?"off until Start or Cool now":"off (not used)"));
  T(".dew",!inf.camera||inf.anti_dew===undefined?"-":inf.anti_dew===null?"not on this camera":inf.anti_dew?"on":"off");
  T(".counts",inf.saved+" / "+inf.aborted);
  T(".last",inf.last_file||"-");
  if(!photo){
   const fo=inf.focuser,hasF=k.foc_dev&&k.foc_dev!=="none";
   show(".foc-row",hasF);show(".foc-ctl",!!fo);
   const z=k.foc_zero||0,R=v=>{const r=v-z;return (r>0?"+":"")+r};
   T(".foc",fo?`${R(fo.pos)} (${fo.name} step ${fo.pos})${fo.moving?" moving":""} · ${fo.temp==null?"no temperature sensor":fo.temp+" C"}`:"connecting...");
   const af=inf.af;
   T(".afinfo",!hasF?"":inf.af_running?`autofocus running (${inf.af_reason||""})`:
     (af?`last autofocus ${af.when}, ${af.why}: `+(af.ok?`best ${R(af.best)} (was ${R(af.start)}), HFR ${af.hfr} px, ${af.how}`+(af.warning?` · ${af.warning}`:"")+(af.filter?`, filter ${af.filter}`:""):`failed: ${af.reason}`):"")+
     (inf.af_pending?` · due: ${inf.af_pending}`:""));
   const pts=(inf.af_running?inf.af_points:(af&&af.points)||[]).map(p=>[p[0]-z,p[1],p[2],p[3]]);
   drawAF(q("canvas.afc"),pts,inf.af_running?null:(af&&af.ok?af.best-z:null));
   const w=inf.wheel,hasW=k.fw_dev&&k.fw_dev!=="none";
   show(".fw-row",hasW);show(".fw-ctl",!!w);
   T(".fw",w?`${w.filter||"moving"}${w.slot?` (slot ${w.slot} of ${w.slots})`:""}`+(inf.next_filter&&d.running?` · next sub: ${inf.next_filter}`:""):"connecting...");
   if(w){const key=w.names.join("|");if(selKey[i]!==key){selKey[i]=key;q(".fsel").innerHTML=w.names.map(n=>`<option>${esc(n)}</option>`).join("")}}
   const r=inf.rotator,hasR=k.rot_dev&&k.rot_dev!=="none";
   show(".rot-row",hasR);T(".rot",r?`${r.angle} degrees${r.moving?" (turning)":""} · ${r.name}`:"connecting...");
   T(".s-foc",fo?`· ${fo.name}`:"");T(".s-fw",w?`· ${w.name}`:"");T(".s-rot",r?`· ${r.name}`:"");
  } else T(".wiring",WIRING[k.brand]||WIRING.Other);
  if(!camFilled[i]&&!camDirty[i]){card.querySelectorAll("form input, form select").forEach(x=>{if(x.type==="checkbox")x.checked=!!k[x.name];else if(x.tagName==="SELECT")setSel(x,k[x.name]);else x.value=k[x.name]??""});
   card.querySelectorAll("select[data-kind]").forEach(showDev);camFilled[i]=true}
  const per=Math.floor(room/(k.exposure_s+1+(photo?k.busy_s:0)));
  T(".fit",k.exposure_s>room?`Exposure ${k.exposure_s} s won't fit: max about ${Math.floor(room)} s.`:`Fits ${per} ${photo?"frame":"sub"}${per===1?"":"s"} per dither window.`);
  const im=q("img.pv");
  if(im&&c.preview_version!==pvSeen[i]){pvSeen[i]=c.preview_version;if(c.preview_version>0){im.src=`/preview/${i}.jpg?v=${c.preview_version}`;im.style.display="block";loadHist(i)}}});
 $("#det").innerHTML="<tr><th>ZWO id</th><th>Model</th><th>Serial</th><th>Used by</th></tr>"+
  (d.detected.length?d.detected.map(x=>`<tr><td>${x.index}</td><td>${esc(x.name)}</td><td class="sn" data-sn="${esc(x.serial||"")}">${esc(x.serial||"unknown")}</td><td>${esc(x.slot||"free")}</td></tr>`).join(""):'<tr><td colspan="4">none found</td></tr>');
 document.querySelectorAll("td.sn").forEach(td=>td.onclick=()=>{if(td.dataset.sn){navigator.clipboard?.writeText(td.dataset.sn);toast("Serial copied")}});
 $("#log").textContent=d.log.slice().reverse().join("\n")}
loadDevs().then(tick);setInterval(tick,1000);
</script></body></html>"""


# ---------------------------------------------------------------------------
def main():
    global CONFIG_PATH, POOL, ACC, SIM_GPIO
    ap = argparse.ArgumentParser(description="Extra cameras that follow the ASIAir's dithers")
    ap.add_argument("--simulate-camera", nargs="?", type=int, const=2, default=0, metavar="N",
                    help="no hardware: N simulated cameras of the same model (default 2)")
    ap.add_argument("--asiair", help="ASIAir IP (saved to config)")
    ap.add_argument("--port", type=int, help="web page port (default 8080)")
    ap.add_argument("--config", help="settings file to use instead of config.json "
                                     "(e.g. test_config.json for the simulator test)")
    ap.add_argument("--list-cameras", action="store_true",
                    help="print the connected cameras with their serial numbers, then exit")
    args = ap.parse_args()
    if args.config:
        p = Path(args.config).expanduser()
        CONFIG_PATH = p if p.is_absolute() else Path.cwd() / p
        with _cfg_lock:
            CFG.clear()
            CFG.update(load_config())
        log(f"using settings from {CONFIG_PATH}")
    if args.asiair:
        save_asiair(cfg("asiair_name"), args.asiair, cfg("asiair_name"))

    # Testing hook: MULTICAMMER_SIM_SERIALS="a,b" sets the simulated cameras' serials
    # in USB order, e.g. to check that pinned slots survive a changed order.
    sims = os.environ.get("MULTICAMMER_SIM_SERIALS")
    sim_serials = [x.strip() for x in sims.split(",")] if sims and args.simulate_camera else None
    if sim_serials:
        args.simulate_camera = len(sim_serials)
    POOL = CameraPool(args.simulate_camera, sim_serials)
    ACC = devices.AccessoryPool(lib_dir=cfg_path("sdk_lib").parent)
    import atexit
    import signal
    atexit.register(devices.close_all)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    SIM_GPIO = bool(args.simulate_camera) or os.environ.get("MULTICAMMER_SIM_GPIO") == "1"
    found = POOL.scan()
    if args.list_cameras:
        if not found:
            print("No ZWO cameras found.")
        for x in found:
            print(f"USB #{x['index']}: {x['name']}  serial {x['serial'] or 'unknown'}")
        return
    log(f"{len(found)} camera(s) connected: " +
        "; ".join(f"{x['name']} serial {x['serial'] or '?'}" for x in found))

    with _cfg_lock:
        save_config_locked()          # also writes the migrated camera list, if any
    cfg_path("image_dir").mkdir(parents=True, exist_ok=True)

    GUIDER.start()
    ensure_captures()
    threading.Thread(target=night_watch, daemon=True).start()
    port = args.port or cfg("web_port")
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    host = socket.gethostname()
    log(f"control page: http://{host}.local:{port}  (running={cfg('running')})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("shutting down")
        for cap in CAPTURES:
            if cap.cam:
                cap.cam.abort()


if __name__ == "__main__":
    main()
