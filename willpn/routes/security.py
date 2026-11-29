from .. import schema
from ..schema import Field
from ..util import LOG_FILES, Error, tail
from .common import API

IP = Field("str", "IPv4 или IPv6", required=True, high=45, check=schema.check_ip)


def register(r):
    path = API + "/security"

    @r.add("GET", path, "Заблокированные IP и счётчики защиты", scope="full")
    def state(q):
        return dict(q.app.guard.state(), api_allow_ips=q.app.settings()["api_allow_ips"])

    @r.add("POST", path + "/ban", "Заблокировать IP", body={
        "ip": IP, "minutes": Field("int", "По умолчанию 1440", low=1, high=525600)})
    def ban(q):
        q.app.guard.ban(q.body["ip"], q.body.get("minutes", 1440) * 60, "manual")
        q.app.db.event("security.banned", ip=q.body["ip"])
        return q.app.guard.state()

    @r.add("POST", path + "/unban", "Разблокировать IP", body={"ip": IP})
    def unban(q):
        if not q.app.guard.unban(q.body["ip"]):
            raise Error("this IP is not banned", 404)
        q.app.db.event("security.unbanned", ip=q.body["ip"])
        return q.app.guard.state()

    @r.add("GET", API + "/logs", "Логи из файлов", scope="full", query={
        "file": " | ".join(LOG_FILES) + ", по умолчанию willpn",
        "lines": "1..5000, по умолчанию 200",
        "contains": "фильтр по подстроке"})
    def logs(q):
        name = q.query.get("file", "willpn")
        if name not in LOG_FILES:
            raise Error("file: allowed values: " + ", ".join(LOG_FILES), 422)
        lines = q.int_query("lines", 200, 1, 5000)
        needle = q.query.get("contains", "").lower()
        return {"file": name, "lines": tail(q.app.data / "logs" / (name + ".log"), needle, lines)}
