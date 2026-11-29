import hashlib
import ipaddress
import logging
import os
import re
import shutil
import ssl
import tempfile
import threading
import time

from . import release
from .util import Error, atomic_write, log, now, run

DIRECTORY = "https://acme-v02.api.letsencrypt.org/directory"
CHECK_EVERY = 6 * 3600
RETRY_AFTER = 3600


class Certs:
    def __init__(self, data, db, host):
        self.data = data
        self.dir = data / "tls"
        self.cert = self.dir / "fullchain.pem"
        self.key = self.dir / "key.pem"
        self.db = db
        self.host = host
        self.lock = threading.RLock()
        self.server_context = None
        self.next_check = 0

    def state(self):
        return self.db.get("cert_state", {})

    def stamp(self):
        return self.state().get("stamp")

    def fingerprint(self):
        pem = self.cert.read_text()
        end = "-----END CERTIFICATE-----"
        first = pem[pem.index("-----BEGIN CERTIFICATE-----"):pem.index(end) + len(end)]
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert(first)).hexdigest()

    def link_info(self):
        host, state = self.host(), self.state()
        trusted = state.get("mode") == "letsencrypt" and state.get("host") == host
        return host, None if trusted else state.get("sha256")

    def _install(self, cert, key, mode, host):
        with self.lock:
            with tempfile.TemporaryDirectory(dir=str(self.data)) as tmp:
                cert_path, key_path = os.path.join(tmp, "cert"), os.path.join(tmp, "key")
                atomic_write(cert_path, cert)
                atomic_write(key_path, key)
                try:
                    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert_path, key_path, password="")
                except (OSError, ValueError) as e:
                    raise Error("invalid certificate or key: {}".format(e), 422) from e
                enddate = run(["openssl", "x509", "-noout", "-enddate", "-in", cert_path])
            expires_at = int(ssl.cert_time_to_seconds(re.search(r"notAfter=(.+)", enddate).group(1).strip()))
            if expires_at <= now():
                raise Error("the certificate has expired", 422)

            atomic_write(self.key, key)
            atomic_write(self.cert, cert)
            old = self.state()
            fingerprint = self.fingerprint()
            keep_stamp = (mode == "letsencrypt" and old.get("mode") == mode and old.get("host") == host
                          and old.get("expires_at", 0) > now() + 2 * 3600)
            self.db.set("cert_state", {
                "mode": mode,
                "host": host,
                "sha256": fingerprint,
                "expires_at": expires_at,
                "installed_at": now(),
                "stamp": old.get("stamp") if keep_stamp else fingerprint,
                "error": None,
            })
            if self.server_context:
                self.server_context.load_cert_chain(str(self.cert), str(self.key))
            self.db.event("cert.installed", mode=mode, expires_at=expires_at)
            log("Certificate installed: {} for {}, valid until {}".format(
                mode, host, time.strftime("%Y-%m-%d %H:%M", time.gmtime(expires_at))))

    def self_signed(self):
        host = self.host()
        try:
            ipaddress.ip_address(host)
            san = "IP:" + host
        except ValueError:
            san = "DNS:" + host
        with self.lock, tempfile.TemporaryDirectory(dir=str(self.data)) as tmp:
            cert, key = os.path.join(tmp, "cert"), os.path.join(tmp, "key")
            run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                 "-nodes", "-days", "3650", "-subj", "/CN=" + host[:64], "-addext", "subjectAltName=" + san,
                 "-keyout", key, "-out", cert])
            with open(cert, "rb") as c, open(key, "rb") as k:
                self._install(c.read(), k.read(), "self-signed", host)

    def upload(self, cert, key):
        self._install(cert.encode(), key.encode(), "manual", self.host())

    def ensure(self):
        if not (self.cert.exists() and self.key.exists() and self.state()):
            self.self_signed()

    def renew(self, force=False):
        with self.lock:
            host = self.host()
            self.next_check = time.monotonic() + RETRY_AFTER
            try:
                try:
                    release.install_lego(self.data / "bin")
                except Error as e:
                    if not (self.data / "bin" / "lego").exists():
                        raise
                    log("lego update skipped: {}".format(e), logging.WARNING)

                path = self.data / "acme"
                crt, key = path / "certificates" / "server.crt", path / "certificates" / "server.key"
                marker = path / "host"
                if path.exists() and (not marker.exists() or marker.read_text() != host):
                    shutil.rmtree(str(path / "certificates"), ignore_errors=True)
                path.mkdir(exist_ok=True, mode=0o700)
                atomic_write(marker, host)

                args = [self.data / "bin" / "lego", "run", "--accept-tos", "--path", path,
                        "--server", os.environ.get("WILLPN_ACME_DIRECTORY", DIRECTORY),
                        "--profile", "shortlived", "--cert.name", "server", "--domains", host,
                        "--http", "--http.address", ":80", "--no-random-sleep"]
                if force and crt.exists():
                    args.append("--renew-force")
                run(args, timeout=240)

                new = crt.read_bytes()
                state = self.state()
                changed = state.get("mode") != "letsencrypt" or new != self.cert.read_bytes()
                if changed:
                    self._install(new, key.read_bytes(), "letsencrypt", host)
                elif state.get("error"):
                    state["error"] = None
                    self.db.set("cert_state", state)
                self.next_check = time.monotonic() + CHECK_EVERY
                return changed
            except (Error, OSError) as e:
                state = self.state()
                state.update(error=str(e), failed_at=now())
                self.db.set("cert_state", state)
                self.db.event("cert.failed", error=str(e))
                log("Let's Encrypt failed: {}".format(str(e)[-500:]), logging.WARNING)
                if isinstance(e, Error):
                    raise
                raise Error("certificate: {}".format(e), 502) from e

    def due(self):
        return self.state().get("mode") != "manual" and time.monotonic() >= self.next_check
