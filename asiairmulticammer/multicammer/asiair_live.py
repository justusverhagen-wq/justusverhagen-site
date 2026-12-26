#!/usr/bin/env python3
"""
asiair_live.py -- live in-browser view of the ASIAir guider event stream.

Run it once in Terminal:
    python3 asiair_live.py
It connects to the ASIAir guider (TCP 4400), opens http://localhost:8765 in
your browser, and pushes every event to the page as it arrives. It also saves
the raw stream to asiair_guider_<date>.log in the same folder.

Every 2 s it also asks the guider for its state and lock position (read-only)
and reports changes in Terminal and on the page as helper: events, e.g.
"state: Stopped -> Guiding" and "lock moved 3.2 px: likely a dither".

The page also has a "Dither now" button for indoor tests: it asks the ASIAir's
guider to dither the way NINA does (PHD2's "dither" command). That moves the
mount a few guide pixels, so it asks for a second click to confirm. Everything
else this helper sends is a read-only question.

Optional:  python3 asiair_live.py <asiair_ip> <port>
Stop with Ctrl+C in the Terminal window.

Standard library only: nothing to install.
"""

import json
import queue
import socket
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ASIAIR_IP = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.50"
ASIAIR_PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 4400
WEB_PORT = 8765
LOGFILE = f"asiair_guider_{datetime.now():%Y%m%d_%H%M}.log"

# The ASIAir guider hangs up on a client that sends nothing for ~15 s, so we
# send small read-only status requests every couple of seconds. Two of them
# double as sensors: get_app_state (Stopped / Guiding / ...) and
# get_lock_position, which jumps when the guider dithers.
KEEPALIVE_S = 2
KEEPALIVE_METHODS = ["test_connection", "get_app_state", "get_lock_position"]
LOCK_MOVE_PX = 0.05     # a lock-position change larger than this is reported
DITHER_MAX_PX = 20.0    # logged sessions: dithers move the lock < 7 px, a new guide star ~hundreds

backlog = []            # every raw line received this run
clients = set()         # one queue per open browser tab
lock = threading.Lock()
status = {"connected": False, "msg": "starting"}
print_lock = threading.Lock()


def out(text):
    """Print one Terminal line; threads take turns so lines never run together."""
    with print_lock:
        print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def broadcast(kind, data):
    with lock:
        if kind == "line":
            backlog.append(data)
        for q in list(clients):
            try:
                q.put_nowait((kind, data))
            except queue.Full:
                clients.discard(q)


def set_status(connected, msg):
    status["connected"] = connected
    status["msg"] = msg
    broadcast("status", json.dumps(status))
    out(f"[asiair] {msg}")


pending = {}            # request id -> method name
tracked = {"app": None, "lock": None}
errors_shown = set()
link = {"sock": None}   # the current connection to the ASIAir, for the dither button
send_lock = threading.Lock()
id_lock = threading.Lock()
next_id = [0]

# Settle rule sent with a dither: like the ASIAir's own settings
DITHER_SETTLE = {"pixels": 1.5, "time": 8, "timeout": 60}
last_dither = {"amount": None}


def rpc(sock, method, params=None, label=None):
    """Send one JSON-RPC request; remember what it was so the reply can be read."""
    with id_lock:
        next_id[0] += 1
        rid = next_id[0]
    pending[rid] = label or method
    req = {"method": method, "id": rid}
    if params is not None:
        req["params"] = params
    with send_lock:
        sock.sendall((json.dumps(req) + "\r\n").encode())


def keepalive(sock, stop):
    """Send read-only status requests every KEEPALIVE_S seconds."""
    while not stop.wait(KEEPALIVE_S):
        for method in KEEPALIVE_METHODS:
            try:
                rpc(sock, method)
            except OSError:
                return


def request_dither(amount):
    """Ask the guider to dither, PHD2-style (named parameters first)."""
    sock = link["sock"]
    if sock is None:
        return "not connected to the ASIAir"
    last_dither["amount"] = amount
    try:
        rpc(sock, "dither", {"amount": amount, "raOnly": False, "settle": DITHER_SETTLE})
    except OSError as e:
        return f"send failed: {e}"
    note(f"DITHER REQUESTED: {amount} guide px (from the page)",
         {"Event": "helper:DitherRequested", "Amount": amount, "Settle": DITHER_SETTLE})
    return None


