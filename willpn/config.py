import json

from .util import now

PRIVATE = ["0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
           "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/3", "::/127", "fc00::/7", "fe80::/10"]
FLOW = "xtls-rprx-vision"


def proto(kind):
    return "udp" if kind == "hysteria2" else "tcp"


def status(user, at):
    if not user["enabled"]:
        return "disabled"
    if user["expires_at"] is not None and user["expires_at"] <= at:
        return "expired"
    if user["traffic_limit"] and user["up"] + user["down"] >= user["traffic_limit"]:
        return "limited"
    return "active"


def allowed(user, inbound_id):
    return user["inbounds"] is None or inbound_id in json.loads(user["inbounds"])


def flow_for(kind):
    return FLOW if kind in ("vless-reality", "vless-tls") else ""


def build_inbound(row, users, cert, key):
    kind = row["kind"]
    options = json.loads(row["options"])
    clients = []
    for user in users:
        if not allowed(user, row["id"]):
            continue
        client = {"email": "u{}".format(user["id"]), "level": 0}
        if kind == "hysteria2":
            client["auth"] = user["password"]
        else:
            client["id"] = user["uuid"]
            if flow_for(kind):
                client["flow"] = flow_for(kind)
        clients.append(client)

    tls = {"certificates": [{"certificateFile": str(cert), "keyFile": str(key)}]}
    if kind == "hysteria2":
        protocol, settings = "hysteria", {"version": 2, "clients": clients}
        tls["alpn"] = ["h3"]
        stream = {"network": "hysteria", "security": "tls", "tlsSettings": tls,
                  "hysteriaSettings": {"version": 2}}
        if options.get("obfs_password"):
            stream["finalmask"] = {"udp": [{"type": "salamander",
                                            "settings": {"password": options["obfs_password"]}}]}
    else:
        protocol, settings = "vless", {"decryption": "none", "clients": clients}
        xhttp = "xhttp" in kind
        stream = {"network": "xhttp" if xhttp else "raw"}
        if xhttp:
            stream["xhttpSettings"] = {"path": options["path"], "mode": options["mode"]}
        if kind.endswith("reality"):
            stream["security"] = "reality"
            stream["realitySettings"] = {
                "target": options["target"],
                "serverNames": [options["sni"]],
                "privateKey": options["private_key"],
                "shortIds": [options["short_id"]],
            }
        else:
            stream["security"] = "tls"
            tls["alpn"] = ["h2", "http/1.1"]
            stream["tlsSettings"] = tls

    return {
        "tag": "in{}".format(row["id"]),
        "listen": "0.0.0.0",
        "port": row["port"],
        "protocol": protocol,
        "settings": settings,
        "streamSettings": stream,
        "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"], "routeOnly": True},
    }


def build(db, settings, api_port, cert, key):
    at = now()
    with db.lock:
        rows = db.all("SELECT * FROM inbounds WHERE enabled=1 ORDER BY id")
        users = [u for u in db.all("SELECT * FROM users ORDER BY id") if status(u, at) == "active"]

    rules = [{"ip": PRIVATE, "outboundTag": "block"}]
    if settings["block_smtp"]:
        rules.append({"port": "25", "outboundTag": "block"})
    if settings["block_bittorrent"]:
        rules.append({"protocol": ["bittorrent"], "outboundTag": "block"})
    if settings["blocked_domains"]:
        rules.append({"domain": ["domain:" + d for d in settings["blocked_domains"]], "outboundTag": "block"})
    if settings["blocked_ips"]:
        rules.append({"ip": settings["blocked_ips"], "outboundTag": "block"})

    result = {
        "log": {"loglevel": settings["log_level"], "access": "none"},
        "api": {"tag": "api", "listen": "127.0.0.1:{}".format(api_port),
                "services": ["HandlerService", "StatsService"]},
        "stats": {},
        "policy": {
            "levels": {"0": {"handshake": 4, "connIdle": 300, "uplinkOnly": 2, "downlinkOnly": 5,
                             "statsUserUplink": True, "statsUserDownlink": True, "statsUserOnline": True}},
            "system": {"statsInboundUplink": True, "statsInboundDownlink": True},
        },
        "inbounds": [build_inbound(r, users, cert, key) for r in rows],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}, {"tag": "block", "protocol": "blackhole"}],
        "routing": {"domainStrategy": "IPIfNonMatch", "rules": rules},
    }
    if settings["dns_servers"]:
        result["dns"] = {"servers": settings["dns_servers"]}
        result["outbounds"][0]["targetStrategy"] = "UseIP"
    return result
