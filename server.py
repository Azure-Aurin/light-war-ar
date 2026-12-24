import http.server
import json
import math
import os
import re
import socket
import ssl
import subprocess
import threading
import time
import uuid
from urllib.parse import urlparse

HTTP_PORT = 8000
HTTPS_PORT = 8443
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CERT_FILE = os.path.join(BASE_DIR, "cert.pem")
KEY_FILE = os.path.join(BASE_DIR, "key.pem")
CERT_IP_FILE = os.path.join(BASE_DIR, ".cert_ips")
INDEX_FILE = os.path.join(BASE_DIR, "index.html")

LOCK = threading.Lock()
PLAYER_TIMEOUT_SEC = 12.0
SHIELD_SEC = 2.0

ARENA_RADIUS = 18.0
EYE_Y = 1.55
PLAYER_RADIUS = 0.45
HEAD_CENTER_Y = 1.58
HEAD_RADIUS = 0.45
BODY_RADIUS = 0.68
BODY_HEIGHT = 1.55
MAX_SHOT_RANGE = 25.0
BODY_DAMAGE = 25
HEAD_DAMAGE = 40
SHOT_TTL_SEC = 2.0

# Slot 0 faces -Z toward Slot 1; Slot 1 faces +Z toward Slot 0 (7m apart)
SPAWN_SLOTS = [
    (0.0, 3.5, 0.0),
    (0.0, -3.5, math.pi),
]

SERVERS = {
    "s1": {
        "id": "s1",
        "name": "Server 1 · 1v1",
        "mode": "1v1",
        "drones": False,
        "max_players": 2,
        "cooldown": 5,
        "players": {},
        "feed": [],
        "shots": [],
        "next_shot_id": 1,
    },
    "s2": {
        "id": "s2",
        "name": "Server 2",
        "mode": "arena",
        "drones": True,
        "max_players": 16,
        "cooldown": 5,
        "players": {},
        "feed": [],
        "shots": [],
        "next_shot_id": 1,
    },
    "s3": {
        "id": "s3",
        "name": "Server 3",
        "mode": "arena",
        "drones": True,
        "max_players": 16,
        "cooldown": 5,
        "players": {},
        "feed": [],
        "shots": [],
        "next_shot_id": 1,
    },
    "s4": {
        "id": "s4",
        "name": "Server 4",
        "mode": "arena",
        "drones": True,
        "max_players": 16,
        "cooldown": 5,
        "players": {},
        "feed": [],
        "shots": [],
        "next_shot_id": 1,
    },
}


def get_all_local_ips():
    ips = set()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("127."):
            ips.add(ip)
    except OSError:
        pass
    finally:
        s.close()

    for cmd in (["ip", "-4", "-o", "addr", "show"], ["ifconfig"]):
        try:
            out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL)
            for m in re.findall(r"(?:inet\s+)(\d+\.\d+\.\d+\.\d+)", out):
                if not m.startswith("127.") and m != "0.0.0.0":
                    ips.add(m)
        except (OSError, subprocess.CalledProcessError):
            pass

    if not ips:
        ips.add("127.0.0.1")
    return sorted(ips)