def to_xy(v):
    """Lock position may come back as [x, y] or {"x":..,"y":..}; else None."""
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


def note(text, event):
    """Print a helper observation and show it on the page as a helper: event."""
    out(f"[helper] {text}")
    broadcast("line", json.dumps(event))


def handle_reply(obj, line):
    """A line without an "Event" key is a reply to one of our requests."""
    method = pending.pop(obj.get("id"), "?")
    ts = obj.get("Timestamp", "")
    failed = "error" in obj or obj.get("code", 0) != 0
    if method.startswith("dither"):
        detail = obj.get("error") if failed else obj.get("result")
        note(f"reply to {method}: {'ERROR ' if failed else 'accepted '}{detail}",
             {"Event": "helper:DitherReply", "Timestamp": ts, "Method": method,
              "Accepted": not failed, "Reply": obj})
        # Some servers only take PHD2's positional form: try that once
        if failed and method == "dither" and "param" in json.dumps(obj).lower() and link["sock"]:
            try:
                rpc(link["sock"], "dither", [last_dither["amount"], False, DITHER_SETTLE],
                    label="dither (positional)")
            except OSError:
                pass
        return
    if failed:
        if method not in errors_shown:
            errors_shown.add(method)
            out(f"[reply to {method}] error: {line}")
        return
    result = obj.get("result")

    if method == "get_app_state":
        if result != tracked["app"]:
            note(f"state: {tracked['app']} -> {result}",
                 {"Event": "helper:AppState", "Timestamp": ts,
                  "From": tracked["app"], "To": result})
            tracked["app"] = result

    elif method == "get_lock_position":
        prev, cur = to_xy(tracked["lock"]), to_xy(result)
        if prev and cur:
            dx, dy = cur[0] - prev[0], cur[1] - prev[1]
            dist = (dx * dx + dy * dy) ** 0.5
            if dist > LOCK_MOVE_PX:
                kind = "likely a dither" if dist <= DITHER_MAX_PX else "new guide star, not a dither"
                note(f"lock moved {dist:.2f} px (dx {dx:+.2f}, dy {dy:+.2f}): {kind}",
                     {"Event": "helper:LockMoved" if dist <= DITHER_MAX_PX else "helper:NewGuideStar",
                      "Timestamp": ts,
                      "Distance": round(dist, 3), "dx": round(dx, 3), "dy": round(dy, 3),
                      "Lock": result})
                tracked["lock"] = result
        elif result != tracked["lock"]:
            note(f"lock position: {tracked['lock']} -> {result}",
                 {"Event": "helper:LockSet", "Timestamp": ts,
                  "From": tracked["lock"], "To": result})
            tracked["lock"] = result


