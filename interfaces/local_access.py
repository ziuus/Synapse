"""Local-only defaults for Synapse launchers and browser access.

This is a boundary for the bundled loopback UI, not user authentication.
"""

LOOPBACK_HOST = "127.0.0.1"
API_PORT = 8000
WEB_PORT = 7860

_LOCAL_HOSTS = {
    b"127.0.0.1", b"localhost", b"127.0.0.1:8000", b"localhost:8000",
}
LOCAL_ORIGINS = (
    "http://127.0.0.1:8000", "http://localhost:8000",
    "http://127.0.0.1:3000", "http://localhost:3000",
)
_ALLOWED_ORIGINS = frozenset(origin.encode("ascii") for origin in LOCAL_ORIGINS)


class LocalBrowserGate:
    """Reject unexpected browser Host/Origin before entering any API handler."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        def values(name):
            return [value for key, value in scope.get("headers", []) if key.lower() == name]

        hosts, origins = values(b"host"), values(b"origin")
        if len(hosts) != 1 or hosts[0].lower() not in _LOCAL_HOSTS:
            await self.reject(scope, send, 400)
            return
        if (len(origins) > 1 or (origins and origins[0] not in _ALLOWED_ORIGINS) or
                (not origins and b"cross-site" in values(b"sec-fetch-site"))):
            await self.reject(scope, send, 403)
            return
        await self.app(scope, receive, send)

    @staticmethod
    async def reject(scope, send, status):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = b"Local browser access only."
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", b"text/plain; charset=utf-8"),
            (b"content-length", str(len(body)).encode("ascii")),
        ]})
        await send({"type": "http.response.body", "body": body})


def install_local_access(app):
    from starlette.middleware.cors import CORSMiddleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(LOCAL_ORIGINS),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Accept", "Content-Type"],
    )
    # The last added Starlette middleware is outermost; reject unexpected
    # Host/Origin even for requests that would not require a CORS preflight.
    app.add_middleware(LocalBrowserGate)


def run_api(*, reload=False):
    import uvicorn
    uvicorn.run("interfaces.api:app", host=LOOPBACK_HOST, port=API_PORT, reload=reload)


def run_legacy_web(build_ui):
    demo = build_ui()
    demo.queue()
    demo.launch(server_name=LOOPBACK_HOST, server_port=WEB_PORT, share=False)
