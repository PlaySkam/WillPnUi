import hashlib
import http.client
import io
import os
import platform
import re
import tarfile
import urllib.request
import zipfile

from .util import Error, atomic_write

GITHUB = "https://github.com/"
XRAY = "XTLS/Xray-core"
LEGO = "go-acme/lego"
LEGO_MAJOR = 5
LEGO_KNOWN_GOOD = "v5.7.0"
MAX_SIZE = 150 * 1024 * 1024


def arch():
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "amd64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    raise Error("unsupported CPU: " + machine)


def version_tuple(value):
    return tuple(int(n) for n in re.findall(r"\d+", value or "")[:3])


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise Error("refusing an insecure redirect to " + newurl[:100], 502)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(HttpsOnly)


def fetch(url):
    if not url.startswith("https://"):
        raise Error("only https downloads are allowed", 502)
    request = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
    try:
        with OPENER.open(request, timeout=45) as response:
            data = response.read(MAX_SIZE + 1)
            final = response.geturl()
    except (OSError, http.client.HTTPException) as e:
        raise Error("download failed ({}): {}".format(url, e), 502) from e
    if len(data) > MAX_SIZE:
        raise Error("download is too large", 502)
    return data, final


def latest(repo):
    _, final = fetch(GITHUB + repo + "/releases/latest")
    tag = final.rstrip("/").rsplit("/", 1)[-1]
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise Error("unexpected release tag: " + tag, 502)
    return tag


def verify(data, expected, name):
    if not expected or hashlib.sha256(data).hexdigest() != expected.lower():
        raise Error("checksum mismatch: " + name, 502)


def xray_binary(tag):
    name = {"amd64": "Xray-linux-64.zip", "arm64": "Xray-linux-arm64-v8a.zip"}[arch()]
    base = "{}{}/releases/download/{}/{}".format(GITHUB, XRAY, tag, name)
    digest = re.search(r"^SHA2-256=\s*([0-9a-fA-F]{64})\s*$", fetch(base + ".dgst")[0].decode(), re.M)
    data = fetch(base)[0]
    verify(data, digest and digest.group(1), name)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.getinfo("xray").file_size > MAX_SIZE:
            raise Error("binary is too large", 502)
        return archive.read("xray")


def lego_binary(tag):
    number = tag.lstrip("v")
    name = "lego_v{}_linux_{}.tar.gz".format(number, arch())
    base = "{}{}/releases/download/{}/".format(GITHUB, LEGO, tag)
    sums = {}
    for line in fetch(base + "lego_{}_checksums.txt".format(number))[0].decode().splitlines():
        parts = line.split()
        if len(parts) == 2:
            sums[parts[1].lstrip("*")] = parts[0]
    data = fetch(base + name)[0]
    verify(data, sums.get(name), name)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        member = archive.getmember("lego")
        if not member.isfile() or member.size > MAX_SIZE:
            raise Error("invalid lego archive", 502)
        return archive.extractfile(member).read()


def install_lego(bin_dir):
    tag = latest(LEGO)
    if version_tuple(tag)[0] != LEGO_MAJOR:
        tag = LEGO_KNOWN_GOOD
    target, marker = bin_dir / "lego", bin_dir / "lego.version"
    if not (target.exists() and marker.exists() and marker.read_text().strip() == tag):
        atomic_write(target, lego_binary(tag), 0o700)
        atomic_write(marker, tag)


def install_first_xray(bin_dir):
    target = bin_dir / "xray"
    if not os.access(str(target), os.X_OK):
        atomic_write(target, xray_binary(latest(XRAY)), 0o700)
