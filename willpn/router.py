import re

from . import schema
from .http_server import Response, to_json

NUMBERS = ("id", "inbound_id")


class Route:
    def __init__(self, method, path, handler, summary, scope, body, query, partial, big_body):
        self.method = method
        self.path = path
        self.handler = handler
        self.summary = summary
        self.scope = scope or ("read" if method == "GET" else "full")
        self.body = body
        self.query = query or {}
        self.partial = partial
        self.big_body = big_body
        self.group = handler.__module__.rsplit(".", 1)[-1]
        self.regex = re.compile(re.sub(r"\{(\w+)\}", self._param, path.replace(".", r"\.")))

    @staticmethod
    def _param(match):
        name = match.group(1)
        pattern = "[0-9]{1,18}" if name in NUMBERS else "[^/]{1,200}"
        return "(?P<{}>{})".format(name, pattern)


class Router:
    def __init__(self):
        self.routes = []

    def add(self, method, path, summary, scope=None, body=None, query=None, partial=False, big_body=False):
        def register(handler):
            self.routes.append(Route(method, path, handler, summary, scope, body, query, partial, big_body))
            return handler
        return register

    def match(self, method, path):
        other_method = False
        for route in self.routes:
            found = route.regex.fullmatch(path)
            if not found:
                continue
            if route.method != method:
                other_method = True
                continue
            params = {k: int(v) if k in NUMBERS else v for k, v in found.groupdict().items()}
            return route, params, False
        return None, {}, other_method

    @staticmethod
    def call(route, request):
        if route.body is not None:
            request.body = schema.clean(route.body, request.body, route.partial)
        result = route.handler(request)
        return result if isinstance(result, Response) else to_json(result)

    def openapi(self, version, host, port):
        paths = {}
        for route in self.routes:
            params = [{"name": n, "in": "path", "required": True,
                       "schema": {"type": "integer" if n in NUMBERS else "string"}}
                      for n in re.findall(r"\{(\w+)\}", route.path)]
            params += [{"name": n, "in": "query", "description": d, "schema": {"type": "string"}}
                       for n, d in route.query.items()]
            operation = {
                "operationId": route.group + "_" + route.handler.__name__,
                "summary": route.summary,
                "tags": [route.group],
                "parameters": params,
                "x-token-scope": route.scope,
                "security": [] if route.scope == "public" else [{"token": []}],
                "responses": {"200": {"description": "OK"}},
            }
            if route.body is not None:
                required = [] if route.partial else [k for k, f in route.body.items() if f.required]
                body = {"type": "object", "additionalProperties": False,
                        "properties": {k: f.openapi() for k, f in route.body.items()}}
                if required:
                    body["required"] = required
                operation["requestBody"] = {"required": bool(required),
                                            "content": {"application/json": {"schema": body}}}
            paths.setdefault(route.path, {})[route.method.lower()] = operation
        return {
            "openapi": "3.1.0",
            "info": {"title": "WillPn API", "version": version},
            "servers": [{"url": "https://{}:{}".format(host, port)}],
            "components": {"securitySchemes": {"token": {"type": "http", "scheme": "bearer"}}},
            "paths": paths,
        }
