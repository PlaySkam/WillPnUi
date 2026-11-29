import logging
import threading
import time

from .util import Error

security = logging.getLogger("willpn.security")
TRUSTED = ("127.0.0.1", "::1")


class Guard:
    def __init__(self, rate=10.0, burst=40, max_fails=10, fail_window=600, ban_time=1800, max_tracked=50000):
        self.rate = rate
        self.burst = burst
        self.max_fails = max_fails
        self.fail_window = fail_window
        self.ban_time = ban_time
        self.max_tracked = max_tracked
        self.lock = threading.Lock()
        self.buckets = {}
        self.fails = {}
        self.bans = {}
        self.dropped = 0
        self.banned_total = 0
        self.last_prune = time.monotonic()

    @staticmethod
    def trusted(ip):
        return ip in TRUSTED

    def allow(self, ip):
        if self.trusted(ip):
            return True
        t = time.monotonic()
        with self.lock:
            self._prune(t)
            ban = self.bans.get(ip)
            if ban:
                if ban[0] > t:
                    self.dropped += 1
                    return False
                del self.bans[ip]
            tokens, last = self.buckets.get(ip, (self.burst, t))
            tokens = min(self.burst, tokens + (t - last) * self.rate)
            if tokens >= 1:
                self.buckets[ip] = (tokens - 1, t)
                return True
            self.buckets[ip] = (tokens, t)
            self.dropped += 1
        self.fail(ip, "connection flood", 0.05)
        return False

    def fail(self, ip, reason, weight=1.0):
        if self.trusted(ip):
            return
        t = time.monotonic()
        with self.lock:
            if ip in self.bans:
                return
            score, first = self.fails.get(ip, (0.0, t))
            if t - first > self.fail_window:
                score, first = 0.0, t
            score += weight
            if score < self.max_fails:
                self.fails[ip] = (score, first)
                return
            self.fails.pop(ip, None)
            self._ban(ip, self.ban_time, reason, t)
        security.warning("banned %s for %d min: %s", ip, self.ban_time // 60, reason)

    def ban(self, ip, seconds, reason):
        if self.trusted(ip):
            raise Error("a local address cannot be banned", 422)
        with self.lock:
            self._ban(ip, seconds, reason, time.monotonic())
        security.warning("banned %s for %d min: %s", ip, seconds // 60, reason)

    def unban(self, ip):
        with self.lock:
            found = self.bans.pop(ip, None)
            self.fails.pop(ip, None)
            self.buckets.pop(ip, None)
        if found:
            security.warning("unbanned %s", ip)
        return bool(found)

    def _ban(self, ip, seconds, reason, t):
        if len(self.bans) >= self.max_tracked:
            oldest = min(self.bans, key=lambda key: self.bans[key][0])
            del self.bans[oldest]
        self.bans[ip] = (t + seconds, reason)
        self.buckets.pop(ip, None)
        self.banned_total += 1

    def _prune(self, t, force=False):
        if not force and t - self.last_prune < 60 and len(self.buckets) < self.max_tracked:
            return
        self.last_prune = t
        idle = self.burst / self.rate
        self.buckets = {ip: v for ip, v in self.buckets.items() if t - v[1] < idle}
        self.fails = {ip: v for ip, v in self.fails.items() if t - v[1] <= self.fail_window}
        self.bans = {ip: v for ip, v in self.bans.items() if v[0] > t}
        if len(self.buckets) >= self.max_tracked:
            self.buckets.clear()
        if len(self.fails) >= self.max_tracked:
            self.fails.clear()

    def state(self):
        t = time.monotonic()
        with self.lock:
            self._prune(t, force=True)
            banned = sorted(({"ip": ip, "seconds_left": int(until - t), "reason": reason}
                             for ip, (until, reason) in self.bans.items()), key=lambda x: -x["seconds_left"])
            return {
                "banned": banned,
                "banned_total": self.banned_total,
                "dropped_connections": self.dropped,
                "watched_ips": len(self.fails),
                "limits": {
                    "connections_per_second": self.rate,
                    "burst": self.burst,
                    "fails_before_ban": self.max_fails,
                    "fail_window_seconds": self.fail_window,
                    "ban_seconds": self.ban_time,
                },
            }
