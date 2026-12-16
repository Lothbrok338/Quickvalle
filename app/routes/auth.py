from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import contexto
from ..security import csrf_token, hash_password, usuario_actual, verificar_csrf, verify_password
from ..services import accesos, common
from ..ui import templates

router = APIRouter()
MIN_CLAVE = 10


@router.get("/login")
def login_form(request: Request):
    if request.session.get("uid"):
        return RedirectResponse("/panel", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"csrf": csrf_token(request), "error": None})


def _login_error(request: Request, msg: str, codigo: int):
    return templates.TemplateResponse(request, "login.html", {"csrf": csrf_token(request), "error": msg}, status_code=codigo)


@router.post("/login")
async def login(request: Request, email: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    await verificar_csrf(request)
    email = email.lower().strip()[:120]
    if accesos.bloqueado(db, email):
        accesos.registrar(db, "BLOQUEADO", email=email, detalle="demasiados intentos fallidos")
        db.commit()
        return _login_error(request, f"Demasiados intentos. Espera {accesos.VENTANA_MIN} minutos o pide ayuda al administrador.", 429)
    u = db.scalar(select(m.Usuario).where(m.Usuario.email == email))
    if not u or not verify_password(password, u.pass_hash):
        accesos.registrar(db, "LOGIN_FALLIDO", u, email, "usuario inexistente" if not u else "contraseña incorrecta")
        db.commit()
        return _login_error(request, "Correo o contraseña incorrectos.", 401)
    if not u.activo:
        accesos.registrar(db, "LOGIN_FALLIDO", u, email, "usuario desactivado")
        db.commit()
        return _login_error(request, "Correo o contraseña incorrectos.", 401)
    request.session.clear()
    request.session["uid"] = u.id
    u.ultimo_acceso = u.ultima_actividad = dt.datetime.now()
    accesos.registrar(db, "LOGIN_OK", u)
    db.commit()
    return RedirectResponse("/cuenta" if u.debe_cambiar_clave else "/panel", status_code=303)


@router.post("/logout")
async def logout(request: Request, db: Session = Depends(get_db)):
    await verificar_csrf(request)
    uid = request.session.get("uid")
    u = db.get(m.Usuario, uid) if uid else None
    if u:
        accesos.registrar(db, "LOGOUT", u)
        db.commit()
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/cuenta", response_class=HTMLResponse)
def cuenta(request: Request, ok: int = 0, err: str = "", db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    mios = list(db.scalars(select(m.Acceso).where(m.Acceso.usuario_id == u.id).order_by(m.Acceso.id.desc()).limit(12)))
    ctx = contexto(request, db, u, "cuenta", mios=mios, ok=ok, err=err, min_clave=MIN_CLAVE,
                   dispositivo=accesos.dispositivo, forzado=u.debe_cambiar_clave)
    return templates.TemplateResponse(request, "cuenta.html", ctx)


@router.post("/cuenta")
async def cuenta_cambiar(request: Request, actual: str = Form(...), nueva: str = Form(...), repetir: str = Form(...),
                         db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    await verificar_csrf(request)
    if not verify_password(actual, u.pass_hash):
        return RedirectResponse("/cuenta?err=La contraseña actual no es correcta", status_code=303)
    if len(nueva) < MIN_CLAVE:
        return RedirectResponse(f"/cuenta?err=La nueva contraseña debe tener al menos {MIN_CLAVE} caracteres", status_code=303)
    if nueva != repetir:
        return RedirectResponse("/cuenta?err=Las contraseñas nuevas no coinciden", status_code=303)
    if nueva == actual:
        return RedirectResponse("/cuenta?err=La nueva contraseña debe ser distinta de la actual", status_code=303)
    u.pass_hash, u.debe_cambiar_clave = hash_password(nueva), False
    accesos.registrar(db, "CLAVE", u, detalle="cambió su contraseña")
    common.evento(db, u, "CLAVE", "usuario", u.id, u.sede_id)
    db.commit()
    return RedirectResponse("/panel" if request.session.get("uid") else "/login", status_code=303)
