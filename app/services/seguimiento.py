"""Seguimiento de facturas sacadas del cruce: nada queda olvidado hasta que se resuelve."""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from . import common

DIAS_POR_DEFECTO = 3


class SeguimientoInvalido(ValueError):
    pass


def abierto_de(db: Session, factura_id: int) -> m.Seguimiento | None:
    return db.scalar(select(m.Seguimiento).where(m.Seguimiento.factura_id == factura_id, m.Seguimiento.estado == "ABIERTO"))


def abrir(db: Session, f: m.Factura, usuario: m.Usuario, motivo: str, nota: str, dias: int = DIAS_POR_DEFECTO) -> m.Seguimiento:
    if motivo not in m.MOTIVOS_SEGUIMIENTO:
        raise SeguimientoInvalido("Elige qué vas a hacer con esta factura")
    if len(nota.strip()) < 5:
        raise SeguimientoInvalido("Escribe una nota (mín. 5 caracteres)")
    dias = max(0, min(int(dias), 90))
    previo = abierto_de(db, f.id)
    if previo:
        raise SeguimientoInvalido("Esta factura ya tiene un seguimiento abierto")
    s = m.Seguimiento(factura_id=f.id, sede_id=f.sede_id, motivo=motivo, nota=nota.strip()[:300],
                      vence=dt.date.today() + dt.timedelta(days=dias), creado_por=usuario.id,
                      bitacora=[{"ts": dt.datetime.now().isoformat(timespec="seconds"), "usuario": usuario.nombre,
                                 "texto": f"Abierto: {m.MOTIVOS_SEGUIMIENTO[motivo]}. {nota.strip()}"}])
    db.add(s)
    db.flush()
    common.evento(db, usuario, "SEGUIMIENTO_ABRE", "seguimiento", s.id, f.sede_id, factura=f.nro_factura, motivo=motivo)
    return s


def anotar(db: Session, s: m.Seguimiento, usuario: m.Usuario, texto: str, vence: dt.date | None = None) -> None:
    if s.estado != "ABIERTO":
        raise SeguimientoInvalido("El seguimiento ya está resuelto")
    if len(texto.strip()) < 3:
        raise SeguimientoInvalido("Escribe la nota")
    extra = ""
    if vence and vence != s.vence:
        s.vence = vence
        extra = f" (nuevo plazo: {vence:%d/%m/%Y})"
    s.bitacora = list(s.bitacora or []) + [{"ts": dt.datetime.now().isoformat(timespec="seconds"),
                                            "usuario": usuario.nombre, "texto": texto.strip()[:300] + extra}]
    common.evento(db, usuario, "SEGUIMIENTO_NOTA", "seguimiento", s.id, s.sede_id)
    db.flush()


def cerrar(db: Session, s: m.Seguimiento, usuario: m.Usuario | None, resolucion: str, nota: str = "") -> None:
    s.estado, s.resolucion, s.nota_resolucion = "RESUELTO", resolucion, nota.strip()[:300]
    s.resuelto_por, s.resuelto_en = (usuario.id if usuario else None), dt.datetime.now()
    s.bitacora = list(s.bitacora or []) + [{
        "ts": dt.datetime.now().isoformat(timespec="seconds"), "usuario": usuario.nombre if usuario else "Sistema",
        "texto": f"Resuelto: {m.RESOLUCIONES_SEGUIMIENTO.get(resolucion, resolucion)}. {nota.strip()}".strip()}]
    common.evento(db, usuario, "SEGUIMIENTO_CIERRA", "seguimiento", s.id, s.sede_id, resolucion=resolucion)
    db.flush()


def resolver(db: Session, s: m.Seguimiento, usuario: m.Usuario, resolucion: str, nota: str) -> None:
    from . import reconcile
    if s.estado != "ABIERTO":
        raise SeguimientoInvalido("El seguimiento ya está resuelto")
    if resolucion not in ("PAGO_ENCONTRADO", "COBRADO_OTRO_MEDIO", "OTRO"):
        raise SeguimientoInvalido("Elige cómo se resolvió")
    if len(nota.strip()) < 5:
        raise SeguimientoInvalido("Cuéntalo en una nota (mín. 5 caracteres)")
    cerrar(db, s, usuario, resolucion, nota)
    if resolucion == "PAGO_ENCONTRADO":       # vuelve al cruce para que se concilie con el abono
        reconcile.reabrir(db, s.factura, usuario, _desde_seguimiento=True)


def cerrar_por_anulacion(db: Session, f: m.Factura) -> None:
    s = abierto_de(db, f.id)
    if s:
        cerrar(db, s, None, "FACTURA_ANULADA", "La factura aparece anulada en el SIU")


def conteos(db: Session, sede_ids: list[int]) -> dict[str, int]:
    q = select(func.count()).select_from(m.Seguimiento).where(m.Seguimiento.estado == "ABIERTO")
    if sede_ids:
        q = q.where(m.Seguimiento.sede_id.in_(sede_ids))
    total = db.scalar(q) or 0
    vencidos = db.scalar(q.where(m.Seguimiento.vence < dt.date.today())) or 0
    return {"abiertos": total, "vencidos": vencidos}


def listar(db: Session, sede_ids: list[int], estado: str = "ABIERTO") -> list[m.Seguimiento]:
    q = select(m.Seguimiento).where(m.Seguimiento.estado == estado)
    if sede_ids:
        q = q.where(m.Seguimiento.sede_id.in_(sede_ids))
    if estado == "ABIERTO":
        q = q.order_by(m.Seguimiento.vence, m.Seguimiento.id)
    else:
        q = q.order_by(m.Seguimiento.resuelto_en.desc())
    return list(db.scalars(q.limit(300)))
