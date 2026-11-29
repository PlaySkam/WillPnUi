import collections

from .. import config
from ..util import now
from .common import API, all_inbounds


def register(r):
    path = API + "/stats"

    @r.add("GET", path, "Общая статистика")
    def summary(q):
        at = now()
        users = q.app.db.all("SELECT * FROM users")
        return {
            "users": counts(users, q.app.online, at),
            "traffic": {"up": sum(u["up"] for u in users), "down": sum(u["down"] for u in users)},
            "inbounds": len(all_inbounds(q.app)),
            "core_running": q.app.core.alive(),
        }

    @r.add("GET", path + "/online", "Кто онлайн")
    def online(q):
        names = {row["id"]: row["name"] for row in q.app.db.all("SELECT id,name FROM users")}
        items = [{"id": uid, "name": names[uid], "ips": sorted(ips)}
                 for uid, ips in q.app.online.items() if uid in names]
        return {"count": len(items), "items": items}

    @r.add("GET", path + "/top", "Топ по трафику", query={"limit": "1..100, по умолчанию 10"})
    def top(q):
        return {"items": q.app.db.all("SELECT id,name,up,down,up+down AS total FROM users "
                                      "ORDER BY total DESC LIMIT ?", (q.int_query("limit", 10, 1, 100),))}

    @r.add("GET", path + "/daily", "Трафик сервера по дням", query={"days": "1..400, по умолчанию 30"})
    def daily(q):
        return {"items": q.app.db.all("SELECT day,SUM(up) AS up,SUM(down) AS down FROM traffic "
                                      "GROUP BY day ORDER BY day DESC LIMIT ?", (q.int_query("days", 30, 1, 400),))}

    @r.add("GET", path + "/inbounds", "Трафик по протоколам")
    def by_inbound(q):
        return {"items": [{"id": row["id"], "name": row["name"], "up": row["up"], "down": row["down"]}
                          for row in all_inbounds(q.app)]}

    @r.add("GET", path + "/expiring", "У кого скоро закончится срок", query={"days": "1..365, по умолчанию 3"})
    def expiring(q):
        at = now()
        until = at + q.int_query("days", 3, 1, 365) * 86400
        return {"items": q.app.db.all(
            "SELECT id,name,external_id,expires_at FROM users "
            "WHERE enabled=1 AND expires_at>? AND expires_at<=? ORDER BY expires_at", (at, until))}

    @r.add("GET", path + "/low-traffic", "У кого скоро закончится трафик", query={
        "percent": "использовано не меньше N %, по умолчанию 80"})
    def low_traffic(q):
        percent = q.int_query("percent", 80, 1, 100)
        return {"items": q.app.db.all(
            "SELECT id,name,external_id,traffic_limit,up+down AS used FROM users "
            "WHERE enabled=1 AND traffic_limit>0 AND (up+down)*100.0>=traffic_limit*1.0*?", (percent,))}


def counts(users, online, at):
    found = collections.Counter(config.status(user, at) for user in users)
    result = {name: found[name] for name in ("active", "disabled", "expired", "limited")}
    result.update(total=len(users), online=sum(1 for user in users if user["id"] in online))
    return result
