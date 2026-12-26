"""Focusers, filter wheels, rotators and photo-camera triggers for multicammer.

ZWO's own accessories (EAF focuser, EFW filter wheel, CAA rotator) are driven
through ZWO's libraries, like the cameras. Other brands go through INDI, the
open driver system used on Linux by KStars/Ekos and others: multicammer starts the
brand's INDI driver and talks to it. Simulators stand in for all of them, so the
whole thing can be tried without hardware.

Every focuser has:   name, serial, max_step, position(), move_to(step),
                     moving(), temperature(), stop(), close()
Every filter wheel:  name, serial, slots, names(), position() (1-based, None
                     while moving), move_to(slot), moving(), close()
Every rotator:       name, serial, angle(), move_to(degrees), moving(), close()
"""
import ctypes
import ctypes.util
import glob
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

LIB_DIR = Path("/usr/local/lib")
ZWO_LIBS = {"focuser": "libEAFFocuser.so", "wheel": "libEFWFilter.so", "rotator": "libCAARotator.so"}
ZWO_NAMES = {"focuser": "ZWO EAF", "wheel": "ZWO EFW", "rotator": "ZWO CAA"}


class DeviceError(RuntimeError):
    pass


def wait_until(test, timeout, what, poll=0.2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if test():
            return
        time.sleep(poll)
    raise DeviceError(f"timed out waiting for {what}")


# ---------------------------------------------------------------------------
# ZWO accessories (EAF, EFW, CAA) through ZWO's own libraries
# ---------------------------------------------------------------------------
class _Info(ctypes.Structure):          # EAF_INFO, EFW_INFO and CAA_INFO share this layout
    _fields_ = [("ID", ctypes.c_int), ("Name", ctypes.c_char * 64), ("Value", ctypes.c_int)]


class _SN(ctypes.Structure):
    _fields_ = [("id", ctypes.c_ubyte * 8)]


class ZwoLib:
    """One ZWO accessory library (focuser, wheel or rotator)."""
    _libs = {}
    _lock = threading.Lock()
    PREFIX = {"focuser": "EAF", "wheel": "EFW", "rotator": "CAA"}

    @classmethod
    def get(cls, kind, lib_dir=None):
        with cls._lock:
            if kind not in cls._libs:
                path = Path(lib_dir or LIB_DIR) / ZWO_LIBS[kind]
                if not path.exists():
                    raise DeviceError(f"ZWO driver {path.name} not installed (run install.sh again)")
                cls._load_udev()
                try:
                    cls._libs[kind] = cls(kind, ctypes.CDLL(str(path)))
                except OSError as e:
                    raise DeviceError(f"ZWO driver {path.name} won't load: {e}")
            return cls._libs[kind]

    _udev = None

    @classmethod
    def _load_udev(cls):
        """ZWO's EAF/EFW/CAA libraries call Linux's libudev without declaring it
        (INDI's drivers load it for them). Load it first, visible to them."""
        if cls._udev is None and sys.platform.startswith("linux"):
            for name in ("libudev.so.1", ctypes.util.find_library("udev")):
                if name:
                    try:
                        cls._udev = ctypes.CDLL(name, mode=ctypes.RTLD_GLOBAL)
                        return
                    except OSError:
                        pass
            raise DeviceError("libudev not found (sudo apt install libudev1)")

    def __init__(self, kind, lib):
        self.kind, self.lib, self.p = kind, lib, self.PREFIX[kind]
        self.lock = threading.Lock()       # ZWO's libraries aren't promised to be thread-safe

    def f(self, name):
        return getattr(self.lib, self.p + name)

    ERRORS = {1: "invalid index", 2: "invalid ID", 3: "invalid value",
              4: "not found: unplugged, lost power, or the USB connection dropped",
              5: "still moving", 6: "in an error state", 7: "general error",
              8: "not supported", 9: "closed"}

    def call(self, name, *args):
        with self.lock:
            err = self.f(name)(*args)
        if err:
            raise DeviceError(f"{self.p}{name} failed: {self.ERRORS.get(err, 'error')} (ZWO error {err})")

    def ids(self):
        with self.lock:
            n = self.f("GetNum")()
            out = []
            for i in range(n):
                cid = ctypes.c_int()
                if self.f("GetID")(i, ctypes.byref(cid)) == 0:
                    out.append(cid.value)
        return out

    def info(self, cid):
        inf = _Info()
        self.call("GetProperty", cid, ctypes.byref(inf))
        return inf.Name.decode(errors="replace").strip(), inf.Value

    def serial(self, cid):
        sn = _SN()
        try:
            self.call("GetSerialNumber", cid, ctypes.byref(sn))
        except (DeviceError, AttributeError):
            return None
        return bytes(sn.id).hex()


class ZwoDevice:
    kind = None

    def __init__(self, cid, lib_dir=None):
        self.z = ZwoLib.get(self.kind, lib_dir)
        self.id = cid
        self.z.call("Open", cid)
        try:
            self.name, self.value = self.z.info(cid)
        except DeviceError:
            self.name, self.value = ZWO_NAMES[self.kind], 0
        self.serial = self.z.serial(cid)

    def close(self):
        try:
            self.z.call("Close", self.id)
        except DeviceError:
            pass


class ZwoFocuser(ZwoDevice):
    kind = "focuser"

    def __init__(self, cid, lib_dir=None):
        super().__init__(cid, lib_dir)
        m = ctypes.c_int()
        try:
            self.z.call("GetMaxStep", cid, ctypes.byref(m))
            self.max_step = m.value
        except DeviceError:
            self.max_step = self.value or 100000

    def position(self):
        v = ctypes.c_int()
        self.z.call("GetPosition", self.id, ctypes.byref(v))
        return v.value

    def move_to(self, step):
        self.z.call("Move", self.id, int(max(0, min(self.max_step, step))))   # absolute

    def moving(self):
        m, hand = ctypes.c_bool(), ctypes.c_bool()
        self.z.call("IsMoving", self.id, ctypes.byref(m), ctypes.byref(hand))
        return bool(m.value)

    def temperature(self):
        t = ctypes.c_float()
        try:
            self.z.call("GetTemp", self.id, ctypes.byref(t))
        except DeviceError:
            return None
        return None if t.value < -100 else round(t.value, 1)    # -273 = no sensor

    def stop(self):
        self.z.call("Stop", self.id)


class ZwoWheel(ZwoDevice):
    kind = "wheel"

    def __init__(self, cid, lib_dir=None):
        super().__init__(cid, lib_dir)
        self.slots = self.value or 0
        if not self.slots:                 # still calibrating after open
            wait_until(lambda: self._refresh_slots(), 30, "the filter wheel to calibrate")

    def _refresh_slots(self):
        self.name, self.slots = self.z.info(self.id)
        return self.slots > 0

    def names(self):
        return None                        # ZWO wheels don't store filter names

    def position(self):
        v = ctypes.c_int()
        self.z.call("GetPosition", self.id, ctypes.byref(v))
        return None if v.value < 0 else v.value + 1          # -1 while moving

    def move_to(self, slot):
        if not 1 <= slot <= self.slots:
            raise DeviceError(f"no filter slot {slot} (this wheel has {self.slots})")
        self.z.call("SetPosition", self.id, int(slot) - 1)

    def moving(self):
        return self.position() is None


class ZwoRotator(ZwoDevice):
    kind = "rotator"

    def angle(self):
        a = ctypes.c_float()
        self.z.call("GetDegree", self.id, ctypes.byref(a))
        return round(a.value, 2)

    def move_to(self, degrees):
        self.z.call("MoveTo", self.id, ctypes.c_float(float(degrees) % 360))

    def moving(self):
        m, hand = ctypes.c_bool(), ctypes.c_bool()
        self.z.call("IsMoving", self.id, ctypes.byref(m), ctypes.byref(hand))
        return bool(m.value)

    def stop(self):
        self.z.call("Stop", self.id)


ZWO_CLASSES = {"focuser": ZwoFocuser, "wheel": ZwoWheel, "rotator": ZwoRotator}


# ---------------------------------------------------------------------------
# INDI: every other brand
# ---------------------------------------------------------------------------
INDI_DRIVERS_XML = "/usr/share/indi/drivers.xml"
INDI_ROTATORS = ("Rotator Simulator", "Pegasus Falcon", "Pyxis", "Gemini Focusing Rotator",
                 "NightCrawler", "Esatto Arco", "Wanderer Rotator Lite", "Wanderer Rotator Mini")
_INDI_PROPS = {"focuser": "ABS_FOCUS_POSITION", "wheel": "FILTER_SLOT", "rotator": "ABS_ROTATOR_ANGLE"}


def indi_installed():
    return bool(shutil.which("indiserver")) and Path(INDI_DRIVERS_XML).exists()


def indi_drivers(kind):
    """{label: executable} of the INDI drivers installed for this kind of device."""
    if not indi_installed():
        return {}
    try:
        root = ET.parse(INDI_DRIVERS_XML).getroot()
    except (OSError, ET.ParseError):
        return {}
    both = ("Gemini Focusing Rotator", "NightCrawler", "Esatto Arco")   # focuser + rotator in one
    out = {}
    for g in root.findall("devGroup"):
        grp = g.get("group")
        if grp not in ("Focusers", "Filter Wheels", "Rotators"):
            continue
        for d in g.findall("device"):
            drv = d.find("driver")
            exe = (drv.text or "").strip() if drv is not None else ""
            label = d.get("label") or exe
            if not exe or not shutil.which(exe):
                continue
            is_rot = label in INDI_ROTATORS or grp == "Rotators"
            if ((kind == "wheel" and grp == "Filter Wheels")
                    or (kind == "rotator" and is_rot)
                    or (kind == "focuser" and grp == "Focusers" and (not is_rot or label in both))):
                out[label] = exe
    return dict(sorted(out.items()))


def serial_ports():
    """USB serial devices, by their stable names where the system gives them."""
    ports = sorted(glob.glob("/dev/serial/by-id/*"))
    ports += [p for p in sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))]
    return ports


