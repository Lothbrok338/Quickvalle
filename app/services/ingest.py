"""Carga de archivos: detecta el tipo, valida permisos, guarda sin duplicar y concilia."""
from __future__ import annotations

import datetime as dt
import hashlib
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from quickvalle_core import parsers as P

from .. import models as m
from ..config import settings
from . import atc as atc_srv
from . import common, reconcile, seguimiento


class CargaInvalida(ValueError):
    pass


def _es_qr(tipo: str, canal: str) -> bool:
    return "QR" in common.norm(tipo).split() or "QR" in common.norm(canal).split()


def procesar(db: Session, usuario: m.Usuario, nombre: str, data: bytes) -> dict[str, Any]:
    if usuario.rol == "LECTOR":
        raise CargaInvalida("Tu usuario es de solo lectura")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise CargaInvalida(f"El archivo supera {settings.max_upload_mb} MB")
    try:
        tipo = P.detectar(data, nombre)
    except P.ArchivoNoReconocido as e:
        raise CargaInvalida(str(e)) from e
    sha = hashlib.sha256(data).hexdigest()
    repetido = db.scalar(select(m.Archivo.id).where(m.Archivo.sha256 == sha, m.Archivo.tipo == tipo)) is not None
    try:
        if tipo == P.SIU:
            r = _siu(db, usuario, nombre, data)
        elif tipo in (P.BCP, P.BNB):
            r = _banco(db, usuario, nombre, data, tipo)
        elif tipo == P.ATC_CSV:
            r = _atc_csv(db, usuario, nombre, data)
        else:
            r = _atc_clasif(db, usuario, nombre, data)
    except P.ArchivoNoReconocido as e:
        raise CargaInvalida(str(e)) from e
    r["tipo"], r["nombre"], r["repetido"] = tipo, nombre, repetido
    arch = m.Archivo(tipo=tipo, nombre=nombre[:200], sha256=sha, sede_id=r.get("sede_id"), usuario_id=usuario.id,
                     filas=r.get("filas", 0), desde=r.get("desde"), hasta=r.get("hasta"),
                     resumen={k: v for k, v in r.items() if isinstance(v, (int, str, list, bool, float)) or v is None})
    db.add(arch)
    common.evento(db, usuario, "CARGA", "archivo", None, r.get("sede_id"), tipo=tipo, nombre=nombre)
    db.commit()
    r["archivo_id"] = arch.id
    return r


# ----------------------------------------------------------------------------- SIU

def _siu(db: Session, usuario: m.Usuario, nombre: str, data: bytes) -> dict[str, Any]:
    rep = P.parse_siu(data, nombre)
    clave = common.norm(rep.sede_texto)
    sede = next((s for s in db.scalars(select(m.Sede)) if common.norm(s.siu_nombre) == clave), None)
    if sede is None:
        raise CargaInvalida(f"El reporte es de la sede «{rep.sede_texto or 'desconocida'}», que no está registrada. "
                            "El administrador debe crearla en Administración → Sedes.")
    if usuario.rol != "ADMIN" and usuario.sede_id != sede.id:
        raise CargaInvalida(f"Este reporte es de la sede {sede.nombre}; tu usuario es de otra sede")

    existentes = {f.nro_factura: f for f in db.scalars(select(m.Factura).where(m.Factura.sede_id == sede.id))}
    nuevas = actualizadas = sin_cambio = incompletas = anuladas = 0
    alertas: list[str] = []
    fechas = []
    for fl in rep.filas:
        if not fl.nro_factura or fl.fecha_hora is None or fl.monto_cent is None or fl.monto_cent <= 0:
            incompletas += 1
            continue
        fechas.append(fl.fecha_hora)
        valida = common.norm(fl.estado) == "VALIDO"
        qr = _es_qr(fl.tipo_pago, fl.canal)
        tarjeta = "TARJETA" in common.norm(fl.tipo_pago)
        f = existentes.get(fl.nro_factura)
        if f is None:
            estado = m.ANULADA if not valida else (m.PENDIENTE_BANCO if qr else m.NO_QR)
            db.add(m.Factura(sede_id=sede.id, nro_factura=fl.nro_factura, fecha_hora=fl.fecha_hora,
                             monto_cent=fl.monto_cent, tipo_pago=fl.tipo_pago, canal=fl.canal,
                             estudiante=fl.estudiante, nit=fl.nit, razon_social=fl.razon_social,
                             estado_siu=fl.estado, es_qr=qr, es_tarjeta=tarjeta, estado=estado))
            nuevas += 1
            anuladas += not valida
            continue
        cambio = (f.monto_cent != fl.monto_cent or common.norm(f.estado_siu) != common.norm(fl.estado)
                  or f.fecha_hora != fl.fecha_hora or common.norm(f.tipo_pago) != common.norm(fl.tipo_pago))
        if not cambio:
            sin_cambio += 1
            continue
        actualizadas += 1
        if f.asiento_id:
            alertas.append(f"F-{f.nro_factura} ya está en un asiento SAP y cambió en el SIU (revisar a mano)")
            f.motivo = "CAMBIÓ EN SIU DESPUÉS DE ENVIARSE A SAP"
            continue
        f.fecha_hora, f.monto_cent, f.tipo_pago, f.canal = fl.fecha_hora, fl.monto_cent, fl.tipo_pago, fl.canal
        f.estudiante, f.estado_siu, f.es_qr, f.es_tarjeta = fl.estudiante, fl.estado, qr, tarjeta
        f.mov_id = f.mov_propuesto_id = None
        f.estado = m.ANULADA if not valida else (m.PENDIENTE_BANCO if qr else m.NO_QR)
        f.dif_seg = f.dif_signed = f.confianza = None
        if f.estado == m.ANULADA:
            seguimiento.cerrar_por_anulacion(db, f)
            alertas.append(f"F-{f.nro_factura} quedó anulada en el SIU" + (" y se cerró su seguimiento" if f.nota else ""))
        else:
            alertas.append(f"F-{f.nro_factura} cambió en el SIU: se reinició su conciliación")
    db.flush()
    resumen_rec = reconcile.ejecutar(db, usuario)
    atc_srv.clasificar(db, usuario)
    return {"sede": sede.nombre, "sede_id": sede.id, "caja": rep.caja, "filas": len(rep.filas), "nuevas": nuevas,
            "actualizadas": actualizadas, "sin_cambio": sin_cambio, "incompletas": incompletas, "anuladas": anuladas,
            "desde": min(fechas) if fechas else None, "hasta": max(fechas) if fechas else None,
            "alertas": alertas, "conciliacion": resumen_rec}


