from ..schema import Field
from ..util import Error
from .common import API


def set_enabled(app, enabled, force=False):
    app.db.set("core_enabled", enabled)
    if not app.core.apply(force=force):
        raise Error(app.core.last_error or "Xray did not respond", 502)
    app.db.event("core.started" if enabled else "core.stopped")
    return app.core.status()


def register(r):
    path = API + "/core"

    @r.add("GET", path, "Состояние Xray")
    def status(q):
        return q.app.core.status()

    @r.add("POST", path + "/start", "Запустить")
    def start(q):
        return set_enabled(q.app, True)

    @r.add("POST", path + "/stop", "Остановить, переживает перезагрузку VPS")
    def stop(q):
        return set_enabled(q.app, False)

    @r.add("POST", path + "/restart", "Перезапустить")
    def restart(q):
        return set_enabled(q.app, True, force=True)

    @r.add("GET", path + "/version", "Версия")
    def version(q):
        return {"version": q.app.core.version()}

    @r.add("GET", path + "/config", "Конфиг с приватными ключами", scope="full")
    def get_config(q):
        return q.app.core.make_config()

    @r.add("POST", path + "/validate", "Проверить текущий конфиг")
    def validate(q):
        q.app.core.validate()
        return {"valid": True}

    @r.add("GET", path + "/logs", "Логи Xray", scope="full", query={
        "lines": "1..2000, по умолчанию 200", "contains": "фильтр по подстроке"})
    def logs(q):
        needle = q.query.get("contains", "").lower()
        rows = [line for line in list(q.app.core.logs) if needle in line.lower()]
        return {"lines": rows[-q.int_query("lines", 200, 1, 2000):]}

    @r.add("DELETE", path + "/logs", "Очистить буфер логов")
    def clear_logs(q):
        q.app.core.logs.clear()
        return {"cleared": True}

    @r.add("GET", path + "/update", "Есть ли обновление")
    def check_update(q):
        return q.app.core.check_update()

    @r.add("POST", path + "/update", "Обновить до последней или указанной версии", body={
        "version": Field("str", "Например v26.11.9", pattern=r"v[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}")})
    def update(q):
        return q.app.core.update(q.body.get("version"))

    @r.add("POST", path + "/rollback", "Вернуть предыдущую версию")
    def rollback(q):
        return q.app.core.rollback()