def _die_with_parent():
    """Linux: stop this child (indiserver) if multicammer itself goes away."""
    try:
        ctypes.CDLL("libc.so.6").prctl(1, signal.SIGTERM)     # PR_SET_PDEATHSIG
    except Exception:
        pass


class IndiServer:
    """One indiserver running one driver, on its own port."""
    running = set()
    _next_port = 7625
    _port_lock = threading.Lock()

    def __init__(self, exe):
        with IndiServer._port_lock:
            self.port = IndiServer._next_port
            IndiServer._next_port += 1
        self.exe = exe
        # each server needs its own local socket too, or the second one won't start
        self.proc = subprocess.Popen(["indiserver", "-p", str(self.port),
                                      "-u", f"/tmp/multicammer-indi-{self.port}", exe],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     preexec_fn=_die_with_parent)
        IndiServer.running.add(self)
        end = time.monotonic() + 10
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise DeviceError(f"indiserver for {exe} quit at start")
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.5).close()
                return
            except OSError:
                time.sleep(0.2)
        self.close()
        raise DeviceError(f"indiserver for {exe} didn't start")

    def close(self):
        IndiServer.running.discard(self)
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def close_all():
    """At exit: stop every INDI server multicammer started."""
    for srv in list(IndiServer.running):
        srv.close()


