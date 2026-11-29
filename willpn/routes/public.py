import base64

from .. import config, links
from ..http_server import Response
from ..util import Error, now
from .common import user_links


def register(r):
    @r.add("GET", "/sub/{token}", "Подписка для клиента", scope="public",
           query={"format": "base64 (по умолчанию) | plain | json"})
    def subscription(q):
        app = q.app
        user = app.db.one("SELECT * FROM users WHERE sub_token=?", (q.params["token"],))
        if not user:
            raise Error("not found", 404)
        settings = app.settings()
        state = config.status(user, now())
        items = user_links(app, user) if state == "active" else []

        kind = q.query.get("format", "base64")
        if kind == "json":
            return {"name": user["name"], "status": state, "expires_at": user["expires_at"],
                    "traffic_limit": user["traffic_limit"], "used": user["up"] + user["down"], "links": items}
        if kind not in ("base64", "plain"):
            raise Error("invalid format", 422)

        text = links.subscription(items) if kind == "base64" else "\n".join(item["link"] for item in items)
        return Response(text, content_type="text/plain; charset=utf-8", headers={
            "Profile-Title": "base64:" + base64.b64encode(settings["subscription_title"].encode()).decode(),
            "Profile-Update-Interval": str(settings["subscription_update_hours"]),
            "Subscription-Userinfo": "upload={}; download={}; total={}; expire={}".format(
                user["up"], user["down"], user["traffic_limit"], user["expires_at"] or 0),
        })
