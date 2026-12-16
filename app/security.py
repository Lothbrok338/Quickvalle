from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import datetime as dt
import os
import time

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import models as m
from .db import get_db


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def verify_password(pw: str, almacenado: str) -> bool:
    try:
        _, s, h = almacenado.split("$")
        salt, esperado = base64.b64decode(s), base64.b64decode(h)
        calc = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc, esperado)
    except Exception:  # noqa: BLE001
        return False


def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(24)
        request.session["csrf"] = tok
    return tok


async def verificar_csrf(request: Request) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    if request.session.get("vista_sede") and request.url.path != "/logout":
        raise HTTPException(403, "Estás en la vista de una sede (solo lectura). Sal de ella para hacer cambios.")
    esperado = request.session.get("csrf")
    recibido = request.headers.get("x-csrf-token")
    if not recibido:
        try:
            form = await request.form()
            recibido = form.get("csrf")
        except Exception:  # noqa: BLE001
            recibido = None
    if not esperado or not recibido or not hmac.compare_digest(str(esperado), str(recibido)):
        raise HTTPException(403, "Sesión o token inválido. Recarga la página.")


IDLE_MIN = int(os.environ.get("SESION_INACTIVIDAD_MIN", "120"))


class CambioClave(Exception):
    """El usuario debe definir una contraseña propia antes de seguir."""


def usuario_actual(request: Request, db: Session = Depends(get_db)) -> m.Usuario:
    from .services import accesos

    uid = request.session.get("uid")
    u = db.get(m.Usuario, uid) if uid else None
    if not u or not u.activo:
        request.session.clear()
        raise HTTPException(status_code=401, detail="No autenticado")
    ahora = time.time()
    if ahora - request.session.get("last", ahora) > IDLE_MIN * 60:
        accesos.registrar(db, "EXPIRADA", u, detalle=f"inactividad > {IDLE_MIN} min")
        db.commit()
        request.session.clear()
        raise HTTPException(status_code=401, detail="Sesión expirada por inactividad")
    request.session["last"] = ahora
    if u.ultima_actividad is None or (dt.datetime.now() - u.ultima_actividad).total_seconds() > 60:
        u.ultima_actividad = dt.datetime.now()
        db.commit()
    if u.debe_cambiar_clave and request.url.path not in ("/cuenta", "/logout"):
        raise CambioClave()
    sid = request.session.get("vista_sede")
    if sid and u.rol == "ADMIN":
        # El administrador mira la app tal como la ve el encargado de esa sede. Es un usuario virtual
        # (no existe en la base) y todo lo que escribe queda bloqueado en verificar_csrf.
        sede = db.get(m.Sede, sid)
        if sede is not None:
            virtual = m.Usuario(id=u.id, email=u.email, nombre=f"Encargado de ingresos · {sede.nombre}", rol="CONTADOR",
                                sede_id=sede.id, activo=True, pass_hash="", debe_cambiar_clave=False)
            virtual.sede = sede
            return virtual
    return u


def solo_admin(u: m.Usuario = Depends(usuario_actual)) -> m.Usuario:
    if u.rol != "ADMIN":
        raise HTTPException(403, "Solo el administrador nacional puede hacer esto")
    return u


def puede_escribir(u: m.Usuario) -> bool:
    return u.rol in ("ADMIN", "CONTADOR")


def puede_ver_sede(u: m.Usuario, sede_id: int | None) -> bool:
    if u.rol == "ADMIN":
        return True
    return sede_id is not None and u.sede_id == sede_id
