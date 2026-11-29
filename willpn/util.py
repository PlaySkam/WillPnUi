import logging
import logging.handlers
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

logger = logging.getLogger("willpn")
LOG_FILES = {
    "willpn": ("willpn", 10, True),
    "security": ("willpn.security", 10, True),
    "xray": ("willpn.xray", 20, False),
    "access": ("willpn.access", 20, False),
}
LOG_FORMAT = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")


class Error(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def now():
    return int(time.time())


def log(message, level=logging.INFO):
    logger.log(level, message)


def setup_logging(data_dir, files=True):
    if getattr(setup_logging, "done", False):
        return
    setup_logging.done = True
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(logging.Formatter("%(message)s"))
    logger.setLevel(logging.INFO)
    logger.addHandler(console)
    folder = Path(data_dir) / "logs"
    if files:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for file_name, (name, megabytes, to_console) in LOG_FILES.items():
        child = logging.getLogger(name)
        child.setLevel(logging.INFO)
        if name == "willpn.xray":
            child.propagate = False
            xray_console = logging.StreamHandler(sys.stderr)
            xray_console.setFormatter(logging.Formatter("[xray] %(message)s"))
            child.addHandler(xray_console)
        elif not to_console:
            child.propagate = False
        if files:
            handler = logging.handlers.RotatingFileHandler(
                str(folder / (file_name + ".log")), maxBytes=megabytes * 1024 * 1024,
                backupCount=5, encoding="utf-8", delay=True)
            handler.setFormatter(LOG_FORMAT)
            child.addHandler(handler)


def tail(path, needle="", count=200, window=4 * 1024 * 1024):
    try:
        with open(str(path), "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - window))
            data = f.read()
    except FileNotFoundError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    if size > window:
        lines = lines[1:]
    if needle:
        lines = [line for line in lines if needle in line.lower()]
    return lines[-count:]


def run(args, timeout=30, stdin=None):
    name = Path(str(args[0])).name
    try:
        result = subprocess.run(
            [str(a) for a in args],
            input=stdin,
            stdin=subprocess.DEVNULL if stdin is None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise Error("{}: {}".format(name, e), 502) from e
    if result.returncode:
        raise Error("{} failed: {}".format(name, result.stdout.strip()[-1500:]), 502)
    return result.stdout


def atomic_write(path, data, mode=0o600):
    if isinstance(data, str):
        data = data.encode()
    fd, tmp = tempfile.mkstemp(dir=str(Path(path).parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, str(path))
    except BaseException:
        os.unlink(tmp)
        raise


def port_free(port, proto):
    kind = socket.SOCK_STREAM if proto == "tcp" else socket.SOCK_DGRAM
    with socket.socket(socket.AF_INET, kind) as s:
        if proto == "tcp":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
        except OSError:
            return False
    return True
