"""Generación de asientos SAP: copia llenada de la PLANTILLA MAESTRA guardada en la base."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from quickvalle_core import sap

from .. import models as m
from . import common


class AsientoInvalido(ValueError):
    pass


def plantilla_activa(db: Session) -> m.Plantilla | None:
    return db.scalar(select(m.Plantilla).where(m.Plantilla.activa).order_by(m.Plantilla.id.desc()))


def guardar_plantilla(db: Session, usuario: m.Usuario, nombre: str, data: bytes) -> m.Plantilla:
    sap.validar_plantilla(data)  # lanza PlantillaInvalida si no es la maestra SAP
    for p in db.scalars(select(m.Plantilla).where(m.Plantilla.activa)):
        p.activa = False
    nombre = re.sub(r"[^\w.\- ()]", "_", nombre)[:160] or "plantilla.xlsx"
    p = m.Plantilla(nombre=nombre, sha256=hashlib.sha256(data).hexdigest(), contenido=data, usuario_id=usuario.id)
    db.add(p)
    common.evento(db, usuario, "PLANTILLA", detalle={"nombre": nombre})
    db.flush()
    return p


def _plantilla_bytes(db: Session) -> bytes:
    p = plantilla_activa(db)
    if p is None:
        raise AsientoInvalido("No hay plantilla maestra SAP cargada. Súbela en Administración → Plantilla SAP.")
    return p.contenido


def _nombre_glosa(f: m.Factura) -> str:
    return f"F-{f.nro_factura} {f.estudiante}".upper()[:50]


def _guardar(db: Session, usuario: m.Usuario, tipo: str, sede: m.Sede | None, per: str, parte: int, partes: int,
             nombre: str, contenido: bytes, lineas: list[sap.Linea]) -> m.Asiento:
    debe = round(sum((ln.debe or 0) for ln in lineas) * 100)
    haber = round(sum((ln.haber or 0) for ln in lineas) * 100)
    if debe != haber:
        raise AsientoInvalido(f"El asiento no cuadra: debe {debe/100:,.2f} ≠ haber {haber/100:,.2f}")
    a = m.Asiento(tipo=tipo, sede_id=sede.id if sede else None, periodo=per, parte=parte, partes=partes,
                  nombre=nombre, posiciones=len(lineas), total_debe_cent=debe, total_haber_cent=haber,
                  contenido=contenido, usuario_id=usuario.id)
    db.add(a)
    db.flush()
    return a


def _nombre(base: str, parte: int, partes: int) -> str:
    return f"{base}{f' PARTE {parte}' if partes > 1 else ''}.xlsx"


# --------------------------------------------------------------------------------- QR

def pendientes_qr(db: Session, sede: m.Sede, per: str, reemitir: bool = False) -> list[m.Factura]:
    ini, fin = common.rango_periodo(per)
    q = select(m.Factura).where(m.Factura.sede_id == sede.id, m.Factura.es_qr, m.Factura.estado.in_(m.LISTOS),
                                m.Factura.mov_id.is_not(None), m.Factura.fecha_hora >= ini, m.Factura.fecha_hora < fin)
    if not reemitir:
        q = q.where(m.Factura.asiento_id.is_(None))
    return list(db.scalars(q.order_by(m.Factura.fecha_hora, m.Factura.id)))


def generar_qr(db: Session, usuario: m.Usuario, sede: m.Sede, per: str, reemitir: bool = False) -> list[m.Asiento]:
    cfg = common.cfg_sede(sede)
    faltan = [k for k in ("glosa_caja", "asig_caja") if not str(cfg[k]).strip()]
    if faltan:
        raise AsientoInvalido(f"Faltan datos de la sede {sede.nombre} para SAP: {', '.join(faltan)} (Administración → Sedes)")
    facturas = pendientes_qr(db, sede, per, reemitir)
    if not facturas:
        raise AsientoInvalido("No hay facturas QR conciliadas pendientes de enviar a SAP en este período")
    plantilla = _plantilla_bytes(db)
    a, mes = int(per[:4]), int(per[5:7])
    cierre = sap.fin_de_mes(a, mes)
    cab = sap.Cabecera(cfg["sociedad"], cfg["tipo_doc"], cierre, mes, cfg["texto_cab_qr"], cfg["moneda"], cfg["ref_qr"])
    debes = [(f, sap.Linea(int(cfg["cuenta_qr"]), _nombre_glosa(f), f.monto_cent / 100, None,
                           int(cfg["centro_beneficio"]), f.fecha_hora.date(), f.mov.nro_oper)) for f in facturas]
    bloques = [debes[i:i + int(cfg["max_debes"])] for i in range(0, len(debes), int(cfg["max_debes"]))]
    out = []
    for n, bloque in enumerate(bloques, 1):
        total = sum(f.monto_cent for f, _ in bloque)
        lineas = [ln for _, ln in bloque] + [sap.Linea(int(cfg["cuenta_caja"]), cfg["glosa_caja"][:50], None,
                                                       total / 100, int(cfg["centro_beneficio"]), cierre, cfg["asig_caja"])]
        contenido = sap.llenar_plantilla(plantilla, cab, lineas)
        asiento = _guardar(db, usuario, "QR", sede, per, n, len(bloques),
                           _nombre(f"SIU QR {sede.codigo} {per}", n, len(bloques)), contenido, lineas)
        for f, _ in bloque:
            f.asiento_id = asiento.id
        out.append(asiento)
    common.evento(db, usuario, "ASIENTO_QR", "asiento", out[0].id, sede.id, periodo=per, partes=len(out),
                  facturas=len(facturas))
    return out


# --------------------------------------------------------------------------------- Tarjetas (sede)

def pendientes_tarjeta(db: Session, sede: m.Sede, per: str, reemitir: bool = False) -> list[m.Factura]:
    ini, fin = common.rango_periodo(per)
    q = select(m.Factura).where(m.Factura.sede_id == sede.id, m.Factura.es_tarjeta, m.Factura.estado != m.ANULADA,
                                m.Factura.fecha_hora >= ini, m.Factura.fecha_hora < fin)
    if not reemitir:
        q = q.where(m.Factura.asiento_id.is_(None))
    return list(db.scalars(q.order_by(m.Factura.fecha_hora, m.Factura.id)))


def generar_tarjetas(db: Session, usuario: m.Usuario, sede: m.Sede, per: str, reemitir: bool = False) -> list[m.Asiento]:
    cfg = common.cfg_sede(sede)
    faltan = [k for k in ("glosa_caja", "asig_caja", "asig_tarjeta") if not str(cfg[k]).strip()]
    if faltan:
        raise AsientoInvalido(f"Faltan datos de la sede {sede.nombre} para SAP: {', '.join(faltan)}")
    facturas = pendientes_tarjeta(db, sede, per, reemitir)
    if not facturas:
        raise AsientoInvalido("No hay pagos con tarjeta pendientes de enviar a SAP en este período")
    plantilla = _plantilla_bytes(db)
    a, mes = int(per[:4]), int(per[5:7])
    cierre = sap.fin_de_mes(a, mes)
    cab = sap.Cabecera(cfg["sociedad"], cfg["tipo_doc"], cierre, mes, cfg["texto_cab_tarj"] or "SIU",
                       cfg["moneda"], cfg["ref_tarj"] or "SIU")
    por_parte = sap.MAX_POSICIONES_SAP // 2 - 50   # pares debe/haber; margen de seguridad
    bloques = [facturas[i:i + por_parte] for i in range(0, len(facturas), por_parte)]
    out = []
    for n, bloque in enumerate(bloques, 1):
        lineas: list[sap.Linea] = []
        for f in bloque:
            g = _nombre_glosa(f)
            lineas.append(sap.Linea(int(cfg["cuenta_tarjeta"]), g, f.monto_cent / 100, None,
                                    int(cfg["centro_beneficio"]), cierre, cfg["asig_tarjeta"]))
            lineas.append(sap.Linea(int(cfg["cuenta_caja"]), g, None, f.monto_cent / 100,
                                    int(cfg["centro_beneficio"]), cierre, cfg["asig_caja"]))
        contenido = sap.llenar_plantilla(plantilla, cab, lineas)
        asiento = _guardar(db, usuario, "TARJETAS", sede, per, n, len(bloques),
                           _nombre(f"SIU TARJETAS {sede.codigo} {per}", n, len(bloques)), contenido, lineas)
        for f in bloque:
            f.asiento_id = asiento.id
        out.append(asiento)
    common.evento(db, usuario, "ASIENTO_TARJ", "asiento", out[0].id, sede.id, periodo=per, facturas=len(facturas))
    return out


# --------------------------------------------------------------------------------- ATC (nacional)

def generar_atc(db: Session, usuario: m.Usuario, per: str) -> list[m.Asiento]:
    from . import atc as atc_srv
    ini, fin = common.rango_periodo(per)
    cfg = common.ajuste(db, "atc")
    liqs = [x for x in atc_srv.liquidaciones(db) if x["estado"] == "CONCILIADA"
            and ini <= x["abono"].fecha_hora < fin and not x["bloqueada"]]
    if not liqs:
        raise AsientoInvalido("No hay liquidaciones ATC conciliadas con BNB y 100% clasificadas por sede en este período")
    ya = {t.id for t in db.scalars(select(m.AtcTrx).where(m.AtcTrx.asiento_id.is_not(None)))}
    trx_por_dia: dict[dt.date, list[m.AtcTrx]] = defaultdict(list)
    for t in db.scalars(select(m.AtcTrx)):
        trx_por_dia[t.fecha_hora.date()].append(t)
    liqs = [x for x in liqs if not any(t.id in ya for t in trx_por_dia[x["fecha"]])]
    if not liqs:
        raise AsientoInvalido("Las liquidaciones de este período ya fueron enviadas a SAP")
    plantilla = _plantilla_bytes(db)
    sedes = {s.id: s for s in db.scalars(select(m.Sede))}
    mes_a, mes_m = int(per[:4]), int(per[5:7])
    cierre = sap.fin_de_mes(mes_a, mes_m)
    cab = sap.Cabecera(cfg["sociedad"], cfg["tipo_doc"], cierre, mes_m, cfg["texto_cab"], cfg["moneda"], cfg["referencia"])
    prctr = int(cfg["centro_beneficio"])

    bloques: list[list[dict[str, Any]]] = [[]]
    pos = 0
    for x in liqs:
        n = 2 + len(x["por_sede_id"])
        if pos + n > sap.MAX_POSICIONES_SAP - 10:
            bloques.append([])
            pos = 0
        bloques[-1].append(x)
        pos += n
    out = []
    for n, bloque in enumerate(bloques, 1):
        lineas: list[sap.Linea] = []
        for x in bloque:
            f_ab, iso = x["abono"].fecha_hora.date(), x["fecha"].isoformat()
            lineas.append(sap.Linea(int(cfg["cuenta_banco"]), f"ATC NACIONAL {iso}", x["neto"] / 100, None, prctr,
                                    f_ab, (x["abono"].codigo or "")[:18]))
            lineas.append(sap.Linea(int(cfg["cuenta_comision"]), f"COMISION ATC {iso}", x["comision"] / 100, None,
                                    prctr, f_ab, cfg["asig_comision"]))
            for sid, bruto in sorted(x["por_sede_id"].items()):
                s = sedes[sid]
                asig = common.cfg_sede(s)["asig_atc"]
                if not str(asig).strip():
                    raise AsientoInvalido(f"La sede {s.nombre} no tiene asignación para ATC (Administración → Sedes)")
                lineas.append(sap.Linea(int(cfg["cuenta_transitoria"]), f"LIQUIDACION ATC {iso} {s.nombre.upper()}"[:50],
                                        None, bruto / 100, prctr, f_ab, asig))
        contenido = sap.llenar_plantilla(plantilla, cab, lineas)
        asiento = _guardar(db, usuario, "ATC", None, per, n, len(bloques),
                           _nombre(f"ABONOS ATC NACIONAL {per}", n, len(bloques)), contenido, lineas)
        for x in bloque:
            for t in trx_por_dia[x["fecha"]]:
                t.asiento_id = asiento.id
        out.append(asiento)
    common.evento(db, usuario, "ASIENTO_ATC", "asiento", out[0].id, None, periodo=per, dias=len(liqs))
    return out
