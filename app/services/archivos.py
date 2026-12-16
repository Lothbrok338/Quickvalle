"""Archivos cargados: ver, eliminar y reemplazar.

Un archivo vale como «la verdad» de su rango de fechas. Eliminar un archivo quita lo que cubre ese rango
(movimientos del banco, facturas de la sede o transacciones ATC). Reemplazar = eliminar + cargar el nuevo en
una sola operación: si algo falla, no cambia nada. Nunca se toca lo que ya fue enviado a SAP.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from quickvalle_core import parsers as P

from .. import models as m
from . import atc as atc_srv
from . import common, reconcile


class ArchivoInvalido(ValueError):
    pass


NOMBRES = {"SIU": "Reporte SIU", "BCP": "Extracto BCP", "BNB": "Extracto BNB", "ATC_CSV": "Reporte ATC", "ATC_CLASIF": "ATC clasificado"}


def puede_gestionar(u: m.Usuario, a: m.Archivo) -> bool:
    if u.rol == "LECTOR":
        return False
    if u.rol == "ADMIN":
        return True
    return a.tipo == "SIU" and a.sede_id == u.sede_id        # el encargado gestiona el SIU de su sede


def listar(db: Session, u: m.Usuario, sede_ids: list[int]) -> list[dict[str, Any]]:
    q = select(m.Archivo).where(m.Archivo.estado == "ACTIVO").order_by(m.Archivo.id.desc()).limit(300)
    if u.rol != "ADMIN" or sede_ids:
        q = q.where((m.Archivo.sede_id.in_(sede_ids or [-1])) | (m.Archivo.sede_id.is_(None)))
    arch = list(db.scalars(q))
    out = []
    for a in arch:
        superado = next((b for b in arch if b.id > a.id and b.tipo == a.tipo and b.sede_id == a.sede_id and a.desde and a.hasta
                         and b.desde and b.hasta and b.desde <= a.desde and b.hasta >= a.hasta), None)
        out.append({"a": a, "superado_por": superado, "puede": puede_gestionar(u, a) and superado is None,
                    "nombre_tipo": NOMBRES.get(a.tipo, a.tipo)})
    return out


def _rango(a: m.Archivo) -> tuple[dt.datetime, dt.datetime]:
    if not a.desde or not a.hasta:
        raise ArchivoInvalido("Este archivo no tiene rango de fechas; no se puede determinar qué eliminar")
    return a.desde, a.hasta


def impacto(db: Session, a: m.Archivo) -> dict[str, Any]:
    """Qué pasaría si se elimina: cantidades y si algo lo bloquea (SAP)."""
    ini, fin = _rango(a)
    r: dict[str, Any] = {"archivo": a.nombre, "tipo": a.tipo, "desde": ini, "hasta": fin, "elimina": 0, "reinician": 0,
                         "manuales": 0, "seguimientos": 0, "bloqueado": False, "motivo": "", "etiqueta": ""}
    if a.tipo in ("BCP", "BNB"):
        ids = list(db.scalars(select(m.Movimiento.id).where(m.Movimiento.banco == a.tipo, m.Movimiento.fecha_hora >= ini,
                                                           m.Movimiento.fecha_hora <= fin)))
        r["elimina"], r["etiqueta"] = len(ids), "movimientos del banco"
        if ids:
            lig = list(db.scalars(select(m.Factura).where(or_(m.Factura.mov_id.in_(ids), m.Factura.mov_propuesto_id.in_(ids)))))
            r["reinician"] = len(lig)
            r["manuales"] = sum(1 for f in lig if f.estado == m.MANUAL)
            en_sap = sum(1 for f in lig if f.asiento_id and f.mov_id in set(ids))
            if en_sap:
                r["bloqueado"], r["motivo"] = True, f"{en_sap} facturas conciliadas con estos movimientos ya fueron enviadas a SAP"
    elif a.tipo == "SIU":
        fs = list(db.scalars(select(m.Factura).where(m.Factura.sede_id == a.sede_id, m.Factura.fecha_hora >= ini,
                                                     m.Factura.fecha_hora <= fin)))
        r["elimina"], r["etiqueta"] = len(fs), "facturas"
        r["manuales"] = sum(1 for f in fs if f.estado in (m.MANUAL, m.EXCLUIDO))
        ids = [f.id for f in fs]
        r["seguimientos"] = db.scalar(select(func.count()).select_from(m.Seguimiento).where(m.Seguimiento.factura_id.in_(ids))) if ids else 0
        en_sap = sum(1 for f in fs if f.asiento_id)
        if en_sap:
            r["bloqueado"], r["motivo"] = True, f"{en_sap} facturas de este archivo ya fueron enviadas a SAP"
    elif a.tipo == "ATC_CSV":
        ts = list(db.scalars(select(m.AtcTrx).where(m.AtcTrx.fecha_hora >= ini, m.AtcTrx.fecha_hora <= fin)))
        r["elimina"], r["etiqueta"] = len(ts), "transacciones de tarjeta"
        en_sap = sum(1 for t in ts if t.asiento_id)
        if en_sap:
            r["bloqueado"], r["motivo"] = True, f"{en_sap} transacciones ya fueron enviadas a SAP"
    else:   # ATC_CLASIF: solo quita la clasificación por sede que aportó
        ts = list(db.scalars(select(m.AtcTrx).where(m.AtcTrx.clasif == "EXCEL", m.AtcTrx.fecha_hora >= ini, m.AtcTrx.fecha_hora <= fin)))
        r["reinician"], r["etiqueta"] = len(ts), "clasificaciones por sede"
        if any(t.asiento_id for t in ts):
            r["bloqueado"], r["motivo"] = True, "Hay transacciones clasificadas que ya fueron enviadas a SAP"
    return r


def _quitar(db: Session, a: m.Archivo) -> dict[str, int]:
    ini, fin = _rango(a)
    cuenta = {"eliminados": 0, "reiniciadas": 0}
    if a.tipo in ("BCP", "BNB"):
        ids = list(db.scalars(select(m.Movimiento.id).where(m.Movimiento.banco == a.tipo, m.Movimiento.fecha_hora >= ini,
                                                           m.Movimiento.fecha_hora <= fin)))
        for f in db.scalars(select(m.Factura).where(or_(m.Factura.mov_id.in_(ids), m.Factura.mov_propuesto_id.in_(ids)))):
            f.mov_id = f.mov_propuesto_id = None
            f.estado, f.origen, f.nota, f.motivo = m.PENDIENTE_BANCO, "AUTO", "", ""
            f.dif_seg = f.dif_signed = f.confianza = None
            cuenta["reiniciadas"] += 1
        db.flush()
        if ids:
            db.execute(delete(m.Movimiento).where(m.Movimiento.id.in_(ids)))
        cuenta["eliminados"] = len(ids)
    elif a.tipo == "SIU":
        ids = list(db.scalars(select(m.Factura.id).where(m.Factura.sede_id == a.sede_id, m.Factura.fecha_hora >= ini,
                                                        m.Factura.fecha_hora <= fin)))
        if ids:
            db.execute(update(m.AtcTrx).where(m.AtcTrx.factura_id.in_(ids)).values(factura_id=None, sede_id=None, clasif="", confianza=None))
            db.execute(delete(m.Seguimiento).where(m.Seguimiento.factura_id.in_(ids)))
            db.execute(delete(m.Factura).where(m.Factura.id.in_(ids)))
        cuenta["eliminados"] = len(ids)
    elif a.tipo == "ATC_CSV":
        ids = list(db.scalars(select(m.AtcTrx.id).where(m.AtcTrx.fecha_hora >= ini, m.AtcTrx.fecha_hora <= fin)))
        if ids:
            db.execute(delete(m.AtcTrx).where(m.AtcTrx.id.in_(ids)))
        cuenta["eliminados"] = len(ids)
    else:
        res = db.execute(update(m.AtcTrx).where(m.AtcTrx.clasif == "EXCEL", m.AtcTrx.fecha_hora >= ini, m.AtcTrx.fecha_hora <= fin)
                         .values(sede_id=None, clasif="", confianza=None))
        cuenta["reiniciadas"] = res.rowcount or 0
    db.flush()
    return cuenta


def eliminar(db: Session, u: m.Usuario, a: m.Archivo, nuevo_estado: str = "ELIMINADO") -> dict[str, int]:
    if a.estado != "ACTIVO":
        raise ArchivoInvalido("Este archivo ya fue eliminado o reemplazado")
    if not puede_gestionar(u, a):
        raise ArchivoInvalido("No tienes permiso para gestionar este archivo")
    imp = impacto(db, a)
    if imp["bloqueado"]:
        raise ArchivoInvalido(imp["motivo"] + ". No se puede eliminar.")
    res = _quitar(db, a)
    a.estado, a.eliminado_por, a.eliminado_en = nuevo_estado, u.id, dt.datetime.now()
    common.evento(db, u, "ARCHIVO_ELIMINA" if nuevo_estado == "ELIMINADO" else "ARCHIVO_REEMPLAZA", "archivo", a.id, a.sede_id,
                  nombre=a.nombre, tipo=a.tipo, **res)
    reconcile.ejecutar(db)
    atc_srv.clasificar(db, u)
    return res


def reemplazar(db: Session, u: m.Usuario, a: m.Archivo, nombre: str, data: bytes) -> dict[str, Any]:
    """Quita lo que cubría el archivo anterior y carga el nuevo, todo o nada."""
    from . import ingest
    try:
        tipo = P.detectar(data, nombre)
    except P.ArchivoNoReconocido as e:
        raise ArchivoInvalido(str(e)) from e
    if tipo != a.tipo:
        raise ArchivoInvalido(f"El archivo nuevo es {NOMBRES.get(tipo, tipo)} y el que reemplazas es {NOMBRES.get(a.tipo, a.tipo)}")
    if tipo == "SIU":
        sede_nueva = P.parse_siu(data, nombre).sede_texto
        sede = db.get(m.Sede, a.sede_id)
        if sede is None or common.norm(sede_nueva) != common.norm(sede.siu_nombre):
            raise ArchivoInvalido(f"El archivo nuevo es de la sede «{sede_nueva or 'desconocida'}»; reemplazas el de {sede.nombre if sede else '—'}")
    quitado = eliminar(db, u, a, "REEMPLAZADO")
    try:
        r = ingest.procesar(db, u, nombre, data)
    except ingest.CargaInvalida as e:
        raise ArchivoInvalido(str(e)) from e
    r["quitado"] = quitado
    return r
