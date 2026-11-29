import base64
import json
from urllib.parse import quote, urlencode

from .config import allowed, flow_for


def make(inbound, user, host, pin):
    kind = inbound["kind"]
    options = json.loads(inbound["options"])
    address = "{}:{}".format(host, inbound["port"])
    name = quote(inbound["name"], safe="")

    if kind == "hysteria2":
        query = {"sni": host, "alpn": "h3"}
        if pin:
            query.update(insecure="1", pinSHA256=pin)
        if options.get("obfs_password"):
            query.update({"obfs": "salamander", "obfs-password": options["obfs_password"]})
        return "hysteria2://{}@{}/?{}#{}".format(user["password"], address, urlencode(query), name)

    xhttp = "xhttp" in kind
    query = {"type": "xhttp" if xhttp else "tcp", "encryption": "none", "fp": options["fingerprint"]}
    if xhttp:
        query.update(path=options["path"], mode=options["mode"])
    else:
        query["headerType"] = "none"
    if flow_for(kind):
        query["flow"] = flow_for(kind)
    if kind.endswith("reality"):
        query.update(security="reality", sni=options["sni"], pbk=options["public_key"],
                     sid=options["short_id"], spx="/")
    else:
        query.update(security="tls", sni=host, alpn="h2" if xhttp else "h2,http/1.1")
        if pin:
            query["pcs"] = pin
    return "vless://{}@{}?{}#{}".format(user["uuid"], address, urlencode(query), name)


def for_user(inbounds, user, host, pin):
    return [
        {"inbound_id": row["id"], "name": row["name"], "kind": row["kind"], "link": make(row, user, host, pin)}
        for row in inbounds
        if row["enabled"] and allowed(user, row["id"])
    ]


def subscription(items):
    return base64.b64encode("\n".join(item["link"] for item in items).encode()).decode()