class IndiClient:
    """A small INDI client: keeps the latest value of every property."""

    def __init__(self, port, host="127.0.0.1"):
        self.sock = socket.create_connection((host, port), timeout=5)
        self.sock.settimeout(1.0)
        self.props = {}            # (device, name) -> {"type", "state", "values", "meta"}
        self.messages = []
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)
        self.alive = True
        threading.Thread(target=self._reader, daemon=True).start()
        self.send('<getProperties version="1.7"/>')

    def send(self, text):
        self.sock.sendall(text.encode())

    def _reader(self):
        parser = ET.XMLPullParser(events=("start", "end"))
        parser.feed(b"<indi>")
        depth, root = 0, None
        while self.alive:
            try:
                data = self.sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            parser.feed(data)
            for ev, el in parser.read_events():
                if ev == "start":
                    if root is None:
                        root = el
                    depth += 1
                    continue
                depth -= 1
                if depth == 1:
                    self._handle(el)
                    root.remove(el)
        self.alive = False
        with self.changed:
            self.changed.notify_all()

    def _handle(self, el):
        tag = el.tag
        if tag == "message":
            self.messages = (self.messages + [el.get("message", "")])[-20:]
            return
        if tag == "delProperty":
            with self.changed:
                for key in [k for k in self.props if k[0] == el.get("device")
                            and (el.get("name") is None or k[1] == el.get("name"))]:
                    del self.props[key]
            return
        if not tag.endswith("Vector") or not tag.startswith(("def", "set")):
            return
        typ = tag[3:-6]                       # Number, Switch, Text, Light, BLOB
        key = (el.get("device"), el.get("name"))
        with self.changed:
            p = self.props.setdefault(key, {"type": typ, "state": None, "values": {}, "meta": {}})
            p["state"] = el.get("state", p["state"])
            for child in el:
                name = child.get("name")
                text = (child.text or "").strip()
                if typ == "Number":
                    try:
                        p["values"][name] = float(text)
                    except ValueError:
                        p["values"][name] = None
                    if tag.startswith("def"):
                        p["meta"][name] = {k: child.get(k) for k in ("min", "max", "step")}
                else:
                    p["values"][name] = text
            if el.get("message"):
                self.messages = (self.messages + [el.get("message")])[-20:]
            self.changed.notify_all()

    def devices(self):
        with self.lock:
            return sorted({d for d, _ in self.props if d})

    def get(self, device, name):
        with self.lock:
            p = self.props.get((device, name))
            return None if p is None else {"state": p["state"], "values": dict(p["values"]),
                                           "meta": dict(p["meta"])}

    def wait_for(self, test, timeout, what):
        end = time.monotonic() + timeout
        with self.changed:
            while not test():
                left = end - time.monotonic()
                if left <= 0 or not self.alive:
                    raise DeviceError(f"INDI: timed out waiting for {what}"
                                      + (f" ({self.messages[-1]})" if self.messages else ""))
                self.changed.wait(min(left, 0.5))

    def _new(self, typ, device, name, values):
        items = "".join(f'<one{typ} name="{k}">{v}</one{typ}>' for k, v in values.items())
        with self.lock:
            p = self.props.get((device, name))
            if p:
                p["state"] = "Busy"            # until the driver answers
        self.send(f'<new{typ}Vector device="{device}" name="{name}">{items}</new{typ}Vector>')

    def set_number(self, device, name, values):
        self._new("Number", device, name, values)

    def set_text(self, device, name, values):
        self._new("Text", device, name, values)

    def set_switch(self, device, name, values):
        self._new("Switch", device, name, {k: ("On" if v else "Off") for k, v in values.items()})

    def close(self):
        self.alive = False
        try:
            self.sock.close()
        except OSError:
            pass


