"""Limit the local HTTP API to loopback peers, hosts, and trusted browser origins."""

from ipaddress import ip_address
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

BROWSER_ORIGINS = (
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class LocalHTTPMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        origins = headers.getlist("origin")
        client = scope.get("client")
        try:
            peer = bool(client and ip_address(client[0]).is_loopback)
            host = urlsplit("//" + hosts[0]) if len(hosts) == 1 else None
            valid_host = (
                host is not None and host.hostname in LOCAL_HOSTS and host.username is None
                and host.port != 0 and not (host.path or host.query or host.fragment)
            )
        except ValueError:
            peer = valid_host = False

        same_origin = f"{scope.get('scheme', 'http')}://{hosts[0]}" if valid_host else None
        trusted_origin = not origins or len(origins) == 1 and (
            origins[0] in BROWSER_ORIGINS or origins[0] == same_origin
        )
        if not (peer and valid_host and trusted_origin):
            await JSONResponse({"detail": "LocalMind accepts requests from local clients only."}, status_code=403)(
                scope, receive, send,
            )
            return
        await self.app(scope, receive, send)