def ensure_ssl_cert(ip_list):
    ip_key = ",".join(ip_list)
    saved_key = ""
    if os.path.exists(CERT_IP_FILE):
        try:
            with open(CERT_IP_FILE, "r", encoding="utf-8") as f:
                saved_key = f.read().strip()
        except OSError:
            pass

    if (
        os.path.exists(CERT_FILE)
        and os.path.exists(KEY_FILE)
        and saved_key == ip_key
    ):
        return CERT_FILE, KEY_FILE, None

    san_parts = [f"IP:{ip}" for ip in ip_list]
    if "127.0.0.1" not in ip_list:
        san_parts.append("IP:127.0.0.1")
    san_parts.append("DNS:localhost")
    san = "subjectAltName=" + ",".join(san_parts)
    cn = ip_list[0]

    cmd_san = [
        "openssl", "req", "-x509", "-newkey", "rsa:2048",
        "-keyout", KEY_FILE, "-out", CERT_FILE,
        "-days", "365", "-nodes",
        "-subj", f"/CN={cn}",
        "-addext", san,
    ]
    cmd_plain = [
        "openssl", "req", "-x509", "-newkey", "rsa:2048",
        "-keyout", KEY_FILE, "-out", CERT_FILE,
        "-days", "365", "-nodes",
        "-subj", f"/CN={cn}",
    ]

    for cmd in (cmd_san, cmd_plain):
        try:
            subprocess.run(
                cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            with open(CERT_IP_FILE, "w", encoding="utf-8") as f:
                f.write(ip_key)
            return CERT_FILE, KEY_FILE, None
        except FileNotFoundError:
            return None, None, "openssl not installed (run: pkg install -y openssl-tool)"
        except subprocess.CalledProcessError:
            continue
    return None, None, "openssl failed to generate cert"


def finite_float(val, default=0.0):
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (ValueError, TypeError):
        return default


def clamp_arena_pos(x, z):
    r_max = ARENA_RADIUS - PLAYER_RADIUS
    dist = math.hypot(x, z)
    if dist > r_max and dist > 1e-6:
        scale = r_max / dist
        x *= scale
        z *= scale
    return x, z


def pick_spawn_slot_locked(srv):
    used = {p["slot"] for p in srv["players"].values()}
    if srv["mode"] == "1v1":
        return 0 if 0 not in used else 1
    return len(srv["players"]) % 2


def spawn_coords_for_slot(slot):
    return SPAWN_SLOTS[slot % len(SPAWN_SLOTS)]


def ray_sphere_hit(ox, oy, oz, dx, dy, dz, cx, cy, cz, r, max_t):
    lx = ox - cx
    ly = oy - cy
    lz = oz - cz
    b = 2.0 * (lx * dx + ly * dy + lz * dz)
    c = lx * lx + ly * ly + lz * lz - r * r
    disc = b * b - 4.0 * c
    if disc < 0.0:
        return None
    sq = math.sqrt(disc)
    t1 = (-b - sq) * 0.5
    t2 = (-b + sq) * 0.5
    if 0.0 <= t1 <= max_t:
        return t1
    if t1 < 0.0 and t2 >= 0.0:
        return 0.0
    return None


def ray_cylinder_hit(ox, oy, oz, dx, dy, dz, cx, cz, r, y_min, y_max, max_t):
    lx = ox - cx
    lz = oz - cz
    a = dx * dx + dz * dz
    if a < 1e-8:
        if lx * lx + lz * lz > r * r or abs(dy) < 1e-8:
            return None
        ts = [(y_min - oy) / dy, (y_max - oy) / dy]
        valid = [t for t in ts if 0.0 <= t <= max_t]
        return min(valid) if valid else None

    b = 2.0 * (lx * dx + lz * dz)
    c = lx * lx + lz * lz - r * r
    disc = b * b - 4.0 * a * c
    if disc < 0.0:
        return None
    sq = math.sqrt(disc)
    for t in ((-b - sq) / (2.0 * a), (-b + sq) / (2.0 * a)):
        if 0.0 <= t <= max_t:
            hy = oy + t * dy
            if y_min <= hy <= y_max:
                return t
    return None


def add_feed_locked(srv, text):
    srv["feed"].insert(0, text)
    del srv["feed"][6:]


def record_shot_locked(srv, shooter_id, start, end, color):
    sid = srv["next_shot_id"]
    srv["next_shot_id"] += 1
    srv["shots"].append({
        "id": sid,
        "by": shooter_id,
        "from": [round(v, 2) for v in start],
        "to": [round(v, 2) for v in end],
        "color": color,
        "at": time.time(),
    })
    if len(srv["shots"]) > 16:
        del srv["shots"][:-16]


def respawn_check_locked(p, now):
    if p["dead_until"] > 0.0 and now >= p["dead_until"]:
        sx, sz, syaw = spawn_coords_for_slot(p["slot"])
        p["dead_until"] = 0.0
        p["hp"] = 100
        p["x"] = sx
        p["z"] = sz
        p["yaw"] = syaw
        p["spawn_seq"] += 1
        p["shield_until"] = now + SHIELD_SEC
        p["last_hit_by"] = ""


def prune_locked(srv, now):
    stale = [
        pid for pid, p in srv["players"].items()
        if now - p["last_seen"] > PLAYER_TIMEOUT_SEC
    ]
    for pid in stale:
        name = srv["players"][pid]["name"]
        del srv["players"][pid]
        add_feed_locked(srv, f"{name} disconnected")
    for p in srv["players"].values():
        respawn_check_locked(p, now)
    srv["shots"] = [s for s in srv["shots"] if now - s["at"] <= SHOT_TTL_SEC]


def update_player_pos_locked(p, pos):
    if not isinstance(pos, dict) or p["dead_until"] > 0.0:
        return
    nx = finite_float(pos.get("x"), p["x"])
    nz = finite_float(pos.get("z"), p["z"])
    nyaw = finite_float(pos.get("yaw"), p["yaw"])
    try:
        steps = max(p["steps"], int(pos.get("steps", p["steps"])))
    except (ValueError, TypeError):
        steps = p["steps"]

    dx = nx - p["x"]
    dz = nz - p["z"]
    step = math.hypot(dx, dz)
    if step > 5.0:
        nx = p["x"] + dx * (5.0 / step)
        nz = p["z"] + dz * (5.0 / step)

    nx, nz = clamp_arena_pos(nx, nz)
    p["x"] = nx
    p["z"] = nz
    p["yaw"] = nyaw
    p["steps"] = steps


def resolve_3d_shot_locked(srv, shooter, dir_vec, now):
    ox, oy, oz = shooter["x"], EYE_Y, shooter["z"]
    if not isinstance(dir_vec, list) or len(dir_vec) != 3:
        return {"hit": False, "reason": "bad_dir"}

    dx = finite_float(dir_vec[0], 0.0)
    dy = finite_float(dir_vec[1], 0.0)
    dz = finite_float(dir_vec[2], -1.0)
    mag = math.sqrt(dx * dx + dy * dy + dz * dz)
    if mag < 1e-6:
        return {"hit": False, "reason": "bad_dir"}
    dx, dy, dz = dx / mag, dy / mag, dz / mag

    best_t = MAX_SHOT_RANGE
    best_target = None
    best_part = "body"
    shielded_hit = False

    for target in srv["players"].values():
        if target["id"] == shooter["id"] or target["dead_until"] > 0.0:
            continue

        th = ray_sphere_hit(
            ox, oy, oz, dx, dy, dz,
            target["x"], HEAD_CENTER_Y, target["z"], HEAD_RADIUS, best_t
        )
        tb = ray_cylinder_hit(
            ox, oy, oz, dx, dy, dz,
            target["x"], target["z"], BODY_RADIUS, 0.0, BODY_HEIGHT, best_t
        )

        if th is not None and (tb is None or th <= tb):
            if th < best_t:
                if now < target["shield_until"]:
                    shielded_hit = True
                    best_t = th
                    best_target = None
                else:
                    best_t = th
                    best_target = target
                    best_part = "head"
        elif tb is not None and tb < best_t:
            if now < target["shield_until"]:
                shielded_hit = True
                best_t = tb
                best_target = None
            else:
                best_t = tb
                best_target = target
                best_part = "body"

    end = [ox + dx * best_t, oy + dy * best_t, oz + dz * best_t]
    start = [ox, oy - 0.18, oz]
    record_shot_locked(srv, shooter["id"], start, end, "magenta")

    if best_target is not None:
        dmg = HEAD_DAMAGE if best_part == "head" else BODY_DAMAGE
        best_target["hp"] = max(0, best_target["hp"] - dmg)
        best_target["last_hit_by"] = shooter["name"]
        killed = False
        if best_target["hp"] <= 0:
            killed = True
            best_target["deaths"] += 1
            best_target["dead_until"] = now + srv["cooldown"]
            shooter["kills"] += 1
            shooter["score"] += 250
            add_feed_locked(srv, f"{shooter['name']} eliminated {best_target['name']}")
        return {
            "hit": True,
            "reason": "hit",
            "part": best_part,
            "damage": dmg,
            "killed": killed,
            "target": best_target["name"],
            "end": [round(v, 2) for v in end],
        }

    if shielded_hit:
        return {"hit": False, "reason": "shield", "end": [round(v, 2) for v in end]}
    return {"hit": False, "reason": "miss", "end": [round(v, 2) for v in end]}


def resolve_live_shot_locked(srv, shooter, ev, now):
    if srv["mode"] != "1v1":
        return {"hit": False, "reason": "miss"}
    conf = finite_float(ev.get("confidence"), 0.0)
    if conf < 0.18:
        return {"hit": False, "reason": "no_lock"}

    others = [t for t in srv["players"].values() if t["id"] != shooter["id"]]
    if not others:
        return {"hit": False, "reason": "no_target"}
    target = others[0]
    if target["dead_until"] > 0.0:
        return {"hit": False, "reason": "dead"}
    if now < target["shield_until"]:
        return {"hit": False, "reason": "shield"}

    crit = bool(ev.get("crit")) and conf >= 0.48
    dmg = HEAD_DAMAGE if crit else BODY_DAMAGE
    target["hp"] = max(0, target["hp"] - dmg)
    target["last_hit_by"] = shooter["name"]
    killed = False
    if target["hp"] <= 0:
        killed = True
        target["deaths"] += 1
        target["dead_until"] = now + srv["cooldown"]
        shooter["kills"] += 1
        shooter["score"] += 250
        add_feed_locked(srv, f"{shooter['name']} eliminated {target['name']}")
    return {
        "hit": True,
        "reason": "hit",
        "part": "head" if crit else "body",
        "damage": dmg,
        "killed": killed,
        "target": target["name"],
    }


def apply_event_locked(srv, p, ev, now):
    etype = ev.get("type")
    alive = p["dead_until"] <= 0.0

    if etype == "drone_kill" and alive and srv["drones"]:
        try:
            pts = max(0, min(int(ev.get("points", 100)), 2500))
        except (ValueError, TypeError):
            pts = 100
        p["score"] += pts
        p["kills"] += 1
        return None

    if etype == "self_damage" and alive and srv["drones"] and now >= p["shield_until"]:
        try:
            amt = max(1, min(int(ev.get("amount", 20)), 100))
        except (ValueError, TypeError):
            amt = 20
        source = str(ev.get("source", "DRONE"))[:16]
        p["hp"] = max(0, p["hp"] - amt)
        p["last_hit_by"] = source
        if p["hp"] <= 0:
            p["deaths"] += 1
            p["dead_until"] = now + srv["cooldown"]
            add_feed_locked(srv, f"{source} eliminated {p['name']}")
        return None

    if etype == "shoot_3d" and alive:
        if now - p["last_shot"] < 0.14:
            return None
        p["last_shot"] = now
        return resolve_3d_shot_locked(srv, p, ev.get("dir"), now)

    if etype == "shoot_live" and alive:
        if now - p["last_shot"] < 0.16:
            return None
        p["last_shot"] = now
        return resolve_live_shot_locked(srv, p, ev, now)

    return None


def build_room_state_locked(srv, player_id, now, shot_result=None):
    prune_locked(srv, now)
    me = srv["players"].get(player_id)
    if not me:
        return None

    board = []
    for p in srv["players"].values():
        dead_for = max(0.0, round(p["dead_until"] - now, 2))
        board.append({
            "id": p["id"],
            "name": p["name"],
            "slot": p["slot"],
            "x": round(p["x"], 3),
            "z": round(p["z"], 3),
            "yaw": round(p["yaw"], 3),
            "steps": p["steps"],
            "score": p["score"],
            "kills": p["kills"],
            "deaths": p["deaths"],
            "hp": p["hp"],
            "alive": dead_for <= 0.0,
            "dead_for": dead_for,
            "shield": now < p["shield_until"],
        })
    board.sort(key=lambda x: (x["kills"], x["score"], -x["deaths"]), reverse=True)

    return {
        "server_time": now,
        "server": {
            "id": srv["id"],
            "name": srv["name"],
            "mode": srv["mode"],
            "drones": srv["drones"],
            "cooldown": srv["cooldown"],
            "max_players": srv["max_players"],
        },
        "you": {
            "id": me["id"],
            "name": me["name"],
            "slot": me["slot"],
            "x": round(me["x"], 3),
            "z": round(me["z"], 3),
            "yaw": round(me["yaw"], 3),
            "steps": me["steps"],
            "spawn_seq": me["spawn_seq"],
            "hp": me["hp"],
            "score": me["score"],
            "kills": me["kills"],
            "deaths": me["deaths"],
            "dead_for": max(0.0, round(me["dead_until"] - now, 2)),
            "shield_for": max(0.0, round(me["shield_until"] - now, 2)),
            "last_hit_by": me["last_hit_by"],
        },
        "players": board,
        "feed": list(srv["feed"]),
        "shots": list(srv["shots"]),
        "shot_result": shot_result,
    }


class ReuseHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class LightWarHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send_json(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 16384:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    def do_GET(self):
        path = urlparse(self.path).path

        if path in ("/", "/index.html"):
            try:
                with open(INDEX_FILE, "rb") as f:
                    body = f.read()
            except OSError:
                self.send_json(404, {"error": "index.html missing"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Permissions-Policy",
                "camera=(self), gyroscope=(self), accelerometer=(self), magnetometer=(self), xr-spatial-tracking=(self)",
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return

        if path == "/api/servers":
            now = time.time()
            with LOCK:
                out = []
                for srv in SERVERS.values():
                    prune_locked(srv, now)
                    out.append({
                        "id": srv["id"],
                        "name": srv["name"],
                        "mode": srv["mode"],
                        "drones": srv["drones"],
                        "players": len(srv["players"]),
                        "max_players": srv["max_players"],
                        "cooldown": srv["cooldown"],
                    })
            self.send_json(200, {"servers": out})
            return

        self.send_json(404, {"error": "not_found"})

    def do_POST(self):
        path = urlparse(self.path).path
        data = self.read_json()
        now = time.time()

        if path == "/api/join":
            server_id = str(data.get("server_id", ""))
            clean_name = str(data.get("name", "Agent")).strip()[:16] or "Agent"
            with LOCK:
                srv = SERVERS.get(server_id)
                if not srv:
                    self.send_json(404, {"error": "server_not_found"})
                    return
                prune_locked(srv, now)
                if len(srv["players"]) >= srv["max_players"]:
                    self.send_json(409, {"error": "server_full"})
                    return
                slot = pick_spawn_slot_locked(srv)
                sx, sz, syaw = spawn_coords_for_slot(slot)
                pid = uuid.uuid4().hex[:10]
                srv["players"][pid] = {
                    "id": pid,
                    "name": clean_name,
                    "slot": slot,
                    "x": sx,
                    "z": sz,
                    "yaw": syaw,
                    "steps": 0,
                    "spawn_seq": 1,
                    "hp": 100,
                    "score": 0,
                    "kills": 0,
                    "deaths": 0,
                    "dead_until": 0.0,
                    "shield_until": now + SHIELD_SEC,
                    "last_seen": now,
                    "last_hit_by": "",
                    "last_shot": 0.0,
                }
                add_feed_locked(srv, f"{clean_name} joined")
                state = build_room_state_locked(srv, pid, now)
            print(f"[+] {clean_name} -> {srv['name']} (slot {slot})")
            self.send_json(200, state)
            return

        if path == "/api/sync":
            server_id = str(data.get("server_id", ""))
            pid = str(data.get("player_id", ""))
            with LOCK:
                srv = SERVERS.get(server_id)
                if not srv:
                    self.send_json(404, {"error": "server_not_found"})
                    return
                prune_locked(srv, now)
                p = srv["players"].get(pid)
                if not p:
                    self.send_json(404, {"error": "player_not_found"})
                    return
                p["last_seen"] = now
                respawn_check_locked(p, now)
                update_player_pos_locked(p, data.get("pos"))
                shot_result = None
                ev = data.get("event")
                if isinstance(ev, dict):
                    shot_result = apply_event_locked(srv, p, ev, now)
                state = build_room_state_locked(srv, pid, now, shot_result=shot_result)
            self.send_json(200, state)
            return

        if path == "/api/leave":
            server_id = str(data.get("server_id", ""))
            pid = str(data.get("player_id", ""))
            with LOCK:
                srv = SERVERS.get(server_id)
                if srv:
                    removed = srv["players"].pop(pid, None)
                    if removed:
                        add_feed_locked(srv, f"{removed['name']} left")
                        print(f"[-] {removed['name']} left {srv['name']}")
            self.send_json(200, {"ok": True})
            return

        self.send_json(404, {"error": "not_found"})


def run_server(httpd, label):
    try:
        httpd.serve_forever()
    except Exception as exc:
        print(f"[!] {label} stopped: {exc}")


def main():
    ip_list = get_all_local_ips()
    http_srv = ReuseHTTPServer(("0.0.0.0", HTTP_PORT), LightWarHandler)
    threads = [threading.Thread(target=run_server, args=(http_srv, "HTTP"), daemon=True)]

    cert_path, key_path, ssl_err = ensure_ssl_cert(ip_list)
    https_srv = None
    if cert_path and key_path:
        https_srv = ReuseHTTPServer(("0.0.0.0", HTTPS_PORT), LightWarHandler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)
        https_srv.socket = ctx.wrap_socket(https_srv.socket, server_side=True)
        threads.append(threading.Thread(target=run_server, args=(https_srv, "HTTPS"), daemon=True))

    for t in threads:
        t.start()

    print("=" * 52)
    print("  LIGHT WAR AR — REAL MOVEMENT (6DoF + STEP TRACK)")
    print("=" * 52)
    print(f"  This phone (F41)   : http://localhost:{HTTP_PORT}")
    if https_srv:
        for ip in ip_list:
            print(f"  Other phone HTTPS  : https://{ip}:{HTTPS_PORT}")
        print(f"  Fallback HTTP      : http://{ip_list[0]}:{HTTP_PORT}")
    else:
        print(f"  [!] HTTPS OFF      : {ssl_err}")
        for ip in ip_list:
            print(f"  Other phone HTTP   : http://{ip}:{HTTP_PORT}")
    print("  Server 1           : 1v1 PvP · No Drones · Real Move")
    print("  Servers 2-4        : Drones · Infinite Lives · 5s CD")
    print("  Press Ctrl+C to stop.")
    print("=" * 52)

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\nStopping server...")
        http_srv.shutdown()
        if https_srv:
            https_srv.shutdown()


if __name__ == "__main__":
    main()

