import json
import secrets

from .. import app as app_module
from .. import config, reality, schema
from ..schema import Field, MAX_INT
from ..util import Error, now, port_free
from .common import API, all_inbounds, apply, get_row, public_inbound, public_user

COLUMNS = ("name", "port", "enabled", "sort")


def options_for(kind):
    if kind == "hysteria2":
        return {"obfs_password"}
    names = {"fingerprint"}
    if "xhttp" in kind:
        names |= {"path", "mode"}
    if kind.endswith("reality"):
        names |= {"sni", "target"}
    return names


def check_port(app, kind, port, own=None):
    proto = config.proto(kind)
    if proto == "tcp" and port in (80, app.db.get("api_port")):
        raise Error("port {} is reserved for the API or the certificate".format(port), 409)
    for row in all_inbounds(app):
        if row["port"] == port and config.proto(row["kind"]) == proto and (not own or row["id"] != own["id"]):
            raise Error("port {}/{} is used by inbound {}".format(port, proto, row["id"]), 409)
    if not (own and own["enabled"] and own["port"] == port) and not port_free(port, proto):
        raise Error("port {}/{} is busy on the server".format(port, proto), 409)


def check_target(body):
    if "target" in body:
        reality.public_address(body["target"].rsplit(":", 1)[0])
    elif "sni" in body:
        reality.public_address(body["sni"])


def split_fields(kind, body, options):
    unsupported = set(body) - set(COLUMNS) - options_for(kind)
    if unsupported:
        raise Error("not supported by {}: {}".format(kind, ", ".join(sorted(unsupported))), 422)
    row = {k: body[k] for k in COLUMNS if k in body}
    if "enabled" in row:
        row["enabled"] = int(row["enabled"])
    options = dict(options, **{k: v for k, v in body.items() if k not in COLUMNS})
    if "sni" in body and "target" not in body:
        options["target"] = body["sni"] + ":443"
    return dict(row, options=json.dumps(options))


def edit(request, event, change):
    app, inbound_id = request.app, request.params["id"]
    with app.db.tx():
        values = change(get_row(app, "inbounds", inbound_id))
        app.db.update("inbounds", inbound_id, values)
        app.core.validate()
        app.db.event(event, id=inbound_id)
    apply_result = apply(app, {})
    return dict(public_inbound(get_row(app, "inbounds", inbound_id)), **apply_result)


