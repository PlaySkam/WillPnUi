import json
import secrets
import uuid
from urllib.parse import unquote

from .. import config, schema
from ..schema import Field, MAX_INT
from ..util import Error, now
from .common import API, all_inbounds, apply, base_url, get_row, public_user, user_links

GB = 1024 ** 3
DAY = 86400
IDS = Field("list", "ID пользователей", required=True, low=1, high=5000,
            item=Field("int", low=1, high=MAX_INT))
DAYS = Field("num", "Количество дней", required=True, low=0.001, high=36500)
GIGABYTES = Field("num", "Количество ГБ", required=True, low=0.001, high=10 ** 7)


def new_credentials():
    return {"uuid": str(uuid.uuid4()), "password": secrets.token_hex(20), "sub_token": secrets.token_urlsafe(32)}


def prepare(app, body, old=None):
    values = dict(body)
    at = now()
    if "expires_at" in values and "expires_in_days" in values:
        raise Error("use either expires_at or expires_in_days", 422)
    if "traffic_limit" in values and "traffic_limit_gb" in values:
        raise Error("use either traffic_limit or traffic_limit_gb", 422)
    if "expires_in_days" in values:
        values["expires_at"] = at + int(values.pop("expires_in_days") * DAY)
    if "traffic_limit_gb" in values:
        values["traffic_limit"] = int(values.pop("traffic_limit_gb") * GB)
    if "enabled" in values:
        values["enabled"] = int(values["enabled"])
    if values.get("inbounds") is not None:
        missing = set(values["inbounds"]) - {row["id"] for row in all_inbounds(app)}
        if missing:
            raise Error("unknown inbounds: {}".format(sorted(missing)), 422)
        values["inbounds"] = json.dumps(sorted(set(values["inbounds"])))
    if "reset_days" in values and (not old or values["reset_days"] != old["reset_days"]):
        days = values["reset_days"]
        values["next_reset_at"] = at + days * DAY if days else None
    return values


def name_is_free(app, name, own_id=None):
    row = app.db.one("SELECT id FROM users WHERE name=?", (name,))
    if row and row["id"] != own_id:
        raise Error("the name {} is already taken".format(name), 409)


def create_one(app, body):
    values = prepare(app, body)
    name_is_free(app, values["name"])
    values.update(new_credentials(), created_at=now())
    user_id = app.db.insert("users", values)
    app.db.event("user.created", id=user_id, name=values["name"])
    return user_id


def with_links(app, user_id):
    row = get_row(app, "users", user_id)
    result = public_user(app, row)
    result["links"] = user_links(app, row)
    return result


def extended(row, days):
    if row["expires_at"] is None:
        return {}
    return {"expires_at": max(row["expires_at"], now()) + int(days * DAY)}


def topped_up(row, gigabytes):
    if not row["traffic_limit"]:
        return {}
    return {"traffic_limit": min(MAX_INT, row["traffic_limit"] + int(gigabytes * GB))}


def edit(request, event, change):
    app, user_id = request.app, request.params["id"]
    with app.db.tx():
        values = change(get_row(app, "users", user_id))
        app.db.update("users", user_id, values)
        app.db.event(event, id=user_id)
    apply_result = apply(app, {})
    result = with_links(app, user_id)
    result.update(apply_result)
    return result


def delete_ids(app, ids):
    for user_id in ids:
        app.db.execute("DELETE FROM users WHERE id=?", (user_id,))
        app.db.execute("DELETE FROM traffic WHERE user_id=?", (user_id,))
        app.db.event("user.deleted", id=user_id)


