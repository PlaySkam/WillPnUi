from ..router import Router
from . import backup, core, inbounds, public, security, server, stats, users


def build():
    router = Router()
    for module in (server, users, inbounds, stats, core, backup, security, public):
        module.register(router)
    return router
