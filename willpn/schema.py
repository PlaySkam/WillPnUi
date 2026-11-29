import ipaddress
import re

from .util import Error

MAX_INT = 2 ** 60
TYPES = {"str": str, "int": int, "num": (int, float), "bool": bool, "list": list, "obj": dict}
JSON_TYPES = {"str": "string", "int": "integer", "num": "number", "bool": "boolean",
              "list": "array", "obj": "object"}


class Field:
    def __init__(self, kind, doc="", required=False, nullable=False, low=None, high=None,
                 choices=None, pattern=None, item=None, check=None, multiline=False):
        self.kind = kind
        self.doc = doc
        self.required = required
        self.nullable = nullable
        self.low = low
        self.high = high
        self.choices = choices
        self.pattern = pattern
        self.item = item
        self.check = check
        self.multiline = multiline

    def clean(self, name, value):
        def bad(reason):
            return Error("{}: {}".format(name, reason), 422)

        if value is None:
            if self.nullable:
                return None
            raise bad("null is not allowed")
        if not isinstance(value, TYPES[self.kind]) or (self.kind != "bool" and isinstance(value, bool)):
            raise bad("expected " + self.kind)

        if self.kind != "obj":
            size = len(value) if self.kind in ("str", "list") else value
            if self.low is not None and not size >= self.low:
                raise bad("minimum is {}".format(self.low))
            if self.high is not None and not size <= self.high:
                raise bad("maximum is {}".format(self.high))

        if self.kind == "str":
            for c in value:
                code = ord(c)
                if 0xD800 <= code <= 0xDFFF or code == 127 or (
                        code < 32 and not (self.multiline and c in "\r\n\t")):
                    raise bad("invalid characters")
            if self.pattern and not re.fullmatch(self.pattern, value):
                raise bad("invalid format")
        if self.choices is not None and value not in self.choices:
            raise bad("allowed values: " + ", ".join(map(str, self.choices)))
        if self.item:
            value = [self.item.clean("{}[{}]".format(name, i), v) for i, v in enumerate(value)]
        if self.check:
            try:
                value = self.check(value)
            except ValueError as e:
                raise bad(str(e)) from e
        return value

    def openapi(self):
        kind = JSON_TYPES[self.kind]
        out = {"type": [kind, "null"] if self.nullable else kind}
        if self.doc:
            out["description"] = self.doc
        if self.choices is not None:
            out["enum"] = list(self.choices) + ([None] if self.nullable else [])
        if self.pattern:
            out["pattern"] = "^(?:{})$".format(self.pattern)
        suffix = {"str": "Length", "list": "Items"}.get(self.kind)
        for key, value in (("min", self.low), ("max", self.high)):
            if value is not None:
                out[key + suffix if suffix else key + "imum"] = value
        if self.kind == "list":
            out["items"] = self.item.openapi() if self.item else {}
        return out


def clean(fields, data, partial=False):
    if not isinstance(data, dict):
        raise Error("expected a JSON object", 422)
    unknown = set(data) - set(fields)
    if unknown:
        raise Error("unknown fields: " + ", ".join(sorted(unknown)), 422)
    if not partial:
        missing = [k for k, f in fields.items() if f.required and k not in data]
        if missing:
            raise Error("required fields: " + ", ".join(missing), 422)
    return {k: fields[k].clean(k, v) for k, v in data.items()}


def check_host(value):
    try:
        return str(ipaddress.IPv4Address(value))
    except ValueError:
        pass
    if re.fullmatch(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", value):
        return value
    raise ValueError("expected an IPv4 address or a domain")


def check_ip(value):
    return str(ipaddress.ip_address(value))


def check_ipv4(value):
    return str(ipaddress.IPv4Address(value))


def check_network(value):
    return str(ipaddress.ip_network(value, strict=False))


DOMAIN = r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}"
PORT = r"(6553[0-5]|655[0-2][0-9]|65[0-4][0-9]{2}|6[0-4][0-9]{3}|[1-5][0-9]{4}|[1-9][0-9]{0,3})"
USER_NAME = r"[\w.@+ -]+"
KINDS = ("vless-reality", "vless-xhttp-reality", "vless-tls", "vless-xhttp-tls", "hysteria2")
FINGERPRINTS = ("chrome", "firefox", "safari", "ios", "android", "edge", "random", "randomized")