def reader():
    """Keep a connection to the ASIAir guider open; forward each line."""
    with open(LOGFILE, "a") as logf:
        while True:
            sock = None
            t_conn = None
            n_lines = 0
            stop = threading.Event()
            try:
                sock = socket.create_connection((ASIAIR_IP, ASIAIR_PORT), timeout=10)
                sock.settimeout(1.0)
                t_conn = time.time()
                set_status(True, f"connected to {ASIAIR_IP}:{ASIAIR_PORT}")
                link["sock"] = sock
                threading.Thread(target=keepalive, args=(sock, stop), daemon=True).start()
                buf = b""
                while True:
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        continue
                    if not chunk:
                        raise ConnectionError("ASIAir closed the connection")
                    buf += chunk
                    while b"\n" in buf:
                        raw, buf = buf.split(b"\n", 1)
                        line = raw.strip().decode("utf-8", "replace")
                        if not line:
                            continue
                        n_lines += 1
                        logf.write(line + "\n")
                        logf.flush()
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            obj = None
                        if isinstance(obj, dict) and "Event" not in obj:
                            handle_reply(obj, line)
                        else:
                            broadcast("line", line)
            except OSError as e:
                if t_conn is not None:
                    set_status(False, f"dropped after {time.time() - t_conn:.1f} s "
                                      f"({n_lines} lines received): {e}; reconnecting")
                else:
                    set_status(False, f"cannot reach {ASIAIR_IP}:{ASIAIR_PORT} ({e}); retrying")
            finally:
                stop.set()
                link["sock"] = None
                if sock:
                    try:
                        sock.close()
                    except OSError:
                        pass
            time.sleep(3)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # keep the Terminal quiet

    def do_GET(self):
        if self.path == "/":
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/events":
            self.stream()
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/dither":
            return self.send_error(404)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            amount = float(json.loads(self.rfile.read(n) or b"{}").get("amount", 3))
        except (ValueError, TypeError, json.JSONDecodeError):
            amount = -1
        if not 0.1 <= amount <= 20:
            err = "dither amount must be 0.1-20 guide px"
        else:
            err = request_dither(amount)
        body = json.dumps({"ok": err is None, "error": err}).encode()
        self.send_response(200 if err is None else 409)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        q = queue.Queue(maxsize=5000)
        with lock:
            history = list(backlog)
            clients.add(q)
        try:
            self.send_event("status", json.dumps(status))
            for line in history:
                self.send_event("line", line)
            while True:
                try:
                    kind, data = q.get(timeout=15)
                    self.send_event(kind, data)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with lock:
                clients.discard(q)

    def send_event(self, kind, data):
        self.wfile.write(f"event: {kind}\ndata: {data}\n\n".encode("utf-8"))
        self.wfile.flush()


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ASIAir Guider - Live</title>
<style>
  :root{--bg:#0b0f17;--panel:#141b26;--line:#2a3647;--ink:#e7eef7;--dim:#8da2b8;
    --hot:#ffcb47;--hotbg:#3a2f0e;--ok:#4ade80;--bad:#f87171;--accent:#5fa8ff;
    --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);
    font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
  header{padding:18px 22px;border-bottom:1px solid var(--line);display:flex;
    gap:14px;align-items:center;flex-wrap:wrap}
  h1{font-size:19px;margin:0;flex:1}
  .pill{font:600 12px var(--mono);padding:6px 10px;border-radius:20px;border:1px solid var(--line)}
  .pill.ok{color:var(--ok);border-color:var(--ok)}
  .pill.bad{color:var(--bad);border-color:var(--bad)}
  main{max-width:1050px;margin:0 auto;padding:16px}
  .card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;margin:14px 0}
  .hotbox{border-color:var(--hot)}
  h2{font-size:15px;margin:0 0 10px}
  .stats{color:var(--dim);font-size:13px;display:flex;gap:18px;flex-wrap:wrap}
  .stats b{color:var(--ink)}
  button{background:var(--accent);color:#06121f;border:0;border-radius:8px;padding:8px 14px;
    font-weight:600;cursor:pointer;font-size:14px}
  button.ghost{background:transparent;color:var(--ink);border:1px solid var(--line)}
  table{width:100%;border-collapse:collapse;font-size:13px}
  td,th{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
  th{color:var(--dim);font-size:12px;text-transform:uppercase;letter-spacing:.4px}
  .ev{font:600 13px var(--mono)} .ev.hot{color:var(--hot)}
  .count{font:600 13px var(--mono);color:var(--accent)}
  .ex{font:12px/1.4 var(--mono);color:var(--dim);word-break:break-all}
  .chips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}
  .chip{font:12px var(--mono);padding:5px 9px;border:1px solid var(--line);border-radius:20px;
    color:var(--dim);cursor:pointer}
  .chip.on{background:var(--accent);color:#06121f;border-color:var(--accent)}
  .timeline{max-height:460px;overflow:auto;border:1px solid var(--line);border-radius:8px}
  .tl{display:grid;grid-template-columns:72px 90px 160px 1fr;gap:8px;padding:6px 10px;
    border-bottom:1px solid #1e2836;font:12px/1.4 var(--mono)}
  .tl.hot{background:var(--hotbg)} .tl.hot .n{color:var(--hot)}
  .tl .t,.tl .f,.tl .s{color:var(--dim)} .tl .n{font-weight:600}
  .tl .f{word-break:break-all}
  .new{animation:flash 1.5s ease-out}
  @keyframes flash{from{background:#1d4d2c}to{background:transparent}}
  .empty{color:var(--dim);text-align:center;padding:26px}
  .toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:var(--ok);
    color:#06121f;padding:10px 16px;border-radius:8px;font-weight:600;opacity:0;transition:.2s;pointer-events:none}
  .toast.show{opacity:1}
  .dither{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--dim)}
  .dither input{width:56px;background:#0d131d;color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:5px}
  button.warn{background:var(--hot);color:#1d1600}
  button.warn.armed{background:#f87171;color:#200606}
</style>
</head>
<body>
<header>
  <h1>ASIAir Guider - Live</h1>
  <span class="pill" id="helper">helper: ...</span>
  <span class="pill" id="asiair">ASIAir: ...</span>
  <span class="dither"><label>Dither <input id="damt" type="number" min="0.5" max="20" step="0.5" value="3"> px</label>
  <button class="warn" id="dither">Dither now</button></span>
  <button id="copy">Copy summary</button>
  <button class="ghost" id="pause">Pause view</button>
</header>
<main>
  <div class="card"><div class="stats" id="stats">waiting for events...</div></div>
  <div id="hot"></div>
  <div id="types"></div>
  <div id="tl"></div>
</main>
<div class="toast" id="toast"></div>
<script>
const HOT=["settl","dither","guid","star","lock","calibrat","paused","resume","lostlock","alert"];
const $=s=>document.querySelector(s);
let EVENTS=[],TYPES={},filter=null,paused=false,pending=false,fresh=new Set();

let air={connected:false,msg:"starting"};
const isHot=(n,o)=>{if(n==="Version")return false;
  const r={...o};delete r.name;const b=(n+" "+JSON.stringify(r)).toLowerCase();return HOT.some(k=>b.includes(k));};
const esc=s=>String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const fmt=v=>typeof v==="number"?(Number.isInteger(v)?v:v.toFixed(3)):(typeof v==="object"?JSON.stringify(v):v);
const fields=o=>Object.keys(o).filter(k=>!["Event","Timestamp","Host","Inst"].includes(k))
  .map(k=>k+"="+fmt(o[k])).join("  ");
function toast(m){const t=$("#toast");t.textContent=m;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),1600);}

function addLine(line){
  let o; try{o=JSON.parse(line);}catch(e){return;}
  const n=o.Event??"<no-Event>", hot=isHot(n,o);
  EVENTS.push({n,o,hot,clock:new Date().toLocaleTimeString([], {hour12:false})});
  if(!TYPES[n]){TYPES[n]={count:0,example:o,hot};fresh.add(n);toast("New event type: "+n);
    setTimeout(()=>fresh.delete(n),4000);}
  TYPES[n].count++;
  schedule();
}
function schedule(){if(!pending&&!paused){pending=true;requestAnimationFrame(()=>{pending=false;render();});}}

function render(){
  const names=Object.keys(TYPES).sort(), hotN=names.filter(n=>TYPES[n].hot);
  $("#stats").innerHTML=EVENTS.length?`<span><b>${EVENTS.length}</b> events</span><span><b>${names.length}</b> types</span><span><b>${hotN.length}</b> dither/settle/guide-related</span>`:(air.connected?"connected to the ASIAir - waiting for events (start guiding in the ASIAir app)"
   :`<span style="color:var(--bad)">not connected to the ASIAir: ${esc(air.msg||"trying...")}</span>`);
  $("#hot").innerHTML=hotN.length?`<div class="card hotbox"><h2>Dither / settle / guide candidates</h2><table><tr><th>Event</th><th>x</th><th>Example payload</th></tr>`+
    hotN.map(n=>`<tr class="${fresh.has(n)?'new':''}"><td class="ev hot">${esc(n)}</td><td class="count">${TYPES[n].count}</td><td class="ex">${esc(JSON.stringify(TYPES[n].example))}</td></tr>`).join("")+`</table></div>`:"";
  $("#types").innerHTML=names.length?`<div class="card"><h2>All event types</h2><table><tr><th>Event</th><th>x</th><th>Example payload</th></tr>`+
    names.map(n=>`<tr class="${fresh.has(n)?'new':''}"><td class="ev ${TYPES[n].hot?'hot':''}">${esc(n)}</td><td class="count">${TYPES[n].count}</td><td class="ex">${esc(JSON.stringify(TYPES[n].example))}</td></tr>`).join("")+`</table></div>`:"";
  const chips=`<div class="chips"><span class="chip ${filter===null?'on':''}" data-f="">all</span>`+
    names.map(n=>`<span class="chip ${filter===n?'on':''}" data-f="${esc(n)}">${esc(n)}</span>`).join("")+`</div>`;
  const rows=EVENTS.filter(e=>filter===null||e.n===filter).slice(-400).reverse().map(e=>
    `<div class="tl ${e.hot?'hot':''}"><span class="t">${e.clock}</span><span class="s">${esc(e.o.Timestamp??"")}</span><span class="n">${esc(e.n)}</span><span class="f">${esc(fields(e.o))}</span></div>`).join("");
  $("#tl").innerHTML=EVENTS.length?`<div class="card"><h2>Timeline (newest first)</h2>${chips}<div class="timeline">${rows||'<div class="empty">no events for this filter</div>'}</div></div>`:"";
  document.querySelectorAll(".chip").forEach(c=>c.onclick=()=>{filter=c.dataset.f||null;render();});
}

function summary(){
  const names=Object.keys(TYPES).sort();
  let s=`ASIAir guider event capture - summary\n${EVENTS.length} events, ${names.length} types\n\n`;
  for(const n of names) s+=`- ${n}  x${TYPES[n].count}${TYPES[n].hot?"  [HOT]":""}\n    e.g. ${JSON.stringify(TYPES[n].example)}\n`;
  const seq=EVENTS.filter(e=>e.hot&&e.n!=="GuideStep").slice(-40).map(e=>`${e.o.Timestamp??""} ${e.n} ${fields(e.o)}`);
  if(seq.length) s+=`\nRecent non-GuideStep hot events, in order:\n`+seq.join("\n")+"\n";
  return s;
}
$("#copy").onclick=()=>{if(!EVENTS.length){toast("Nothing captured yet");return;}
  navigator.clipboard.writeText(summary()).then(()=>toast("Summary copied"));};
let armTimer=null;
$("#dither").onclick=async()=>{const b=$("#dither");
  if(!b.classList.contains("armed")){b.classList.add("armed");b.textContent="Click again: mount moves";
    clearTimeout(armTimer);armTimer=setTimeout(()=>{b.classList.remove("armed");b.textContent="Dither now";},4000);return;}
  clearTimeout(armTimer);b.classList.remove("armed");b.textContent="Dither now";
  const r=await fetch("/dither",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({amount:+$("#damt").value})});
  const d=await r.json();toast(d.ok?"Dither sent: watch for the reply and settle events":"Not sent: "+d.error);};
$("#pause").onclick=e=>{paused=!paused;e.target.textContent=paused?"Resume view":"Pause view";if(!paused)render();};

function pill(id,ok,text){const p=$(id);p.className="pill "+(ok?"ok":"bad");p.textContent=text;}
const es=new EventSource("/events");
es.onopen=()=>pill("#helper",true,"helper: running");
es.onerror=()=>pill("#helper",false,"helper: stopped - is Terminal still running?");
es.addEventListener("status",e=>{const s=JSON.parse(e.data);air=s;pill("#asiair",s.connected,s.connected?"ASIAir: connected":"ASIAir: not reachable");render();});
es.addEventListener("line",e=>addLine(e.data));
render();
</script>
</body>
</html>
"""


def main():
    threading.Thread(target=reader, daemon=True).start()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", WEB_PORT), Handler)
    except OSError:
        sys.exit(f"Port {WEB_PORT} is busy. Is asiair_live.py already running in another window?")
    server.daemon_threads = True
    url = f"http://localhost:{WEB_PORT}"
    print(f"Live page: {url}   (raw log: {LOGFILE})")
    print("Leave this window open. Press Ctrl+C to stop.")
    threading.Timer(1.0, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
