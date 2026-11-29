import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path

from . import config, reality, release, schema
from .certs import Certs
from .core import Core
from .db import DB
from .guard import Guard
from .util import Error, atomic_write, log, now, port_free

DATA = "/var/lib/willpn"
API_PORTS = (2087, 12087, 22087)
PRESETS = (
    ("vless-reality", "Vless", (443, 4443, 14443)),
    ("vless-xhttp-reality", "Vless+XHTTP", (2053, 12053, 22053)),
    ("vless-tls", "Vless+TLS⭐", (8443, 18443, 28443)),
    ("hysteria2", " Hysteria - WiFi", (443, 4443, 14443)),
)


def new_token():
    return "wpn_" + secrets.token_urlsafe(64)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class App:
    def __init__(self, data=None):
        self.data = Path(data or os.environ.get("WILLPN_DATA", DATA))
        for path in (self.data, self.data / "bin", self.data / "tls"):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = DB(self.data / "willpn.db")
        self.certs = Certs(self.data, self.db, lambda: self.settings()["host"])
        self.core = Core(self.data, self.db, self.settings, self.certs, self.save_stats)
        self.guard = Guard()
        self.stop = threading.Event()
        self.started_at = now()
        self.online = {}

    def settings(self):
        result = dict(schema.DEFAULTS)
        result.update(self.db.get("settings", {}))
        return result

    def api_allowed(self, ip):
        networks = self.settings()["api_allow_ips"]
        if not networks or self.guard.trusted(ip):
            return True
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            return False
        return any(address in ipaddress.ip_network(network) for network in networks)

    def initialize(self, host=None, api_port=None, flag=None):
        release.install_first_xray(self.data / "bin")
        if not self.db.get("token"):
            self.db.set("token", new_token())

        previous = self.settings()["host"]
        if host:
            host = schema.SETTINGS["host"].clean("host", host)
            if host != previous:
                stored = self.db.get("settings", {})
                stored["host"] = host
                self.db.set("settings", stored)
                self.certs.self_signed()
        self.certs.ensure()

        if api_port and api_port != self.db.get("api_port"):
            used = [80] + [row["port"] for row in self.db.all("SELECT kind,port FROM inbounds")
                           if config.proto(row["kind"]) == "tcp"]
            if api_port in used or not port_free(api_port, "tcp"):
                raise Error("port {} is already used".format(api_port))
            self.db.set("api_port", api_port)
        elif not self.db.get("api_port"):
            free = [p for p in API_PORTS if port_free(p, "tcp")]
            if not free:
                raise Error("no free port for the API, use --port")
            self.db.set("api_port", free[0])

        if not self.db.get("initialized"):
            self._create_presets("🇳🇱" if flag is None else flag)
        self.write_ports()

    def _create_presets(self, flag):
        site = reality.best()
        taken = {("tcp", self.db.get("api_port")), ("tcp", 80)}
        rows = []
        for sort, (kind, name, ports) in enumerate(PRESETS):
            proto = config.proto(kind)
            port = next((p for p in ports if (proto, p) not in taken and port_free(p, proto)), None)
            if port is None:
                raise Error("no free port for " + name)
            taken.add((proto, port))
            rows.append({
                "kind": kind, "name": (flag + name).strip(), "port": port, "sort": sort,
                "created_at": now(), "options": json.dumps(self.new_options(kind, site)),
            })
        with self.db.tx():
            for row in rows:
                self.db.insert("inbounds", row)
            self.db.set("initialized", True)
            self.core.validate()

    def new_options(self, kind, site=None):
        options = {}
        if kind != "hysteria2":
            options["fingerprint"] = "chrome"
        if "xhttp" in kind:
            options.update(path="/" + secrets.token_hex(8), mode="auto")
        if kind.endswith("reality"):
            site = site or reality.best()
            options.update(sni=site, target=site + ":443", **reality.new_keys(self.core.bin))
        return options

    def write_ports(self):
        with self.db.lock:
            ports = {"80/tcp", "{}/tcp".format(self.db.get("api_port", API_PORTS[0]))}
            for row in self.db.all("SELECT kind,port FROM inbounds WHERE enabled=1"):
                ports.add("{}/{}".format(row["port"], config.proto(row["kind"])))
            text = "\n".join(sorted(ports)) + "\n"
            path = self.data / "ports"
            if not path.exists() or path.read_text() != text:
                atomic_write(path, text)

    def authenticate(self, token):
        if not token or len(token) > 200:
            return None
        hashed = token_hash(token)
        main = self.db.get("token")
        if main and hmac.compare_digest(token_hash(main), hashed):
            return "owner"
        row = self.db.one("SELECT scope,expires_at FROM tokens WHERE hash=?", (hashed,))
        if row and (row["expires_at"] is None or row["expires_at"] > now()):
            return row["scope"]
        return None

    def save_stats(self, users, inbounds):
        at = now()
        day = time.strftime("%Y-%m-%d", time.gmtime(at))
        with self.db.tx():
            for uid, (up, down) in users.items():
                if not self.db.one("SELECT id FROM users WHERE id=?", (uid,)):
                    continue
                self.db.execute("UPDATE users SET up=up+?, down=down+?, online_at=? WHERE id=?",
                                (up, down, at, uid))
                self.db.execute("INSERT OR IGNORE INTO traffic (day,user_id) VALUES (?,?)", (day, uid))
                self.db.execute("UPDATE traffic SET up=up+?, down=down+? WHERE day=? AND user_id=?",
                                (up, down, day, uid))
            for iid, (up, down) in inbounds.items():
                self.db.execute("UPDATE inbounds SET up=up+?, down=down+? WHERE id=?", (up, down, iid))

    def reset_periods(self):
        at = now()
        with self.db.tx():
            due = self.db.all("SELECT id,reset_days,next_reset_at FROM users "
                              "WHERE reset_days>0 AND next_reset_at<=?", (at,))
            for user in due:
                period = user["reset_days"] * 86400
                missed = (at - user["next_reset_at"]) // period + 1
                self.db.update("users", user["id"], {
                    "up": 0, "down": 0, "next_reset_at": user["next_reset_at"] + missed * period})
                self.db.event("user.period_reset", id=user["id"])

    def stats_job(self):
        self.write_ports()
        self.core.collect()
        self.online = self.core.online()
        self.reset_periods()
        if self.core.alive():
            self.core.apply()

    def cert_job(self):
        if self.certs.due() and self.certs.renew():
            self.core.apply()

    def update_job(self):
        settings = self.settings()
        state = self.db.get("update_state", {})
        wait = settings["update_interval_hours"] * 3600
        if state.get("error"):
            wait = min(wait, 3600)
        if settings["auto_update"] and now() - state.get("checked_at", 0) >= wait:
            self.core.update(automatic=True)

    def cleanup_job(self):
        oldest = time.strftime("%Y-%m-%d", time.gmtime(now() - 400 * 86400))
        with self.db.tx():
            self.db.execute("DELETE FROM traffic WHERE day<?", (oldest,))
            self.db.execute("DELETE FROM events WHERE id<=(SELECT COALESCE(MAX(id),0)-5000 FROM events)")

    def _repeat(self, interval, job):
        while not self.stop.is_set():
            try:
                job()
            except Exception as e:
                log("{}: {}".format(job.__name__, e), logging.ERROR)
            self.stop.wait(interval)

    def start(self):
        self.core.apply()
        jobs = ((3, self.core.watchdog), (10, self.stats_job), (30, self.cert_job),
                (300, self.update_job), (86400, self.cleanup_job))
        for interval, job in jobs:
            threading.Thread(target=self._repeat, args=(interval, job), daemon=True).start()

    def close(self):
        self.stop.set()
        self.core.shutdown()