# ----------------------------------------------------------------------------- bancos

def _banco(db: Session, usuario: m.Usuario, nombre: str, data: bytes, tipo: str) -> dict[str, Any]:
    if tipo == P.BNB and usuario.rol != "ADMIN":
        raise CargaInvalida("El extracto BNB lo carga el administrador nacional")
    filas = P.parse_bcp(data, nombre) if tipo == P.BCP else P.parse_bnb(data, nombre)
    if not filas:
        raise CargaInvalida("El extracto no trae movimientos")
    ini, fin = min(f.fecha_hora for f in filas), max(f.fecha_hora for f in filas)
    existentes = {mv.huella: mv for mv in db.scalars(select(m.Movimiento).where(
        m.Movimiento.banco == tipo, m.Movimiento.fecha_hora >= ini, m.Movimiento.fecha_hora <= fin))}
    nuevos = completados = 0
    for f in filas:
        previo = existentes.get(f.huella)
        if previo is not None:
            if not previo.extra and f.extra:          # movimiento cargado antes de guardar el detalle completo
                previo.extra = f.extra
                completados += 1
            continue
        db.add(m.Movimiento(banco=tipo, fecha_hora=f.fecha_hora, monto_cent=f.monto_cent, nro_oper=f.nro_oper,
                            glosa=f.glosa[:240], ciudad=f.ciudad[:40], codigo=f.codigo[:40], es_qr=f.es_qr,
                            huella=f.huella, extra=f.extra or None))
        nuevos += 1
    db.flush()
    out = {"filas": len(filas), "nuevos": nuevos, "repetidos": len(filas) - nuevos, "desde": ini, "hasta": fin,
           "banco": tipo, "completados": completados}
    if tipo == P.BCP:
        out["qr_positivos"] = sum(1 for f in filas if f.es_qr and f.monto_cent > 0)
        out["conciliacion"] = reconcile.ejecutar(db, usuario)
    return out


# ----------------------------------------------------------------------------- ATC

def _atc_csv(db: Session, usuario: m.Usuario, nombre: str, data: bytes) -> dict[str, Any]:
    if usuario.rol != "ADMIN":
        raise CargaInvalida("El reporte ATC lo carga el administrador nacional")
    filas = P.parse_atc_csv(data, nombre)
    if not filas:
        raise CargaInvalida("El CSV ATC no trae transacciones válidas")
    existentes = {(t.comprobante, t.autorizacion, t.importe_cent) for t in db.scalars(select(m.AtcTrx))}
    nuevos = 0
    for f in filas:
        if (f.comprobante, f.autorizacion, f.importe_cent) in existentes:
            continue
        db.add(m.AtcTrx(comprobante=f.comprobante, autorizacion=f.autorizacion, fecha_hora=f.fecha_hora,
                        importe_cent=f.importe_cent, comision_cent=f.comision_cent, neto_cent=f.neto_cent,
                        cuotas=f.cuotas, sucursal=f.sucursal, huella=f.huella))
        nuevos += 1
    db.flush()
    cl = atc_srv.clasificar(db, usuario)
    return {"filas": len(filas), "nuevos": nuevos, "repetidos": len(filas) - nuevos,
            "desde": min(f.fecha_hora for f in filas), "hasta": max(f.fecha_hora for f in filas), **cl}


def _atc_clasif(db: Session, usuario: m.Usuario, nombre: str, data: bytes) -> dict[str, Any]:
    if usuario.rol != "ADMIN":
        raise CargaInvalida("La clasificación ATC la carga el administrador nacional")
    filas = P.parse_atc_clasificado(data, nombre)
    r = atc_srv.importar_clasificacion(db, filas, usuario)
    return {"filas": len(filas), **r,
            "desde": min((f.fecha_hora for f in filas), default=None),
            "hasta": max((f.fecha_hora for f in filas), default=None)}