class IndiDevice:
    """Start a brand's INDI driver, connect it, and wait for its main control."""
    kind = None

    def __init__(self, label, port=""):
        drivers = indi_drivers(self.kind)
        if label not in drivers:
            raise DeviceError(f"INDI driver '{label}' isn't installed"
                              + ("" if indi_installed() else " (INDI isn't installed: see README)"))
        self.server = IndiServer(drivers[label])
        try:
            self.c = IndiClient(self.server.port)
            self.c.wait_for(lambda: self._find_device(), 15, f"the {label} driver")
            if port and self.c.get(self.dev, "DEVICE_PORT"):
                self.c.set_text(self.dev, "DEVICE_PORT", {"PORT": port})
                time.sleep(0.3)
            self.c.set_switch(self.dev, "CONNECTION", {"CONNECT": True, "DISCONNECT": False})
            self.c.wait_for(lambda: self._prop_ready(_INDI_PROPS[self.kind]), 30,
                            f"{label} to connect" + (f" on {port}" if port else ""))
        except Exception:
            self.close()
            raise
        self.name = f"{label} (INDI)"
        self.serial = None
        self.label, self.port = label, port

    def _find_device(self):
        for (dev, name) in list(self.c.props):
            if name == "CONNECTION":
                self.dev = dev
                return True
        return False

    def _prop_ready(self, name):
        p = self.c.props.get((self.dev, name))
        return p is not None and p["state"] in ("Ok", "Idle", "Busy")

    def num(self, prop, elem):
        p = self.c.get(self.dev, prop)
        return None if p is None else p["values"].get(elem)

    def busy(self, prop):
        p = self.c.get(self.dev, prop)
        return p is not None and p["state"] == "Busy"

    def close(self):
        try:
            if getattr(self, "c", None):
                try:
                    self.c.set_switch(self.dev, "CONNECTION", {"CONNECT": False, "DISCONNECT": True})
                    time.sleep(0.2)
                except Exception:
                    pass
                self.c.close()
        finally:
            self.server.close()


