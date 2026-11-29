import json

from .. import __version__, config, schema
from ..schema import Field, MAX_INT
from ..util import Error, now
from .common import API, apply
from .inbounds import options_for

KEY = Field("str", required=True, pattern=r"[A-Za-z0-9_-]{43}")
COUNTER = Field("int", required=True, low=0, high=2 ** 62)
ID = Field("int", required=True, low=1, high=MAX_INT)
TIME = Field("int", required=True, low=0, high=2 ** 40)
FLAG = Field("int", required=True, low=0, high=1)

USER_ROW = {
    "id": ID,
    "name": schema.USER_CREATE["name"],
    "note": Field("str", required=True, high=500),
    "external_id": Field("str", required=True, nullable=True, low=1, high=128),
    "enabled": FLAG,
    "uuid": Field("str", required=True,
                  pattern=r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
    "password": Field("str", required=True, pattern=r"[0-9a-f]{40}"),
    "sub_token": KEY,
    "expires_at": Field("int", required=True, nullable=True, low=0, high=2 ** 40),
    "traffic_limit": COUNTER,
    "reset_days": Field("int", required=True, low=0, high=3650),
    "next_reset_at": Field("int", required=True, nullable=True, low=0, high=2 ** 40),
    "inbounds": Field("str", required=True, nullable=True, high=5000, pattern=r"\[[0-9, ]*\]"),
    "up": COUNTER,
    "down": COUNTER,
    "online_at": Field("int", required=True, nullable=True, low=0, high=2 ** 40),
    "created_at": TIME,
}
INBOUND_ROW = {
    "id": ID,
    "kind": schema.INBOUND_CREATE["kind"],
    "name": Field("str", required=True, low=1, high=100),
    "port": schema.INBOUND_CREATE["port"],
    "enabled": FLAG,
    "sort": Field("int", required=True, low=0, high=10000),
    "options": Field("str", required=True, high=5000),
    "up": COUNTER,
    "down": COUNTER,
    "created_at": TIME,
}


def check_options(row):
    try:
        options = json.loads(row["options"])
    except (ValueError, RecursionError) as e:
        raise Error("invalid inbound options", 422) from e
    fields = {}
    for name in options_for(row["kind"]):
        field = schema.INBOUND_EDIT[name]
        fields[name] = Field(field.kind, required=name != "obfs_password", nullable=field.nullable,
                             high=field.high, choices=field.choices, pattern=field.pattern)
    if row["kind"].endswith("reality"):
        fields.update(private_key=KEY, public_key=KEY,
                      short_id=Field("str", required=True, pattern=r"([0-9a-f]{2}){1,8}"))
    schema.clean(fields, options)


def register(r):
    @r.add("GET", API + "/backup", "Пользователи, протоколы, ключи, настройки", scope="full")
    def backup(q):
        q.app.core.collect()
        with q.app.db.lock:
            return {
                "format": 1,
                "version": __version__,
                "created_at": now(),
                "settings": q.app.settings(),
                "inbounds": q.app.db.all("SELECT * FROM inbounds ORDER BY id"),
                "users": q.app.db.all("SELECT * FROM users ORDER BY id"),
            }

    @r.add("POST", API + "/backup/restore", "Восстановить с заменой текущих данных. IP сервера не меняется",
           scope="owner", big_body=True, body={
               "format": Field("int", required=True, choices=(1,)),
               "version": Field("str", high=20),
               "created_at": Field("int", low=0),
               "settings": Field("obj", required=True),
               "inbounds": Field("list", required=True, high=200, item=Field("obj")),
               "users": Field("list", required=True, high=100000, item=Field("obj")),
           })
    def restore(q):
        app = q.app
        settings = schema.clean(schema.SETTINGS, q.body["settings"], partial=True)
        inbounds = [schema.clean(INBOUND_ROW, row) for row in q.body["inbounds"]]
        users = [schema.clean(USER_ROW, row) for row in q.body["users"]]

        used = {("tcp", 80), ("tcp", app.db.get("api_port"))}
        for row in inbounds:
            check_options(row)
            key = (config.proto(row["kind"]), row["port"])
            if key in used:
                raise Error("port {} is used twice or reserved".format(row["port"]), 422)
            used.add(key)
        for user in users:
            if user["inbounds"] is not None:
                try:
                    json.loads(user["inbounds"])
                except ValueError as e:
                    raise Error("invalid user inbounds", 422) from e
            if user["reset_days"] and user["next_reset_at"] is None:
                raise Error("next_reset_at is required with reset_days", 422)
        for column in ("id", "name", "uuid", "password", "sub_token"):
            if len({user[column] for user in users}) != len(users):
                raise Error("duplicate user " + column, 422)
        if len({row["id"] for row in inbounds}) != len(inbounds):
            raise Error("duplicate inbound id", 422)

        with app.db.tx():
            settings["host"] = app.settings()["host"]
            for table in ("users", "inbounds", "traffic"):
                app.db.execute("DELETE FROM " + table)
            for row in inbounds:
                app.db.insert("inbounds", row)
            for row in users:
                app.db.insert("users", row)
            app.db.set("settings", settings)
            app.core.validate()
            app.db.event("backup.restored", users=len(users), inbounds=len(inbounds))
        return apply(app, {"users": len(users), "inbounds": len(inbounds)})
