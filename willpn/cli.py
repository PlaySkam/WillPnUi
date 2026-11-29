import argparse
import http.client
import json
import logging
import os
import signal
import sqlite3
import ssl
import sys
import threading

from . import __version__
from .app import App, new_token
from .util import Error, log, setup_logging


def serve(app, args):
    from . import routes
    from .http_server import Server

    if not app.db.get("initialized"):
        app.initialize()
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())

    app.certs.ensure()
    server = Server(("0.0.0.0", app.db.get("api_port")), app, routes.build())
    try:
        app.start()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        log("WillPn {}: API on port {}".format(__version__, app.db.get("api_port")))
        while not stop.wait(1):
            pass
        log("Stopping")
        server.shutdown()
    finally:
        app.close()
        log("Stopped")


def init(app, args):
    app.initialize(args.host, args.port, args.flag)


def info(app, args):
    host, port = app.settings()["host"], app.db.get("api_port")
    if not port:
        raise Error("not initialized")
    cert = app.certs.state()
    print("API:    https://{}:{}/api/v1".format(host, port))
    print("Token:  {}".format(app.db.get("token")))
    if cert.get("mode") == "letsencrypt":
        print("SSL:    Let's Encrypt, trusted, renews automatically")
    else:
        print("SSL:    {}, SHA-256 {}".format(cert.get("mode"), cert.get("sha256")))
        if cert.get("error"):
            print("        Let's Encrypt error: {}".format(cert["error"][-400:]))
            print("        Port 80/tcp must be open from the internet. Retry runs every hour.")
    print("Protocols:")
    for row in app.db.all("SELECT * FROM inbounds ORDER BY sort,id"):
        proto = "udp" if row["kind"] == "hysteria2" else "tcp"
        state = "" if row["enabled"] else " (disabled)"
        print("  {:>5}/{}  {}{}".format(row["port"], proto, row["name"], state))


def token(app, args):
    if args.action == "rotate":
        with app.db.tx():
            app.db.set("token", new_token())
            app.db.event("token.rotated")
    print(app.db.get("token"))


def port(app, args):
    print(app.db.get("api_port", ""))


def call_api(app, method, path, body=None):
    context = ssl._create_unverified_context()
    conn = http.client.HTTPSConnection("127.0.0.1", app.db.get("api_port"), context=context, timeout=300)
    conn.request(method.upper(), "/api/v1/" + path.lstrip("/"), body=body.encode() if body else None,
                 headers={"Authorization": "Bearer " + str(app.db.get("token"))})
    response = conn.getresponse()
    return response.status, response.read().decode()


def api(app, args):
    code, text = call_api(app, args.method, args.path, args.json)
    try:
        text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except ValueError:
        pass
    print(text)
    return 0 if code < 400 else 1


def health(app, args):
    code, _ = call_api(app, "GET", "health")
    return 0 if code == 200 else 1


def main():
    parser = argparse.ArgumentParser(prog="willpn")
    commands = parser.add_subparsers(dest="command")
    commands.required = True

    commands.add_parser("serve").set_defaults(run=serve)
    command = commands.add_parser("init")
    command.add_argument("--host")
    command.add_argument("--port", type=int, choices=range(1, 65536), metavar="PORT")
    command.add_argument("--flag")
    command.set_defaults(run=init)
    commands.add_parser("info").set_defaults(run=info)
    commands.add_parser("port").set_defaults(run=port)
    commands.add_parser("health").set_defaults(run=health)
    command = commands.add_parser("token")
    command.add_argument("action", nargs="?", choices=("show", "rotate"), default="show")
    command.set_defaults(run=token)
    command = commands.add_parser("api", help="willpn api POST users '{\"name\":\"ivan\"}'")
    command.add_argument("method")
    command.add_argument("path")
    command.add_argument("json", nargs="?")
    command.set_defaults(run=api)

    args = parser.parse_args()
    os.umask(0o077)
    try:
        app = App()
        setup_logging(app.data, files=args.command in ("serve", "init"))
        return args.run(app, args) or 0
    except (Error, OSError, sqlite3.Error, http.client.HTTPException) as e:
        if args.command in ("serve", "init"):
            log("Error: {}".format(e), logging.ERROR)
        else:
            print("Error: {}".format(e), file=sys.stderr)
        return 1