def register(r):
    path = API + "/users"
    one = path + "/{id}"

    @r.add("GET", path, "Список, поиск, фильтры, сортировка", query={
        "search": "поиск по имени, заметке, external_id",
        "status": "active | disabled | expired | limited",
        "online": "true | false",
        "sort": "id | name | created_at | expires_at | used | online_at",
        "order": "asc | desc",
        "limit": "1..1000, по умолчанию 100",
        "offset": "смещение",
    })
    def list_users(q):
        sort, order = q.query.get("sort", "id"), q.query.get("order", "asc")
        if sort not in ("id", "name", "created_at", "expires_at", "used", "online_at"):
            raise Error("invalid sort", 422)
        if order not in ("asc", "desc"):
            raise Error("invalid order", 422)
        wanted, online = q.query.get("status"), q.query.get("online")
        if wanted not in (None, "active", "disabled", "expired", "limited"):
            raise Error("invalid status", 422)
        if online not in (None, "true", "false"):
            raise Error("invalid online", 422)
        limit, offset = q.int_query("limit", 100, 1, 1000), q.int_query("offset", 0, 0, 10 ** 8)
        search = q.query.get("search", "").casefold()
        app, at = q.app, now()

        rows = []
        for row in app.db.all("SELECT * FROM users ORDER BY id"):
            if wanted and config.status(row, at) != wanted:
                continue
            if online and (row["id"] in app.online) != (online == "true"):
                continue
            text = "\n".join((row["name"], row["note"], row["external_id"] or ""))
            if search and search not in text.casefold():
                continue
            rows.append(row)

        def key(row):
            value = row["up"] + row["down"] if sort == "used" else row[sort]
            return (value is None, 0 if value is None else value)

        rows.sort(key=key, reverse=order == "desc")
        base = base_url(app)
        return {"total": len(rows), "items": [public_user(app, x, at, base) for x in rows[offset:offset + limit]]}

    @r.add("POST", path, "Создать пользователя", body=schema.USER_CREATE)
    def create(q):
        with q.app.db.tx():
            user_id = create_one(q.app, q.body)
        apply_result = apply(q.app, {})
        result = with_links(q.app, user_id)
        result.update(apply_result)
        return result

    @r.add("GET", one, "Пользователь со ссылками")
    def get(q):
        return with_links(q.app, q.params["id"])

    @r.add("GET", path + "/by-name/{name}", "Найти по имени")
    def by_name(q):
        row = q.app.db.one("SELECT id FROM users WHERE name=?", (unquote(q.params["name"]),))
        if not row:
            raise Error("user not found", 404)
        return with_links(q.app, row["id"])

    @r.add("GET", path + "/by-external-id/{value}", "Найти всех по external_id")
    def by_external_id(q):
        rows = q.app.db.all("SELECT * FROM users WHERE external_id=?", (unquote(q.params["value"]),))
        return {"items": [public_user(q.app, row) for row in rows]}

    @r.add("PATCH", one, "Изменить любые поля", body=schema.USER_EDIT, partial=True)
    def patch(q):
        def change(row):
            if "name" in q.body:
                name_is_free(q.app, q.body["name"], row["id"])
            return prepare(q.app, q.body, row)
        return edit(q, "user.updated", change)

    @r.add("DELETE", one, "Удалить")
    def delete(q):
        with q.app.db.tx():
            get_row(q.app, "users", q.params["id"])
            delete_ids(q.app, [q.params["id"]])
        return apply(q.app, {"deleted": q.params["id"]})

    @r.add("POST", one + "/enable", "Включить")
    def enable(q):
        return edit(q, "user.enabled", lambda row: {"enabled": 1})

    @r.add("POST", one + "/disable", "Выключить и оборвать соединения")
    def disable(q):
        return edit(q, "user.disabled", lambda row: {"enabled": 0})

    @r.add("POST", one + "/extend", "Продлить на N дней", body={"days": DAYS})
    def extend(q):
        return edit(q, "user.extended", lambda row: extended(row, q.body["days"]))

    @r.add("POST", one + "/unlimited-time", "Сделать бессрочным")
    def unlimited_time(q):
        return edit(q, "user.unlimited_time", lambda row: {"expires_at": None})

    @r.add("POST", one + "/add-traffic", "Добавить ГБ к лимиту", body={"gb": GIGABYTES})
    def add_traffic(q):
        return edit(q, "user.traffic_added", lambda row: topped_up(row, q.body["gb"]))

    @r.add("POST", one + "/unlimited-traffic", "Снять лимит трафика")
    def unlimited_traffic(q):
        return edit(q, "user.unlimited_traffic", lambda row: {"traffic_limit": 0})

    @r.add("POST", one + "/reset-traffic", "Обнулить трафик")
    def reset_traffic(q):
        q.app.core.collect()
        return edit(q, "user.traffic_reset", lambda row: {"up": 0, "down": 0})

    @r.add("POST", one + "/rotate", "Перевыпустить все ключи и подписку")
    def rotate(q):
        return edit(q, "user.rotated", lambda row: new_credentials())

    @r.add("POST", one + "/rotate-subscription", "Сменить только адрес подписки")
    def rotate_subscription(q):
        return edit(q, "user.subscription_rotated", lambda row: {"sub_token": secrets.token_urlsafe(32)})

    @r.add("GET", one + "/links", "Все ссылки")
    def get_links(q):
        return {"items": user_links(q.app, get_row(q.app, "users", q.params["id"]))}

    @r.add("GET", one + "/links/{inbound_id}", "Ссылка одного протокола")
    def get_link(q):
        for item in user_links(q.app, get_row(q.app, "users", q.params["id"])):
            if item["inbound_id"] == q.params["inbound_id"]:
                return item
        raise Error("link not found", 404)

    @r.add("GET", one + "/subscription", "Адрес подписки")
    def subscription(q):
        row = get_row(q.app, "users", q.params["id"])
        return {"url": public_user(q.app, row)["subscription_url"]}

    @r.add("GET", one + "/status", "Короткий статус")
    def status(q):
        user = public_user(q.app, get_row(q.app, "users", q.params["id"]))
        keys = ("id", "name", "status", "online", "used", "remaining", "expires_at")
        return {key: user[key] for key in keys}

    @r.add("GET", one + "/ips", "IP, с которых подключён сейчас")
    def ips(q):
        get_row(q.app, "users", q.params["id"])
        return {"items": [{"ip": ip, "last_seen": seen}
                          for ip, seen in q.app.online.get(q.params["id"], {}).items()]}

    @r.add("GET", one + "/traffic", "Трафик по дням", query={"days": "1..400, по умолчанию 30"})
    def traffic(q):
        row = get_row(q.app, "users", q.params["id"])
        days = q.int_query("days", 30, 1, 400)
        items = q.app.db.all("SELECT day,up,down FROM traffic WHERE user_id=? ORDER BY day DESC LIMIT ?",
                             (row["id"], days))
        return {"up": row["up"], "down": row["down"], "days": items}

    register_bulk(r, path)


