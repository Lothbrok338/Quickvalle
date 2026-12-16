"""Tarjetas / ATC: clasificación por sede, liquidación diaria y cruce contra BNB."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from . import common

VENTANA_CLASIF_H = 36


def clasificar(db: Session, usuario: m.Usuario | None = None) -> dict[str, int]:
    """Asigna cada transacción ATC a la sede cuya factura "Tarjeta" coincide (monto + fecha).

    El reporte ATC trae todas las sedes bajo "COCHABAMBA", así que `Sucursal` no sirve para repartir.
    Se cruza contra los SIU de cada sede. El CSV viene con un desfase de horas (huso horario),
    que se descuenta; lo que no cuadre queda SIN CLASIFICAR para asignarlo a mano.
    """
    desfase = dt.timedelta(hours=common.ajuste(db, "atc")["desfase_horas_csv"])
    trx = list(db.scalars(select(m.AtcTrx).where(m.AtcTrx.factura_id.is_(None), m.AtcTrx.clasif.in_(("", "AUTO")))))
    if not trx:
        return {"clasificadas": 0, "sin_clasificar": 0}
    vinculadas = set(db.scalars(select(m.AtcTrx.factura_id).where(m.AtcTrx.factura_id.is_not(None))))
    facturas = [f for f in db.scalars(select(m.Factura).where(
        m.Factura.es_tarjeta, m.Factura.estado != m.ANULADA)) if f.id not in vinculadas]

    por_monto_f: dict[int, list[m.Factura]] = defaultdict(list)
    for f in facturas:
        por_monto_f[f.monto_cent].append(f)
    por_monto_t: dict[int, list[m.AtcTrx]] = defaultdict(list)
    for t in trx:
        t.sede_id, t.clasif, t.confianza = None, "", None
        por_monto_t[t.importe_cent].append(t)

    ok = 0
    for cents, ts in por_monto_t.items():
        fs = por_monto_f.get(cents, [])
        if not fs:
            continue
        d = np.array([[abs(((t.fecha_hora - desfase) - f.fecha_hora).total_seconds()) / 3600 for f in fs] for t in ts])
        costo = np.where(d <= VENTANA_CLASIF_H, d, 1e6 + d)
        for i, j in zip(*linear_sum_assignment(costo)):
            if d[i, j] <= VENTANA_CLASIF_H:
                t, f = ts[i], fs[j]
                t.sede_id, t.factura_id, t.clasif = f.sede_id, f.id, "AUTO"
                t.confianza = int(max(40, 100 - d[i, j] * 2.5))
                ok += 1
    db.flush()
    return {"clasificadas": ok, "sin_clasificar": len(trx) - ok}


def asignar_sede(db: Session, t: m.AtcTrx, sede_id: int | None, usuario: m.Usuario, nota: str = "") -> None:
    t.sede_id = sede_id
    t.clasif = "MANUAL" if sede_id else ""
    t.factura_id = None if not sede_id else t.factura_id
    t.confianza, t.nota = (100 if sede_id else None), nota[:200]
    common.evento(db, usuario, "ATC_SEDE", "atc", t.id, sede_id, nota=nota)
    db.flush()


def importar_clasificacion(db: Session, filas, usuario: m.Usuario) -> dict[str, int]:
    """Aplica la clasificación por SEDE del Excel colaborativo nacional."""
    sedes = {}
    for s in db.scalars(select(m.Sede)):
        for k in {common.norm(s.siu_nombre), common.norm(s.nombre), common.norm(s.codigo)}:
            sedes[k] = s.id
    existentes = {(t.comprobante, t.autorizacion, t.importe_cent): t for t in db.scalars(select(m.AtcTrx))}
    aplicadas = no_sede = nuevas = 0
    for fl in filas:
        sid = sedes.get(fl.sede_texto)
        if sid is None:
            no_sede += 1
            continue
        t = existentes.get((fl.comprobante, fl.autorizacion, fl.importe_cent))
        if t is None:
            t = m.AtcTrx(comprobante=fl.comprobante, autorizacion=fl.autorizacion, fecha_hora=fl.fecha_hora,
                         importe_cent=fl.importe_cent, comision_cent=fl.comision_cent, neto_cent=fl.neto_cent,
                         cuotas=fl.cuotas, sucursal=fl.sucursal, huella=fl.huella)
            db.add(t)
            nuevas += 1
        t.sede_id, t.clasif, t.confianza = sid, "EXCEL", 100
        aplicadas += 1
    db.flush()
    common.evento(db, usuario, "ATC_IMPORTA", detalle={"aplicadas": aplicadas, "sin_sede": no_sede})
    return {"aplicadas": aplicadas, "sin_sede": no_sede, "nuevas": nuevas}


def liquidaciones(db: Session, desde: dt.date | None = None, hasta: dt.date | None = None) -> list[dict[str, Any]]:
    """Un renglón por día de ventas: neto/comisión/bruto, abono BNB que lo cubre y reparto por sede."""
    cfg = common.ajuste(db, "atc")
    q = select(m.AtcTrx).order_by(m.AtcTrx.fecha_hora)
    trx = list(db.scalars(q))
    por_dia: dict[dt.date, list[m.AtcTrx]] = defaultdict(list)
    for t in trx:
        por_dia[t.fecha_hora.date()].append(t)
    bnb = list(db.scalars(select(m.Movimiento).where(m.Movimiento.banco == "BNB", m.Movimiento.monto_cent > 0)
                          .order_by(m.Movimiento.fecha_hora, m.Movimiento.id)))
    bnb_max = db.scalar(select(func.max(m.Movimiento.fecha_hora)).where(m.Movimiento.banco == "BNB"))
    usados: set[int] = set()
    sedes = {s.id: s for s in db.scalars(select(m.Sede))}
    out: list[dict[str, Any]] = []
    for dia in sorted(por_dia):
        ts = por_dia[dia]
        neto = sum(t.neto_cent for t in ts)
        bruto = sum(t.importe_cent for t in ts)
        com = sum(t.comision_cent for t in ts)
        por_sede: dict[int, int] = defaultdict(int)
        sin_sede = [t for t in ts if t.sede_id is None]
        for t in ts:
            if t.sede_id:
                por_sede[t.sede_id] += t.importe_cent
        ini = dt.datetime.combine(dia + dt.timedelta(days=1), dt.time.min)
        fin = dt.datetime.combine(dia + dt.timedelta(days=cfg["ventana_dias"]), dt.time.max)
        cand = [b for b in bnb if b.monto_cent == neto and ini <= b.fecha_hora <= fin and b.id not in usados]
        abono = cand[0] if cand else None
        if abono:
            usados.add(abono.id)
            estado = "CONCILIADA"
        elif bnb_max is None or bnb_max < fin:
            estado = "PENDIENTE_BNB"
        else:
            estado = "SIN_ABONO"
        out.append({"fecha": dia, "n": len(ts), "bruto": bruto, "comision": com, "neto": neto,
                    "abono": abono, "estado": estado, "candidatos": len(cand),
                    "por_sede": {sedes[k].codigo: v for k, v in sorted(por_sede.items()) if k in sedes},
                    "por_sede_id": dict(por_sede), "n_sin_sede": len(sin_sede),
                    "bruto_sin_sede": sum(t.importe_cent for t in sin_sede),
                    "bloqueada": bool(sin_sede)})
    if desde:
        out = [x for x in out if x["fecha"] >= desde]
    if hasta:
        out = [x for x in out if x["fecha"] <= hasta]
    return out
