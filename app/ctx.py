"""IP y dispositivo de la petición en curso, para que cada evento de auditoría los lleve."""
from contextvars import ContextVar

ip_var: ContextVar[str] = ContextVar("ip", default="")
agente_var: ContextVar[str] = ContextVar("agente", default="")


class ContextoPeticion:
    """Middleware ASGI puro (sin BaseHTTPMiddleware) que fija IP y agente en el contexto."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            cliente = scope.get("client")
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
            ip_var.set(cliente[0] if cliente else "")
            agente_var.set(headers.get("user-agent", "")[:240])
        await self.app(scope, receive, send)