def register_bulk(r, path):
    bulk = path + "/bulk"

    def bulk_edit(q, event, change):
        with q.app.db.tx():
            rows = [get_row(q.app, "users", i) for i in dict.fromkeys(q.body["ids"])]
            for row in rows:
                q.app.db.update("users", row["id"], change(row))
            q.app.db.event(event, ids=[row["id"] for row in rows])
        return apply(q.app, {"count": len(rows)})

    @r.add("POST", bulk + "/create", "Создать пачкой, всё или ничего", body={
        "users": Field("list", "Массив объектов как в POST /users", required=True, low=1, high=1000,
                       item=Field("obj"))})
    def bulk_create(q):
        with q.app.db.tx():
            ids = [create_one(q.app, schema.clean(schema.USER_CREATE, item)) for item in q.body["users"]]
        apply_result = apply(q.app, {})
        base, at = base_url(q.app), now()
        items = [public_user(q.app, get_row(q.app, "users", i), at, base) for i in ids]
        return dict(apply_result, items=items)

    @r.add("POST", bulk + "/update", "Одинаково изменить многих", body={
        "ids": IDS, "changes": Field("obj", "Поля как в PATCH /users/{id}", required=True)})
    def bulk_update(q):
        changes = schema.clean(schema.USER_EDIT, q.body["changes"], partial=True)
        if "name" in changes:
            raise Error("name cannot be changed in bulk", 422)
        return bulk_edit(q, "users.updated", lambda row: prepare(q.app, changes, row))

    @r.add("POST", bulk + "/enable", "Включить многих", body={"ids": IDS})
    def bulk_enable(q):
        return bulk_edit(q, "users.enabled", lambda row: {"enabled": 1})

    @r.add("POST", bulk + "/disable", "Выключить многих", body={"ids": IDS})
    def bulk_disable(q):
        return bulk_edit(q, "users.disabled", lambda row: {"enabled": 0})

    @r.add("POST", bulk + "/extend", "Продлить многих", body={"ids": IDS, "days": DAYS})
    def bulk_extend(q):
        return bulk_edit(q, "users.extended", lambda row: extended(row, q.body["days"]))

    @r.add("POST", bulk + "/add-traffic", "Добавить ГБ многим", body={"ids": IDS, "gb": GIGABYTES})
    def bulk_add_traffic(q):
        return bulk_edit(q, "users.traffic_added", lambda row: topped_up(row, q.body["gb"]))

    @r.add("POST", bulk + "/reset-traffic", "Обнулить трафик многим", body={"ids": IDS})
    def bulk_reset_traffic(q):
        q.app.core.collect()
        return bulk_edit(q, "users.traffic_reset", lambda row: {"up": 0, "down": 0})

    @r.add("POST", bulk + "/delete", "Удалить многих", body={"ids": IDS})
    def bulk_delete(q):
        with q.app.db.tx():
            ids = list(dict.fromkeys(q.body["ids"]))
            for user_id in ids:
                get_row(q.app, "users", user_id)
            delete_ids(q.app, ids)
        return apply(q.app, {"count": len(ids)})

    @r.add("POST", path + "/delete-expired", "Удалить истёкших", body={
        "older_than_days": Field("num", "Истекли не менее N дней назад", low=0, high=36500)})
    def delete_expired(q):
        before = now() - int(q.body.get("older_than_days", 0) * DAY)
        with q.app.db.tx():
            ids = [row["id"] for row in q.app.db.all("SELECT id FROM users WHERE expires_at<=?", (before,))]
            delete_ids(q.app, ids)
        return apply(q.app, {"count": len(ids)})