class IndiFocuser(IndiDevice):
    kind = "focuser"

    def __init__(self, label, port=""):
        super().__init__(label, port)
        meta = self.c.get(self.dev, "ABS_FOCUS_POSITION")["meta"].get("FOCUS_ABSOLUTE_POSITION") or {}
        try:
            self.max_step = int(float(meta.get("max") or 100000))
        except ValueError:
            self.max_step = 100000

    def position(self):
        v = self.num("ABS_FOCUS_POSITION", "FOCUS_ABSOLUTE_POSITION")
        return None if v is None else int(round(v))

    def move_to(self, step):
        self.c.set_number(self.dev, "ABS_FOCUS_POSITION",
                          {"FOCUS_ABSOLUTE_POSITION": int(max(0, min(self.max_step, step)))})

    def moving(self):
        return self.busy("ABS_FOCUS_POSITION")

    def temperature(self):
        v = self.num("FOCUS_TEMPERATURE", "TEMPERATURE")
        return None if v is None or v < -100 else round(v, 1)

    def stop(self):
        if self.c.get(self.dev, "FOCUS_ABORT_MOTION"):
            self.c.set_switch(self.dev, "FOCUS_ABORT_MOTION", {"ABORT": True})


class IndiWheel(IndiDevice):
    kind = "wheel"

    def __init__(self, label, port=""):
        super().__init__(label, port)
        meta = self.c.get(self.dev, "FILTER_SLOT")["meta"].get("FILTER_SLOT_VALUE") or {}
        try:
            self.slots = int(float(meta.get("max") or 0))
        except ValueError:
            self.slots = 0
        self.slots = self.slots or len(self.names() or []) or 5

    def names(self):
        p = self.c.get(self.dev, "FILTER_NAME")
        if not p:
            return None
        vals = p["values"]
        keys = sorted(vals, key=lambda k: int("".join(ch for ch in k if ch.isdigit()) or 0))
        return [vals[k] for k in keys]

    def position(self):
        if self.moving():
            return None
        v = self.num("FILTER_SLOT", "FILTER_SLOT_VALUE")
        return None if v is None else int(round(v))

    def move_to(self, slot):
        if not 1 <= slot <= self.slots:
            raise DeviceError(f"no filter slot {slot} (this wheel has {self.slots})")
        self.c.set_number(self.dev, "FILTER_SLOT", {"FILTER_SLOT_VALUE": int(slot)})

    def moving(self):
        return self.busy("FILTER_SLOT")


class IndiRotator(IndiDevice):
    kind = "rotator"

    def angle(self):
        v = self.num("ABS_ROTATOR_ANGLE", "ANGLE")
        return None if v is None else round(v, 2)

    def move_to(self, degrees):
        self.c.set_number(self.dev, "ABS_ROTATOR_ANGLE", {"ANGLE": float(degrees) % 360})

    def moving(self):
        return self.busy("ABS_ROTATOR_ANGLE")


INDI_CLASSES = {"focuser": IndiFocuser, "wheel": IndiWheel, "rotator": IndiRotator}


