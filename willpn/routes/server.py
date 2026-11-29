import json
import os
import signal

from .. import __version__, schema, system
from ..app import new_token, token_hash
from ..http_server import Response, to_json
from ..schema import Field
from ..util import Error, now
from .common import API, apply, base_url


def token_info(row):
    return {key: row[key] for key in ("id", "name", "scope", "expires_at", "created_at")}


def register(r):
    @r.add("GET", API, "Сводка о сервере")
    def index(q):
        return {"version": __version__, "url": base_url(q.app), "api": base_url(q.app) + API,
                "uptime": now() - q.app.started_at, "core_running": q.app.core.alive()}

    @r.add("GET", API + "/health", "Проверка живости, 503 если Xray лежит")
    def health(q):
        app = q.app
        ok = app.core.alive() or not app.db.get("core_enabled", True)
        return to_json({"ok": ok, "core_running": app.core.alive(), "error": app.core.last_error},
                       200 if ok else 503)

    @r.add("GET", API + "/openapi.json", "Схема OpenAPI 3.1")
    def openapi(q):
        return r.openapi(__version__, q.app.settings()["host"], q.app.db.get("api_port"))

    @r.add("GET", API + "/routes", "Список всех методов")
    def routes(q):
        return {"total": len(r.routes), "items": [
            {"method": x.method, "path": x.path, "summary": x.summary, "scope": x.scope} for x in r.routes]}

    @r.add("GET", API + "/system", "ОС, ядро, архитектура")
    def system_info(q):
        return system.info()

    @r.add("GET", API + "/system/usage", "CPU, RAM, диск, сеть")
    def system_usage(q):
        return system.usage(q.app.data)

    @r.add("POST", API + "/system/restart", "Перезапустить сервис", scope="owner")
    def restart(q):
        return Response('{"restarting":true}', after=lambda: os.kill(os.getpid(), signal.SIGTERM))

    @r.add("GET", API + "/settings", "Настройки")
    def get_settings(q):
        return dict(q.app.settings(), api_port=q.app.db.get("api_port"))

    @r.add("GET", API + "/settings/schema", "Описание настроек")
    def settings_schema(q):
        return {name: dict(field.openapi(), default=schema.DEFAULTS[name])
                for name, field in schema.SETTINGS.items()}

    @r.add("PATCH", API + "/settings", "Изменить настройки", body=schema.SETTINGS, partial=True)
    def patch_settings(q):
        app = q.app
        with app.db.tx():
            old = app.settings()
            app.db.set("settings", dict(app.db.get("settings", {}), **q.body))
            app.core.validate()
            app.db.event("settings.updated", fields=sorted(q.body))
        if app.settings()["host"] != old["host"]:
            if app.certs.state().get("mode") != "manual":
                app.certs.self_signed()
                app.certs.next_check = 0
        return apply(app, dict(app.settings()))

    @r.add("POST", API + "/settings/reset", "Сбросить настройки, кроме адреса")
    def reset_settings(q):
        app = q.app
        with app.db.tx():
            app.db.set("settings", {"host": app.settings()["host"]})
            app.core.validate()
        return apply(app, dict(app.settings()))

    @r.add("GET", API + "/events", "Журнал изменений", query={
        "after_id": "только новее этого ID", "type": "тип события", "limit": "1..1000, по умолчанию 100"})
    def events(q):
        after = q.int_query("after_id", 0, 0, 10 ** 14)
        limit = q.int_query("limit", 100, 1, 1000)
        where, args = "id>?", [after]
        if q.query.get("type"):
            where += " AND type=?"
            args.append(q.query["type"])
        order = "ASC" if "after_id" in q.query else "DESC"
        rows = q.app.db.all("SELECT * FROM events WHERE {} ORDER BY id {} LIMIT ?".format(where, order),
                            args + [limit])
        return {"items": [dict(row, data=json.loads(row["data"])) for row in rows]}

    register_certificate(r)
    register_tokens(r)


def register_certificate(r):
    path = API + "/certificate"

    @r.add("GET", path, "Состояние SSL")
    def get(q):
        return {k: v for k, v in q.app.certs.state().items() if k != "stamp"}

    @r.add("GET", path + "/pem", "Публичная часть сертификата")
    def pem(q):
        return Response(q.app.certs.cert.read_bytes(), content_type="application/x-pem-file")

    @r.add("POST", path + "/renew", "Получить или продлить Let's Encrypt", body={
        "force": Field("bool", "Даже если ещё рано")})
    def renew(q):
        changed = q.app.certs.renew(force=q.body.get("force", False))
        return apply(q.app, {"changed": changed})

    @r.add("POST", path + "/self-signed", "Новый самоподписанный сертификат")
    def self_signed(q):
        q.app.certs.self_signed()
        return apply(q.app, {"sha256": q.app.certs.state()["sha256"]})

    @r.add("PUT", path, "Загрузить свой сертификат", body={
        "cert": Field("str", "PEM цепочка", required=True, multiline=True, low=1, high=100000),
        "key": Field("str", "PEM ключ", required=True, multiline=True, low=1, high=30000)})
    def upload(q):
        q.app.certs.upload(q.body["cert"], q.body["key"])
        return apply(q.app, {"sha256": q.app.certs.state()["sha256"]})


def register_tokens(r):
    path = API + "/tokens"

    @r.add("GET", API + "/token", "Права текущего токена и число дополнительных", scope="owner")
    def current(q):
        return {"scope": "owner", "extra_tokens": len(q.app.db.all("SELECT id FROM tokens"))}

    @r.add("POST", API + "/token/rotate", "Новый главный токен, старый сразу умирает", scope="owner")
    def rotate(q):
        token = new_token()
        with q.app.db.tx():
            q.app.db.set("token", token)
            q.app.db.event("token.rotated")
        return {"token": token}

    @r.add("GET", path, "Дополнительные токены", scope="owner")
    def list_tokens(q):
        return {"items": [token_info(row) for row in q.app.db.all("SELECT * FROM tokens ORDER BY id")]}

    @r.add("POST", path, "Создать токен, виден один раз", scope="owner", body={
        "name": Field("str", required=True, low=1, high=64),
        "scope": Field("str", "read = только чтение, видит ссылки пользователей; full = управление",
                       required=True, choices=("read", "full")),
        "expires_in_days": Field("num", low=0.001, high=36500)})
    def create(q):
        token, days = new_token(), q.body.get("expires_in_days")
        row = {"name": q.body["name"], "scope": q.body["scope"], "hash": token_hash(token), "created_at": now(),
               "expires_at": now() + int(days * 86400) if days else None}
        with q.app.db.tx():
            row["id"] = q.app.db.insert("tokens", row)
            q.app.db.event("token.created", id=row["id"])
        return dict(token_info(row), token=token)

    @r.add("DELETE", path + "/{id}", "Отозвать токен", scope="owner")
    def delete(q):
        with q.app.db.tx():
            if not q.app.db.one("SELECT id FROM tokens WHERE id=?", (q.params["id"],)):
                raise Error("token not found", 404)
            q.app.db.execute("DELETE FROM tokens WHERE id=?", (q.params["id"],))
            q.app.db.event("token.deleted", id=q.params["id"])
        return {"deleted": q.params["id"]}
