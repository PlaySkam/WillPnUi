import collections
import contextlib
import copy
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time

from . import config, release
from .util import Error, atomic_write, log, now, run

xray_log = logging.getLogger("willpn.xray")


def split_users(conf):
    shape = copy.deepcopy(conf)
    users = {}
    for inbound in shape["inbounds"]:
        for client in inbound["settings"]["clients"]:
            users[(inbound["tag"], client["email"])] = client
        inbound["settings"]["clients"] = []
    return shape, users


class Core:
    def __init__(self, data, db, settings, certs, on_stats):
        self.data = data
        self.bin = data / "bin" / "xray"
        self.config_path = data / "xray.json"
        self.db = db
        self.settings = settings
        self.certs = certs
        self.on_stats = on_stats
        self.lock = threading.RLock()
        self.update_lock = threading.Lock()
        self.logs = collections.deque(maxlen=2000)
        self.proc = None
        self.api_port = 0
        self.running = None
        self.started_at = None
        self.retry_at = 0
        self.last_error = None
        self.closing = False

    def alive(self):
        proc = self.proc
        return bool(proc and proc.poll() is None)

    def version(self, binary=None):
        try:
            match = re.search(r"Xray (\d+\.\d+\.\d+)", run([binary or self.bin, "version"]))
        except Error:
            return None
        return "v" + match.group(1) if match else None

    def make_config(self):
        return config.build(self.db, self.settings(), self.api_port or 10085, self.certs.cert, self.certs.key)

    def validate(self, binary=None):
        conf = self.make_config()
        fd, path = tempfile.mkstemp(dir=str(self.data), prefix=".check-", suffix=".json")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(conf, f)
            try:
                run([binary or self.bin, "run", "-test", "-c", path])
            except Error as e:
                raise Error("Xray rejected the config: {}".format(e), 422) from e
        finally:
            os.unlink(path)

    def api(self, command, *args, stdin=None):
        server = "--server=127.0.0.1:{}".format(self.api_port)
        return run([self.bin, "api", command, server] + list(args), timeout=15, stdin=stdin)

    def _read_logs(self, proc):
        for raw in proc.stdout:
            line = raw.rstrip()
            self.logs.append(line)
            xray_log.info(line)

    def _stop(self):
        proc = self.proc
        if self.alive():
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)
        self.proc = self.running = self.started_at = None

    def _start(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.api_port = s.getsockname()[1]
        stamp = self.certs.stamp()
        conf = self.make_config()
        atomic_write(self.config_path, json.dumps(conf, indent=2))

        proc = subprocess.Popen([str(self.bin), "run", "-c", str(self.config_path)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                universal_newlines=True, errors="replace")
        self.proc = proc
        threading.Thread(target=self._read_logs, args=(proc,), daemon=True).start()

        deadline = time.monotonic() + 15
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", self.api_port), timeout=1).close()
            except OSError:
                time.sleep(0.1)
                continue
            time.sleep(0.3)
            if proc.poll() is None:
                self.running = split_users(conf) + (stamp,)
                self.started_at = now()
                self.last_error = None
                log("Xray {} started, pid {}".format(self.version() or "", proc.pid))
                return
        time.sleep(0.1)
        self._stop()
        raise Error("Xray did not start: " + " | ".join(list(self.logs)[-4:]), 502)

    def _hot_add(self, conf, added):
        patch = []
        for inbound in copy.deepcopy(conf["inbounds"]):
            clients = [c for c in inbound["settings"]["clients"] if (inbound["tag"], c["email"]) in added]
            if clients:
                inbound["settings"]["clients"] = clients
                patch.append(inbound)
        try:
            out = self.api("adu", "stdin:", stdin=json.dumps({"inbounds": patch}))
        except Error as e:
            log("hot add failed, restarting: {}".format(e), logging.WARNING)
            return False
        return "Added {} user(s) in total.".format(len(added)) in out

    def apply(self, force=False):
        with self.lock:
            if self.closing:
                return False
            try:
                if not self.db.get("core_enabled", True):
                    if self.alive():
                        self.collect()
                        self._stop()
                    self.last_error = None
                    return True
                if self.alive() and self.running and not force:
                    conf = self.make_config()
                    shape, users = split_users(conf)
                    stamp = self.certs.stamp()
                    old_shape, old_users, old_stamp = self.running
                    same = shape == old_shape and stamp == old_stamp
                    if same and all(users.get(k) == v for k, v in old_users.items()):
                        added = set(users) - set(old_users)
                        if not added:
                            return True
                        if self._hot_add(conf, added):
                            self.running = (shape, users, stamp)
                            return True
                if self.alive():
                    self.collect()
                self._stop()
                self._start()
                return True
            except Exception as e:
                self.last_error = str(e)
                self.retry_at = time.monotonic() + 10
                log("core: {}".format(e), logging.ERROR)
                return False

    def collect(self):
        with self.lock:
            if not self.alive():
                return
            try:
                stats = json.loads(self.api("statsquery", "-reset") or "{}").get("stat", [])
            except (Error, ValueError) as e:
                log("stats: {}".format(e), logging.WARNING)
                return
            totals = {"user": {}, "inbound": {}}
            for item in stats:
                parts = item.get("name", "").split(">>>")
                value = int(item.get("value", 0))
                if value <= 0 or len(parts) != 4 or parts[0] not in totals or parts[2] != "traffic":
                    continue
                match = re.fullmatch(r"(?:u|in)(\d+)", parts[1])
                if match:
                    row = totals[parts[0]].setdefault(int(match.group(1)), [0, 0])
                    row[0 if parts[3] == "uplink" else 1] += value
            self.on_stats(totals["user"], totals["inbound"])

    def online(self):
        with self.lock:
            if not self.alive():
                return {}
            try:
                rows = json.loads(self.api("statsonlineiplist", "-all") or "{}").get("users", [])
            except (Error, ValueError) as e:
                log("online: {}".format(e), logging.WARNING)
                return {}
        out = {}
        for row in rows:
            match = re.fullmatch(r"u(\d+)", row.get("email", ""))
            if match:
                out[int(match.group(1))] = {i["ip"]: int(i.get("lastSeen", 0)) for i in row.get("ips", [])}
        return out

    def watchdog(self):
        if self.closing or self.alive() or time.monotonic() < self.retry_at:
            return
        if self.db.get("core_enabled", True):
            with self.lock:
                if not self.alive():
                    log("Xray is not running, starting it", logging.WARNING)
                    self.apply()

    def status(self):
        proc = self.proc
        alive = self.alive()
        return {
            "enabled": self.db.get("core_enabled", True),
            "running": alive,
            "version": self.version(),
            "pid": proc.pid if alive and proc else None,
            "started_at": self.started_at,
            "last_error": self.last_error,
            "update": self.db.get("update_state", {}),
        }

    @contextlib.contextmanager
    def _exclusive_update(self):
        if not self.update_lock.acquire(False):
            raise Error("another update is running", 409)
        try:
            yield
        finally:
            self.update_lock.release()

    def check_update(self):
        current, newest = self.version(), release.latest(release.XRAY)
        return {"current": current, "latest": newest,
                "update_available": release.version_tuple(newest) > release.version_tuple(current)}

    def update(self, tag=None, automatic=False):
        with self._exclusive_update():
            state = self.db.get("update_state", {})
            state.update(checked_at=now(), error=None)
            try:
                wanted = tag or release.latest(release.XRAY)
                state["latest"] = wanted
                current = self.version()
                newer = release.version_tuple(wanted) > release.version_tuple(current)
                skip = automatic and wanted in state.get("failed", [])
                if wanted == current or skip or (not tag and not newer):
                    return {"updated": False, "version": current}

                candidate = self.bin.with_name("xray.new")
                atomic_write(candidate, release.xray_binary(wanted), 0o700)
                try:
                    if self.version(candidate) != wanted:
                        raise Error("the downloaded binary reports another version", 502)
                    self.validate(candidate)
                    self._swap(candidate)
                except Error:
                    state["failed"] = (state.get("failed", []) + [wanted])[-20:]
                    raise
                state["updated_at"] = now()
                state["failed"] = [v for v in state.get("failed", []) if v != wanted]
                self.db.event("core.updated", previous=current, version=wanted)
                log("Xray updated from {} to {}".format(current, wanted))
                return {"updated": True, "previous": current, "version": wanted}
            except Exception as e:
                state["error"] = str(e)
                self.db.event("core.update_failed", error=str(e))
                log("Xray update failed: {}".format(e), logging.WARNING)
                raise
            finally:
                self.db.set("update_state", state)

    def _swap(self, candidate):
        previous = self.bin.with_name("xray.prev")
        backup = self.bin.with_name("xray.backup")
        with self.lock:
            shutil.copy2(str(self.bin), str(backup))
            os.replace(str(candidate), str(self.bin))
            if self.apply(force=True):
                os.replace(str(backup), str(previous))
                return
            error = self.last_error
            os.replace(str(backup), str(self.bin))
            self.apply(force=True)
        raise Error("the new core failed and was rolled back: {}".format(error), 502)

    def rollback(self):
        with self._exclusive_update():
            previous = self.bin.with_name("xray.prev")
            if not previous.exists():
                raise Error("no previous version", 409)
            candidate = self.bin.with_name("xray.new")
            shutil.copy2(str(previous), str(candidate))
            self.validate(candidate)
            bad = self.version()
            self._swap(candidate)
            state = self.db.get("update_state", {})
            state["failed"] = (state.get("failed", []) + [bad])[-20:]
            self.db.set("update_state", state)
            self.db.event("core.rollback", previous=bad, version=self.version())
            return {"previous": bad, "version": self.version()}

    def shutdown(self):
        with self.lock:
            self.closing = True
            self.collect()
            self._stop()