# ---------------------------------------------------------------------------
# Simulators
# ---------------------------------------------------------------------------
class SimFocuser:
    """Focuser whose best focus drifts with a simulated temperature, so autofocus
    has something to find. A SimCamera connected to it blurs its stars."""
    STEPS_PER_C = 40           # best focus moves this much per degree of cooling

    def __init__(self, index=0):
        self.name, self.serial, self.max_step = "Simulated focuser", f"f0c0{index:04x}", 60000
        self.pos = 30000
        self.target = self.pos
        self.best0 = 30000 + 250 * (1 if index % 2 == 0 else -1)
        self.t0 = time.monotonic()
        self.temp_rate = float(os.environ.get("MULTICAMMER_SIM_COOLING_C_PER_MIN", "0.05"))
        self.speed = 2000.0     # steps per second
        self.t_move = None

    def _update(self):
        if self.t_move is not None:
            dt = time.monotonic() - self.t_move
            self.t_move = time.monotonic()
            d = self.target - self.pos
            step = self.speed * dt
            self.pos = self.target if abs(d) <= step else self.pos + step * (1 if d > 0 else -1)
            if self.pos == self.target:
                self.t_move = None

    def temperature(self):
        return round(12.0 - self.temp_rate * (time.monotonic() - self.t0) / 60, 2)

    def best(self):
        return self.best0 + self.STEPS_PER_C * (12.0 - self.temperature())

    def defocus(self):
        """Star blur, in pixels, for the camera simulator."""
        self._update()
        return abs(self.pos - self.best()) / 60.0

    def position(self):
        self._update()
        return int(round(self.pos))

    def move_to(self, step):
        self._update()
        self.target = max(0, min(self.max_step, int(step)))
        self.t_move = time.monotonic()

    def moving(self):
        self._update()
        return self.t_move is not None

    def stop(self):
        self._update()
        self.target, self.t_move = self.pos, None

    def close(self):
        pass


class SimWheel:
    def __init__(self, index=0, slots=7):
        self.name, self.serial, self.slots = "Simulated filter wheel", f"f1e0{index:04x}", slots
        self.pos, self.t_done = 1, 0

    def names(self):
        return None

    def position(self):
        return None if time.monotonic() < self.t_done else self.pos

    def move_to(self, slot):
        if not 1 <= slot <= self.slots:
            raise DeviceError(f"no filter slot {slot} (this wheel has {self.slots})")
        self.t_done = time.monotonic() + 0.4 * min(abs(slot - self.pos), self.slots - abs(slot - self.pos))
        self.pos = slot

    def moving(self):
        return self.position() is None

    def close(self):
        pass


class SimRotator:
    def __init__(self, index=0):
        self.name, self.serial = "Simulated rotator", f"c0a0{index:04x}"
        self.ang, self.t_done = 0.0, 0

    def angle(self):
        return round(self.ang, 2)

    def move_to(self, degrees):
        self.t_done = time.monotonic() + min(4.0, abs(degrees - self.ang) / 30)
        self.ang = float(degrees) % 360

    def moving(self):
        return time.monotonic() < self.t_done

    def stop(self):
        pass

    def close(self):
        pass


SIM_CLASSES = {"focuser": SimFocuser, "wheel": SimWheel, "rotator": SimRotator}