USER_EDIT = {
    "name": Field("str", "Уникальное имя", low=1, high=64, pattern=USER_NAME),
    "note": Field("str", "Заметка", high=500),
    "external_id": Field("str", "Ваш ID, например Telegram ID", nullable=True, low=1, high=128),
    "enabled": Field("bool", "Включен"),
    "expires_at": Field("int", "Unix-время окончания, null = бессрочно", nullable=True, low=0, high=2 ** 40),
    "expires_in_days": Field("num", "Срок в днях от текущего момента", low=0, high=36500),
    "traffic_limit": Field("int", "Лимит в байтах, 0 = безлимит", low=0, high=MAX_INT),
    "traffic_limit_gb": Field("num", "Лимит в ГБ, 0 = безлимит", low=0, high=10 ** 7),
    "reset_days": Field("int", "Сброс трафика каждые N дней, 0 = никогда", low=0, high=3650),
    "inbounds": Field("list", "ID протоколов, null = все", nullable=True, high=200,
                      item=Field("int", low=1, high=MAX_INT)),
}
USER_CREATE = dict(USER_EDIT)
USER_CREATE["name"] = Field("str", "Уникальное имя", required=True, low=1, high=64, pattern=USER_NAME)

INBOUND_EDIT = {
    "name": Field("str", "Название в клиенте", low=1, high=100),
    "port": Field("int", low=1, high=65535),
    "enabled": Field("bool"),
    "sort": Field("int", "Порядок в подписке", low=0, high=10000),
    "sni": Field("str", "Сайт маскировки REALITY", pattern=DOMAIN, high=253),
    "target": Field("str", "Адрес REALITY target, host:port", pattern=DOMAIN + ":" + PORT),
    "fingerprint": Field("str", "Отпечаток TLS клиента", choices=FINGERPRINTS),
    "path": Field("str", "Путь XHTTP", pattern=r"/[A-Za-z0-9/_-]{0,100}"),
    "mode": Field("str", "Режим XHTTP", choices=("auto", "packet-up", "stream-up", "stream-one")),
    "obfs_password": Field("str", "Hysteria Salamander, null = выключить", nullable=True,
                           pattern=r"[A-Za-z0-9_-]{8,100}"),
}
INBOUND_CREATE = dict(INBOUND_EDIT)
INBOUND_CREATE["kind"] = Field("str", "Тип протокола", required=True, choices=KINDS)
INBOUND_CREATE["port"] = Field("int", required=True, low=1, high=65535)

SETTINGS = {
    "host": Field("str", "IP или домен сервера", high=253, check=check_host),
    "subscription_title": Field("str", "Название подписки", low=1, high=50),
    "subscription_update_hours": Field("int", low=1, high=168),
    "auto_update": Field("bool", "Автоматически обновлять Xray"),
    "update_interval_hours": Field("int", low=1, high=720),
    "block_bittorrent": Field("bool"),
    "block_smtp": Field("bool", "Блокировать порт 25 (защита от спама)"),
    "blocked_domains": Field("list", "Домены вместе с поддоменами", high=5000,
                             item=Field("str", pattern=DOMAIN, high=253)),
    "blocked_ips": Field("list", "IP или CIDR", high=5000, item=Field("str", high=50, check=check_network)),
    "dns_servers": Field("list", "DNS для VPN, пусто = системный", high=8,
                         item=Field("str", high=15, check=check_ipv4)),
    "log_level": Field("str", choices=("debug", "info", "warning", "error", "none")),
    "api_allow_ips": Field("list", "IP или подсети, которым открыт API, пусто = всем", high=100,
                           item=Field("str", high=50, check=check_network)),
}
DEFAULTS = {
    "host": "127.0.0.1",
    "subscription_title": "VPN",
    "subscription_update_hours": 12,
    "auto_update": True,
    "update_interval_hours": 24,
    "block_bittorrent": True,
    "block_smtp": True,
    "blocked_domains": [],
    "blocked_ips": [],
    "dns_servers": [],
    "log_level": "warning",
    "api_allow_ips": [],
}
