"""Administración (solo administrador nacional): sedes, usuarios, plantilla SAP, parámetros y auditoría."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from quickvalle_core import sap

from .. import models as m
from ..db import get_db
from ..deps import contexto
from ..security import hash_password, solo_admin
from ..services import accesos as acc
from ..services import asientos, common, reconcile
from ..ui import templates

router = APIRouter(prefix="/admin")

CAMPOS_SEDE_TXT = ["sociedad", "tipo_doc", "moneda", "glosa_caja", "asig_caja", "texto_cab_qr", "ref_qr",
                   "texto_cab_tarj", "ref_tarj", "asig_tarjeta", "asig_atc"]
CAMPOS_SEDE_NUM = ["centro_beneficio", "cuenta_qr", "cuenta_tarjeta", "cuenta_caja", "max_debes"]


@router.get("")
def admin_raiz():
    return RedirectResponse("/admin/sedes", status_code=303)


def _ctx(request, db, u, seccion, **extra):
    return contexto(request, db, u, "admin", seccion=seccion, **extra)


# --------------------------------------------------------------------------- sedes

@router.get("/sedes", response_class=HTMLResponse)
def sedes(request: Request, editar: int | None = None, ok: int = 0, err: str = "", db: Session = Depends(get_db),
          u: m.Usuario = Depends(solo_admin)):
    todas = list(db.scalars(select(m.Sede).order_by(m.Sede.nombre)))
    sel = next((s for s in todas if s.id == editar), None)
    cfg = common.cfg_sede(sel) if sel else dict(common.DEFAULT_SEDE_CFG)
    return templates.TemplateResponse(request, "admin_sedes.html", _ctx(
        request, db, u, "sedes", todas=todas, sel=sel, nueva=(editar == 0), cfg=cfg, ok=ok, err=err,
        campos_txt=CAMPOS_SEDE_TXT, campos_num=CAMPOS_SEDE_NUM))


@router.post("/sedes")
async def sedes_guardar(request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    f = await request.form()
    sid = int(f.get("id") or 0)
    codigo, nombre = str(f.get("codigo", "")).strip().upper(), str(f.get("nombre", "")).strip()
    siu = common.norm(f.get("siu_nombre") or nombre)
    if not codigo or not nombre:
        return RedirectResponse(f"/admin/sedes?editar={sid}&err=Código y nombre son obligatorios", status_code=303)
    cfg: dict = {}
    for k in CAMPOS_SEDE_TXT:
        cfg[k] = str(f.get(k, "")).strip()
    for k in CAMPOS_SEDE_NUM:
        v = str(f.get(k, "")).strip()
        if v and not v.isdigit():
            return RedirectResponse(f"/admin/sedes?editar={sid}&err=«{k}» debe ser numérico", status_code=303)
        cfg[k] = int(v) if v else common.DEFAULT_SEDE_CFG[k]
    cfg["ciudades"] = [common.norm(x) for x in str(f.get("ciudades", "")).split(",") if x.strip()]
    s = db.get(m.Sede, sid) if sid else m.Sede()
    s.codigo, s.nombre, s.siu_nombre, s.caja = codigo, nombre, siu, str(f.get("caja", "")).strip()
    s.activa, s.config = f.get("activa") == "on", cfg
    if not sid:
        db.add(s)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return RedirectResponse(f"/admin/sedes?editar={sid}&err=Ya existe una sede con ese código", status_code=303)
    common.evento(db, u, "SEDE", "sede", s.id, s.id, nombre=nombre)
    db.commit()
    return RedirectResponse(f"/admin/sedes?editar={s.id}&ok=1", status_code=303)


# --------------------------------------------------------------------------- usuarios

@router.get("/usuarios", response_class=HTMLResponse)
def usuarios(request: Request, editar: int | None = None, ok: int = 0, err: str = "", db: Session = Depends(get_db),
             u: m.Usuario = Depends(solo_admin)):
    lista = list(db.scalars(select(m.Usuario).order_by(m.Usuario.nombre)))
    ultimos = {uid: (ts, ip) for uid, ts, ip in db.execute(
        select(m.Acceso.usuario_id, func.max(m.Acceso.ts), func.max(m.Acceso.ip)).where(m.Acceso.evento == "LOGIN_OK")
        .group_by(m.Acceso.usuario_id))}
    sel = next((x for x in lista if x.id == editar), None)
    return templates.TemplateResponse(request, "admin_usuarios.html", _ctx(
        request, db, u, "usuarios", lista=lista, sel=sel, ultimos=ultimos, ahora=dt.datetime.now(), ok=ok, err=err))


@router.post("/usuarios")
async def usuarios_guardar(request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    f = await request.form()
    uid = int(f.get("id") or 0)
    email, nombre, rol = str(f.get("email", "")).strip().lower(), str(f.get("nombre", "")).strip(), str(f.get("rol", "CONTADOR"))
    pw = str(f.get("password", ""))
    sede_id = int(f["sede_id"]) if str(f.get("sede_id", "")).isdigit() else None
    if rol not in ("ADMIN", "CONTADOR", "LECTOR") or not email or not nombre:
        return RedirectResponse("/admin/usuarios?err=Datos incompletos", status_code=303)
    if rol != "ADMIN" and not sede_id:
        return RedirectResponse("/admin/usuarios?err=Un usuario de sede debe tener sede asignada", status_code=303)
    if not uid and len(pw) < 8:
        return RedirectResponse("/admin/usuarios?err=La contraseña debe tener al menos 8 caracteres", status_code=303)
    us = db.get(m.Usuario, uid) if uid else m.Usuario(pass_hash="")
    if us is None:
        return RedirectResponse("/admin/usuarios?err=Usuario inexistente", status_code=303)
    if us.id == u.id and (rol != "ADMIN" or f.get("activo") != "on"):
        return RedirectResponse("/admin/usuarios?err=No puedes quitarte tu propio acceso de administrador", status_code=303)
    us.email, us.nombre, us.rol, us.sede_id = email, nombre, rol, (None if rol == "ADMIN" else sede_id)
    us.activo = f.get("activo") == "on" or not uid
    if pw:
        if len(pw) < 8:
            return RedirectResponse("/admin/usuarios?err=La contraseña debe tener al menos 8 caracteres", status_code=303)
        us.pass_hash = hash_password(pw)
        us.debe_cambiar_clave = True          # la clave que fija el administrador es temporal
    if not uid:
        db.add(us)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return RedirectResponse("/admin/usuarios?err=Ese correo ya está registrado", status_code=303)
    common.evento(db, u, "USUARIO", "usuario", us.id, us.sede_id, email=email, rol=rol, clave_nueva=bool(pw),
                  activo=us.activo)
    db.commit()
    return RedirectResponse("/admin/usuarios?ok=1", status_code=303)


# --------------------------------------------------------------------------- plantilla SAP

@router.get("/plantilla", response_class=HTMLResponse)
def plantilla(request: Request, ok: int = 0, err: str = "", db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    hist = list(db.scalars(select(m.Plantilla).order_by(m.Plantilla.id.desc()).limit(10)))
    return templates.TemplateResponse(request, "admin_plantilla.html", _ctx(
        request, db, u, "plantilla", activa=asientos.plantilla_activa(db), hist=hist, ok=ok, err=err))


@router.post("/plantilla")
async def plantilla_subir(request: Request, archivo: UploadFile = File(...), db: Session = Depends(get_db),
                          u: m.Usuario = Depends(solo_admin)):
    data = await archivo.read()
    try:
        asientos.guardar_plantilla(db, u, archivo.filename or "plantilla.xlsx", data)
    except sap.PlantillaInvalida as e:
        db.rollback()
        return RedirectResponse(f"/admin/plantilla?err={e}", status_code=303)
    db.commit()
    return RedirectResponse("/admin/plantilla?ok=1", status_code=303)


@router.get("/plantilla/{pid}/descargar")
def plantilla_descargar(pid: int, db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    p = db.get(m.Plantilla, pid)
    if p is None:
        return Response(status_code=404)
    return Response(p.contenido, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{p.nombre}"'})


@router.post("/plantilla/{pid}/activar")
def plantilla_activar(pid: int, db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    p = db.get(m.Plantilla, pid)
    if p:
        for x in db.scalars(select(m.Plantilla)):
            x.activa = x.id == pid
        common.evento(db, u, "PLANTILLA_ACTIVA", "plantilla", pid)
        db.commit()
    return RedirectResponse("/admin/plantilla?ok=1", status_code=303)


# --------------------------------------------------------------------------- parámetros

@router.get("/parametros", response_class=HTMLResponse)
def parametros(request: Request, ok: int = 0, err: str = "", db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    return templates.TemplateResponse(request, "admin_parametros.html", _ctx(
        request, db, u, "parametros", umb=common.ajuste(db, "umbrales"), atc=common.ajuste(db, "atc"), ok=ok, err=err))


@router.post("/parametros")
async def parametros_guardar(request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    f = await request.form()
    try:
        umb = {k: float(f[k]) for k in ("seguro_seg", "probable_seg", "revisar_seg", "margen_ambiguo_seg", "penal_otra_ciudad_seg")}
        umb["degradar_ambiguos"] = f.get("degradar_ambiguos") == "on"
        if not (0 < umb["seguro_seg"] <= umb["probable_seg"] <= umb["revisar_seg"] <= 600):
            raise ValueError("Los umbrales deben cumplir 0 < seguro ≤ probable ≤ revisar ≤ 600 s")
        atc_cfg = {k: int(f[k]) for k in ("cuenta_banco", "cuenta_comision", "cuenta_transitoria", "ventana_dias",
                                         "centro_beneficio", "desfase_horas_csv")}
        atc_cfg.update({k: str(f[k]).strip() for k in ("asig_comision", "texto_cab", "referencia", "sociedad", "tipo_doc", "moneda")})
    except (KeyError, ValueError) as e:
        return RedirectResponse(f"/admin/parametros?err={e}", status_code=303)
    common.guardar_ajuste(db, "umbrales", umb)
    common.guardar_ajuste(db, "atc", atc_cfg)
    common.evento(db, u, "PARAMETROS")
    db.commit()
    return RedirectResponse("/admin/parametros?ok=1", status_code=303)


@router.post("/reconciliar")
def reconciliar(request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    r = reconcile.ejecutar(db, u)
    db.commit()
    return RedirectResponse(f"/admin/parametros?ok=1&err=Reevaluadas {r['evaluadas']} facturas abiertas", status_code=303)


# --------------------------------------------------------------------------- auditoría

@router.get("/auditoria", response_class=HTMLResponse)
def auditoria(request: Request, accion: str = "", db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    q = select(m.Evento).order_by(m.Evento.id.desc()).limit(250)
    if accion:
        q = q.where(m.Evento.accion == accion)
    acciones = sorted(db.scalars(select(m.Evento.accion).distinct()))
    sedes = {s.id: s for s in db.scalars(select(m.Sede))}
    return templates.TemplateResponse(request, "admin_auditoria.html", _ctx(
        request, db, u, "auditoria", eventos=list(db.scalars(q)), acciones=acciones, accion=accion, sedes_map=sedes))


# --------------------------------------------------------------------------- accesos

@router.get("/accesos", response_class=HTMLResponse)
def accesos_page(request: Request, usuario: int = 0, evento: str = "", db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    q = select(m.Acceso).order_by(m.Acceso.id.desc()).limit(300)
    if usuario:
        q = q.where(m.Acceso.usuario_id == usuario)
    if evento:
        q = q.where(m.Acceso.evento == evento)
    ahora = dt.datetime.now()
    hoy = dt.datetime.combine(ahora.date(), dt.time.min)
    resumen = {
        "ingresos_hoy": db.scalar(select(func.count()).where(m.Acceso.evento == "LOGIN_OK", m.Acceso.ts >= hoy)) or 0,
        "fallidos_24h": db.scalar(select(func.count()).where(m.Acceso.evento.in_(("LOGIN_FALLIDO", "BLOQUEADO")),
                                                           m.Acceso.ts >= ahora - dt.timedelta(hours=24))) or 0,
        "en_linea": db.scalar(select(func.count()).where(m.Usuario.ultima_actividad >= ahora - dt.timedelta(minutes=5))) or 0,
    }
    return templates.TemplateResponse(request, "admin_accesos.html", _ctx(
        request, db, u, "accesos", filas=list(db.scalars(q)), resumen=resumen, usuarios=list(db.scalars(select(m.Usuario).order_by(m.Usuario.nombre))),
        usuario=usuario, evento=evento, dispositivo=acc.dispositivo))