# ---------------------------------------------------------------------------
# Who has which accessory
# ---------------------------------------------------------------------------
class AccessoryPool:
    """Hands each card the ZWO accessory it asks for, so two cards never open the same one."""

    def __init__(self, lib_dir=None):
        self.lib_dir = lib_dir
        self.lock = threading.Lock()
        self.owned = {}            # (kind, id) -> card label
        self.known = {}            # (kind, id) -> {"name", "serial"}
        self.sim_count = {"focuser": 0, "wheel": 0, "rotator": 0}

    def zwo_listing(self, kind):
        """[(id, name, serial, used_by)] of the ZWO accessories of this kind on USB.

        ZWO's "how many are there" call refreshes their device list, which cuts off
        a device that's already open. So while multicammer has one of this kind open,
        the last list is returned instead of asking ZWO again."""
        try:
            z = ZwoLib.get(kind, self.lib_dir)
        except DeviceError:
            return []
        out = []
        with self.lock:
            if any(k == kind for k, _ in self.owned):
                ids = sorted(cid for k, cid in set(self.known) | set(self.owned) if k == kind)
            else:
                ids = z.ids()
                for gone in [key for key in self.known if key[0] == kind and key[1] not in ids]:
                    del self.known[gone]
            for cid in ids:
                if (kind, cid) not in self.known and (kind, cid) not in self.owned:
                    try:
                        z.call("Open", cid)
                        name, _ = z.info(cid)
                        self.known[(kind, cid)] = {"name": name, "serial": z.serial(cid)}
                        z.call("Close", cid)
                    except DeviceError:
                        continue
                k = self.known.get((kind, cid), {"name": ZWO_NAMES[kind], "serial": None})
                out.append((cid, k["name"], k["serial"], self.owned.get((kind, cid))))
        return out

    def open(self, kind, device, which, port, label):
        """device: 'zwo', 'sim' or 'indi:<driver label>'. which: a serial for ZWO (or empty)."""
        if device == "sim":
            with self.lock:
                i = self.sim_count[kind]
                self.sim_count[kind] += 1
            return SIM_CLASSES[kind](i)
        if device.startswith("indi:"):
            return INDI_CLASSES[kind](device[5:], port)
        if device != "zwo":
            raise DeviceError(f"unknown device type {device!r}")
        which = (which or "").strip().lower()
        candidates = [c for c in self.zwo_listing(kind) if c[3] is None]
        if which:
            candidates = [c for c in candidates if (c[2] or "").lower() == which]
        if not candidates:
            raise DeviceError(f"no free {ZWO_NAMES[kind]} found"
                              + (f" with serial {which}" if which else "") + " on USB")
        cid = candidates[0][0]
        dev = ZWO_CLASSES[kind](cid, self.lib_dir)
        with self.lock:
            self.owned[(kind, cid)] = label
            self.known[(kind, cid)] = {"name": dev.name, "serial": dev.serial}
        return dev

    def release(self, kind, dev):
        if dev is None:
            return
        with self.lock:
            if isinstance(dev, ZwoDevice):
                self.owned.pop((kind, dev.id), None)
        try:
            dev.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Photo cameras (Canon, Nikon, Fujifilm...) through their wired remote socket
# ---------------------------------------------------------------------------
class PhotoTrigger:
    """Holds the camera's remote-release lines closed through optocouplers on
    the Pi's GPIO pins: focus (half-press) first, then shutter, for the whole
    exposure, with the camera in Bulb. No image comes back to the Pi."""
    kind = "photo"
    cooled = False
    dew_ctl = None
    bayer = None
    pixel_um = None
    width = height = 0
    serial = None

    def __init__(self, brand, shutter_pin, focus_pin=None, simulate=False):
        self.brand = brand
        self.name = f"{brand} on GPIO {shutter_pin}" + (f" + {focus_pin}" if focus_pin is not None else "")
        self.simulate = simulate
        self.lines = []
        self.t_end = None
        self.log = []
        if simulate:
            self.shutter = _SimLine(shutter_pin, self.log)
            self.focus = _SimLine(focus_pin, self.log) if focus_pin is not None else None
        else:
            try:
                from gpiozero import DigitalOutputDevice
            except ImportError:
                raise DeviceError("gpiozero isn't installed (sudo apt install python3-gpiozero)")
            self.shutter = DigitalOutputDevice(shutter_pin, active_high=True, initial_value=False)
            self.focus = (DigitalOutputDevice(focus_pin, active_high=True, initial_value=False)
                          if focus_pin is not None else None)

    def apply(self, *args):
        pass

    def readings(self):
        return None, None

    def start(self, exposure_s):
        if self.focus:
            self.focus.on()
            time.sleep(0.1)
        self.shutter.on()
        self.t_end = time.monotonic() + exposure_s

    def poll(self):
        if self.t_end is not None and time.monotonic() >= self.t_end:
            self._release()
            return "done"
        return "working"

    def _release(self):
        self.shutter.off()
        if self.focus:
            self.focus.off()
        self.t_end = None

    def abort(self):
        self._release()

    def read(self):
        return None

    def close(self):
        self._release()
        for line in (self.shutter, self.focus):
            if line is not None:
                line.close()


class _SimLine:
    def __init__(self, pin, log):
        self.pin, self.log, self.state = pin, log, False

    def on(self):
        self.state = True
        self.log.append((time.monotonic(), self.pin, 1))

    def off(self):
        if self.state:
            self.log.append((time.monotonic(), self.pin, 0))
        self.state = False

    def close(self):
        self.off()
