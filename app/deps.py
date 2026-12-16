"""Contexto común de las páginas: usuario, ámbito (sede), período, token CSRF."""
from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models as m
from .db import get_db
from .security import csrf_token, usuario_actual
from .services import common, panel, seguimiento


def ambito(request: Request, u: m.Usuario, db: Session) -> tuple[list[int], m.Sede | None]:
    """Sedes visibles. ADMIN elige (?sede=ID | todas); el resto solo ve la suya."""
    if u.rol != "ADMIN":
        return ([u.sede_id] if u.sede_id else [-1]), u.sede
    raw = request.query_params.get("sede") or request.session.get("sede") or "todas"
    request.session["sede"] = raw
    if raw == "todas":
        return [], None
    s = db.get(m.Sede, int(raw)) if raw.isdigit() else None
    return ([s.id] if s else []), s


def periodo_sel(request: Request, db: Session, sede_ids: list[int]) -> tuple[str, list[str]]:
    disp = panel.periodos_disponibles(db, sede_ids)
    p = request.query_params.get("p") or request.session.get("p")
    if p not in disp:
        p = disp[0]
    request.session["p"] = p
    return p, disp


def contexto(request: Request, db: Session, u: m.Usuario, nav: str, **extra: Any) -> dict[str, Any]:
    sede_ids, sede = ambito(request, u, db)
    per, periodos = periodo_sel(request, db, sede_ids)
    ini, fin = common.rango_periodo(per)
    q = select(func.count()).where(m.Factura.estado == m.REVISAR, m.Factura.fecha_hora >= ini, m.Factura.fecha_hora < fin)
    if sede_ids:
        q = q.where(m.Factura.sede_id.in_(sede_ids))
    ctx = {"request": request, "u": u, "nav": nav, "sede_ids": sede_ids, "sede_sel": sede, "per": per,
           "periodos": periodos, "nombre_periodo": panel.nombre_periodo, "sedes": common.sedes_activas(db),
           "badge_revisar": db.scalar(q) or 0, "seg": seguimiento.conteos(db, sede_ids), "csrf": csrf_token(request), "solo_lectura": u.rol == "LECTOR"}
    ctx.update(extra)
    return ctx


def factura_permitida(db: Session, u: m.Usuario, fid: int) -> m.Factura:
    f = db.get(m.Factura, fid)
    if f is None or (u.rol != "ADMIN" and f.sede_id != u.sede_id):
        raise HTTPException(404, "Factura no encontrada")
    return f


def escritor(u: m.Usuario = Depends(usuario_actual)) -> m.Usuario:
    if u.rol == "LECTOR":
        raise HTTPException(403, "Tu usuario es de solo lectura")
    return u
