import concurrent.futures
import ipaddress
import re
import secrets
import socket
import ssl
import time

from .util import Error, run

CANDIDATES = ("www.nvidia.com", "www.amd.com", "www.samsung.com", "dl.google.com",
              "www.oracle.com", "www.asus.com", "addons.mozilla.org")


def public_address(host, port=443):
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise Error("cannot resolve {}".format(host), 422) from e
    addresses = []
    for item in found:
        try:
            address = ipaddress.ip_address(item[4][0])
        except ValueError:
            address = None
        if address is None or not address.is_global:
            raise Error("{} points to a private address".format(host), 422)
        addresses.append(str(address))
    if not addresses:
        raise Error("cannot resolve {}".format(host), 422)
    return addresses[0]


def probe(host):
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.set_alpn_protocols(["h2", "http/1.1"])
    started = time.monotonic()
    try:
        address = public_address(host)
        with socket.create_connection((address, 443), timeout=5) as raw:
            with context.wrap_socket(raw, server_hostname=host) as conn:
                h2 = conn.selected_alpn_protocol() == "h2"
    except Error as e:
        return {"host": host, "ok": False, "error": str(e)}
    except (OSError, ValueError) as e:
        return {"host": host, "ok": False, "error": str(e)}
    return {"host": host, "ok": h2, "h2": h2, "latency_ms": round((time.monotonic() - started) * 1000)}


def probe_all(hosts=CANDIDATES):
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(probe, hosts))
    return sorted(results, key=lambda r: (not r["ok"], r.get("latency_ms", 99999)))


def best():
    first = probe_all()[0]
    return first["host"] if first["ok"] else CANDIDATES[0]


def new_keys(xray):
    out = run([xray, "x25519"])
    private = re.search(r"^PrivateKey:\s*(\S+)", out, re.M)
    public = re.search(r"^(?:Password \(PublicKey\)|Password|PublicKey):\s*(\S+)", out, re.M)
    if not private or not public:
        raise Error("cannot parse xray x25519 output", 502)
    return {"private_key": private.group(1), "public_key": public.group(1), "short_id": secrets.token_hex(8)}
