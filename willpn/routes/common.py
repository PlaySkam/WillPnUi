import json

from .. import config, links
from ..util import Error, now

API = "/api/v1"


def apply(app, result):
    app.write_ports()
    result["applied"] = app.core.apply()
    if not result["applied"]:
        result["core_error"] = app.core.last_error
    return result


def get_row(app, table, row_id):
    row = app.db.one("SELECT * FROM {} WHERE id=?".format(table), (row_id,))
    if not row:
        raise Error("{} not found".format(table[:-1]), 404)
    return row


def base_url(app):
    return "https://{}:{}".format(app.settings()["host"], app.db.get("api_port"))


def all_inbounds(app):
    return app.db.all("SELECT * FROM inbounds ORDER BY sort,id")


def public_inbound(row):
    options = json.loads(row["options"])
    options.pop("private_key", None)
    result = {k: v for k, v in row.items() if k != "options"}
    result.update(options, enabled=bool(row["enabled"]), protocol=config.proto(row["kind"]),
                  total=row["up"] + row["down"])
    return result


def public_user(app, row, at=None, base=None):
    at = at or now()
    used = row["up"] + row["down"]
    result = dict(row)
    online = app.online.get(row["id"], {})
    result.update(
        enabled=bool(row["enabled"]),
        status=config.status(row, at),
        inbounds=None if row["inbounds"] is None else json.loads(row["inbounds"]),
        used=used,
        remaining=max(0, row["traffic_limit"] - used) if row["traffic_limit"] else None,
        online=bool(online),
        ips=sorted(online),
        subscription_url="{}/sub/{}".format(base or base_url(app), row["sub_token"]),
    )
    return result


def user_links(app, row):
    host, pin = app.certs.link_info()
    return links.for_user(all_inbounds(app), row, host, pin)