def register(r):
    path = API + "/inbounds"
    one = path + "/{id}"

    @r.add("GET", path, "Все протоколы")
    def list_inbounds(q):
        return {"items": [public_inbound(row) for row in all_inbounds(q.app)]}

    @r.add("GET", path + "/kinds", "Поддерживаемые типы и их поля")
    def kinds(q):
        return {"items": [{"kind": kind, "protocol": config.proto(kind), "flow": config.flow_for(kind) or None,
                           "options": sorted(options_for(kind))} for kind in schema.KINDS]}

    @r.add("GET", path + "/presets", "Четыре стандартных протокола")
    def presets(q):
        return {"items": [{"kind": kind, "name": name.strip(), "ports": list(ports)}
                          for kind, name, ports in app_module.PRESETS]}

    @r.add("POST", path, "Создать протокол, ключи создаются сами", body=schema.INBOUND_CREATE)
    def create(q):
        app, body = q.app, dict(q.body)
        kind = body.pop("kind")
        check_target(body)
        body.setdefault("name", kind)
        values = split_fields(kind, body, app.new_options(kind, body.get("sni")))
        values.update(kind=kind, created_at=now())
        with app.db.tx():
            check_port(app, kind, body["port"])
            if "sort" not in values:
                values["sort"] = min(10000, max([row["sort"] + 1 for row in all_inbounds(app)] + [0]))
            inbound_id = app.db.insert("inbounds", values)
            app.core.validate()
            app.db.event("inbound.created", id=inbound_id, kind=kind)
        apply_result = apply(app, {})
        return dict(public_inbound(get_row(app, "inbounds", inbound_id)), **apply_result)

    @r.add("GET", one, "Один протокол")
    def get(q):
        return public_inbound(get_row(q.app, "inbounds", q.params["id"]))

    @r.add("PATCH", one, "Изменить имя, порт, SNI и прочее", body=schema.INBOUND_EDIT, partial=True)
    def patch(q):
        check_target(q.body)

        def change(row):
            enabling = q.body.get("enabled") and not row["enabled"]
            if "port" in q.body or enabling:
                check_port(q.app, row["kind"], q.body.get("port", row["port"]), row)
            return split_fields(row["kind"], q.body, json.loads(row["options"]))
        return edit(q, "inbound.updated", change)

    @r.add("DELETE", one, "Удалить протокол")
    def delete(q):
        app, inbound_id = q.app, q.params["id"]
        with app.db.tx():
            get_row(app, "inbounds", inbound_id)
            app.db.execute("DELETE FROM inbounds WHERE id=?", (inbound_id,))
            for user in app.db.all("SELECT id,inbounds FROM users WHERE inbounds IS NOT NULL"):
                ids = json.loads(user["inbounds"])
                if inbound_id in ids:
                    ids.remove(inbound_id)
                    app.db.update("users", user["id"], {"inbounds": json.dumps(ids)})
            app.core.validate()
            app.db.event("inbound.deleted", id=inbound_id)
        return apply(app, {"deleted": inbound_id})

    @r.add("POST", one + "/enable", "Включить")
    def enable(q):
        def change(row):
            if not row["enabled"]:
                check_port(q.app, row["kind"], row["port"], row)
            return {"enabled": 1}
        return edit(q, "inbound.enabled", change)

    @r.add("POST", one + "/disable", "Выключить")
    def disable(q):
        return edit(q, "inbound.disabled", lambda row: {"enabled": 0})

    @r.add("POST", one + "/regenerate-keys", "Новые ключи REALITY")
    def regenerate_keys(q):
        row = get_row(q.app, "inbounds", q.params["id"])
        if not row["kind"].endswith("reality"):
            raise Error("this inbound does not use REALITY", 422)
        keys = reality.new_keys(q.app.core.bin)
        return edit(q, "inbound.keys_regenerated",
                    lambda current: {"options": json.dumps(dict(json.loads(current["options"]), **keys))})

    @r.add("POST", one + "/regenerate-path", "Новый путь XHTTP")
    def regenerate_path(q):
        def change(row):
            if "xhttp" not in row["kind"]:
                raise Error("this inbound does not use XHTTP", 422)
            return {"options": json.dumps(dict(json.loads(row["options"]), path="/" + secrets.token_hex(8)))}
        return edit(q, "inbound.path_regenerated", change)

    @r.add("GET", one + "/users", "Кому доступен протокол")
    def users(q):
        row = get_row(q.app, "inbounds", q.params["id"])
        return {"items": [public_user(q.app, user) for user in q.app.db.all("SELECT * FROM users ORDER BY id")
                          if config.allowed(user, row["id"])]}

    def set_access(q, grant):
        app, inbound_id = q.app, q.params["id"]
        with app.db.tx():
            get_row(app, "inbounds", inbound_id)
            everything = [row["id"] for row in all_inbounds(app)]
            for user_id in q.body["ids"]:
                user = get_row(app, "users", user_id)
                ids = set(everything if user["inbounds"] is None else json.loads(user["inbounds"]))
                if grant and user["inbounds"] is None:
                    continue
                (ids.add if grant else ids.discard)(inbound_id)
                app.db.update("users", user_id, {"inbounds": json.dumps(sorted(ids))})
        return apply(app, {"count": len(q.body["ids"])})

    access = {"ids": Field("list", "ID пользователей", required=True, low=1, high=5000,
                           item=Field("int", low=1, high=MAX_INT))}

    @r.add("POST", one + "/grant", "Дать пользователям доступ", body=access)
    def grant_access(q):
        return set_access(q, True)

    @r.add("POST", one + "/revoke", "Забрать доступ", body=access)
    def revoke_access(q):
        return set_access(q, False)

    @r.add("GET", one + "/traffic", "Трафик протокола")
    def traffic(q):
        row = get_row(q.app, "inbounds", q.params["id"])
        return {"up": row["up"], "down": row["down"], "total": row["up"] + row["down"]}

    @r.add("POST", one + "/reset-traffic", "Обнулить трафик протокола")
    def reset_traffic(q):
        q.app.core.collect()
        return edit(q, "inbound.traffic_reset", lambda row: {"up": 0, "down": 0})

    @r.add("GET", API + "/reality/targets", "Проверить сайты маскировки с этого VPS")
    def targets(q):
        return {"items": reality.probe_all()}

    @r.add("POST", API + "/reality/probe", "Проверить свой сайт маскировки", body={
        "host": Field("str", required=True, pattern=schema.DOMAIN, high=253)})
    def probe(q):
        return reality.probe(q.body["host"])

    @r.add("GET", API + "/reality/keys", "Сгенерировать пару ключей", scope="full")
    def keys(q):
        return reality.new_keys(q.app.core.bin)
