from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .config import settings
from .routes import admin, auth, ops
from .ctx import ContextoPeticion
from .security import CambioClave, verificar_csrf
from .services import seed
from .ui import templates

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("quickvalle")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.secret_is_ephemeral and settings.entorno == "prod":
        log.warning("SECRET_KEY no definida: las sesiones se invalidan en cada reinicio")
    seed.inicializar()
    yield


app = FastAPI(title="QuickValle", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(ContextoPeticion)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, same_site="lax", https_only=settings.cookie_seguro,
                   max_age=60 * 60 * 12, session_cookie="qv_sesion")
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")
app.include_router(auth.router)
app.include_router(ops.router, dependencies=[Depends(verificar_csrf)])
app.include_router(admin.router, dependencies=[Depends(verificar_csrf)])


@app.get("/salud", include_in_schema=False)
def salud():
    return {"ok": True}


@app.exception_handler(CambioClave)
async def cambio_clave(request: Request, exc: CambioClave):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"ok": False, "error": "Debes cambiar tu contraseña antes de continuar"}, status_code=403)
    return RedirectResponse("/cuenta", status_code=303)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    quiere_json = request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", "")
    if exc.status_code == 401 and not quiere_json:
        return RedirectResponse("/login", status_code=303)
    if quiere_json:
        return JSONResponse({"ok": False, "error": exc.detail}, status_code=exc.status_code)
    return templates.TemplateResponse(request, "error.html", {"codigo": exc.status_code, "detalle": exc.detail},
                                      status_code=exc.status_code)
