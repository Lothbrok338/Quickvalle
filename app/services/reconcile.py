"""Conciliación QR persistente: pendientes que esperan al banco, revisión y decisiones manuales."""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from quickvalle_core import engine as E

from .. import models as m
from . import common


def umbrales(db: Session) -> E.Umbrales:
    a = common.ajuste(db, "umbrales")
    return E.Umbrales(a["seguro_seg"], a["probable_seg"], a["revisar_seg"], a["margen_ambiguo_seg"],
                      a["penal_otra_ciudad_seg"], bool(a["degradar_ambiguos"]))


def cobertura_bcp(db: Session) -> tuple[dt.datetime | None, dt.datetime | None]:
    return db.execute(select(func.min(m.Movimiento.fecha_hora), func.max(m.Movimiento.fecha_hora))
                      .where(m.Movimiento.banco == "BCP")).one()


def ejecutar(db: Session, usuario: m.Usuario | None = None) -> dict[str, Any]:
    """Reevalúa todo lo abierto (pendiente / sin match / por revisar) contra los movimientos libres.

    Lo ya aceptado (SEGURO, PROBABLE, MANUAL) y lo ya enviado a SAP NO se toca.
    Los pendientes por falta de extracto se resuelven solos cuando llega el BCP que los cubre.
    """
    u = umbrales(db)
    _, bcp_max = cobertura_bcp(db)
    abiertas = list(db.scalars(select(m.Factura).where(
        m.Factura.es_qr, m.Factura.estado.in_(m.ABIERTOS), m.Factura.asiento_id.is_(None))))
    resumen = {"evaluadas": len(abiertas), "nuevos_seguro": 0, "nuevos_probable": 0, "nuevos_revisar": 0,
               "pendientes_banco": 0, "sin_match": 0, "resueltas_pendientes": 0}
    if not abiertas:
        return resumen

    ts_min = min(f.fecha_hora for f in abiertas) - dt.timedelta(days=1)
    ts_max = max(f.fecha_hora for f in abiertas) + dt.timedelta(days=1)
    usados = set(db.scalars(select(m.Factura.mov_id).where(m.Factura.mov_id.is_not(None))))
    movs = [mv for mv in db.scalars(select(m.Movimiento).where(
        m.Movimiento.banco == "BCP", m.Movimiento.es_qr, m.Movimiento.monto_cent > 0,
        m.Movimiento.fecha_hora >= ts_min, m.Movimiento.fecha_hora <= ts_max)) if mv.id not in usados]

    ciudades: dict[int, frozenset[str]] = {}
    sedes = {s.id: s for s in db.scalars(select(m.Sede))}
    for sid, s in sedes.items():
        ciudades[sid] = frozenset(common.norm(c) for c in common.cfg_sede(s)["ciudades"])

    invs = [E.Inv(f.id, f.fecha_hora, f.monto_cent, ciudades.get(f.sede_id, frozenset())) for f in abiertas]
    res = E.emparejar(invs, [E.Mov(mv.id, mv.fecha_hora, mv.monto_cent, mv.ciudad) for mv in movs], u)

    margen = dt.timedelta(seconds=u.revisar_seg)
    for f in abiertas:
        r = res[f.id]
        era_pendiente = f.estado == m.PENDIENTE_BANCO
        f.mov_id = f.mov_propuesto_id = None
        f.dif_seg, f.dif_signed, f.confianza = r.delta, r.delta_signed, r.confianza
        f.candidatos, f.motivo, f.origen = r.candidatos, r.motivo[:300], "AUTO"
        if r.estado in (E.SEGURO, E.PROBABLE):
            f.estado, f.mov_id = r.estado, r.mov_id
            resumen["nuevos_" + r.estado.lower()] += 1
            if era_pendiente:
                resumen["resueltas_pendientes"] += 1
        elif r.estado == E.REVISAR:
            f.estado, f.mov_propuesto_id = m.REVISAR, r.mov_id
            resumen["nuevos_revisar"] += 1
        else:
            cubierta = bcp_max is not None and f.fecha_hora + margen <= bcp_max
            if cubierta:
                f.estado, f.mov_propuesto_id = m.SIN_MATCH, r.cercano_id
                resumen["sin_match"] += 1
            else:
                f.estado, f.motivo = m.PENDIENTE_BANCO, "Esperando el extracto BCP que cubra esta fecha"
                f.dif_seg = f.dif_signed = f.confianza = None
                resumen["pendientes_banco"] += 1
    db.flush()
    common.evento(db, usuario, "CONCILIAR", detalle=resumen) if usuario else None
    return resumen


# --------------------------------------------------------------------- decisiones manuales

class DecisionInvalida(ValueError):
    pass


def candidatos(db: Session, f: m.Factura, ventana_h: int = 36, viewer: m.Usuario | None = None) -> list[dict[str, Any]]:
    """Todos los movimientos BCP con el mismo monto cerca en el tiempo (lo que ve la persona)."""
    ini, fin = f.fecha_hora - dt.timedelta(hours=ventana_h), f.fecha_hora + dt.timedelta(hours=ventana_h)
    movs = list(db.scalars(select(m.Movimiento).where(
        m.Movimiento.banco == "BCP", m.Movimiento.monto_cent == f.monto_cent,
        m.Movimiento.fecha_hora >= ini, m.Movimiento.fecha_hora <= fin)))
    if not movs:
        return []
    ocupados = {fa.mov_id: fa for fa in db.scalars(select(m.Factura).where(
        m.Factura.mov_id.in_([x.id for x in movs])))}
    sedes = {s.id: s for s in db.scalars(select(m.Sede))}
    out = []
    for mv in movs:
        d = (mv.fecha_hora - f.fecha_hora).total_seconds()
        usado = ocupados.get(mv.id)
        out.append({
            "id": mv.id, "fecha_hora": mv.fecha_hora, "nro_oper": mv.nro_oper, "glosa": mv.glosa.strip(),
            "ciudad": mv.ciudad, "dif_seg": abs(d), "dif_signed": d, "es_qr": mv.es_qr,
            "monto_cent": mv.monto_cent, "extra": mv.extra or {},
            # Un encargado de sede no ve datos de facturas de OTRA sede: solo que el movimiento ya está tomado.
            "usado_por": (None if not usado or usado.id == f.id else
                          (f"{sedes[usado.sede_id].codigo} · F-{usado.nro_factura}" if (viewer is None or viewer.rol == "ADMIN"
                                                                                       or usado.sede_id == viewer.sede_id)
                           else "otra sede")),
            "usado_id": usado.id if usado and usado.id != f.id else None,
            "usado_sap": bool(usado and usado.asiento_id),
            "libre": usado is None or usado.id == f.id,
            "propuesto": f.mov_propuesto_id == mv.id or f.mov_id == mv.id,
        })
    out.sort(key=lambda c: (not c["libre"], c["dif_seg"]))
    return out


def confirmar(db: Session, f: m.Factura, mov_id: int, usuario: m.Usuario, nota: str = "") -> None:
    if f.asiento_id:
        raise DecisionInvalida("La factura ya fue enviada a SAP; no se puede cambiar")
    if f.estado in (m.ANULADA, m.NO_QR) or not f.es_qr:
        raise DecisionInvalida("Esta factura no participa del cruce QR")
    mv = db.get(m.Movimiento, mov_id)
    if mv is None or mv.banco != "BCP":
        raise DecisionInvalida("Movimiento inexistente")
    if mv.monto_cent != f.monto_cent:
        raise DecisionInvalida("El monto del movimiento no coincide con la factura")
    otra = db.scalar(select(m.Factura).where(m.Factura.mov_id == mov_id, m.Factura.id != f.id))
    if otra:
        if usuario.rol == "ADMIN" or otra.sede_id == usuario.sede_id:
            raise DecisionInvalida(f"Ese movimiento ya está asignado a F-{otra.nro_factura}")
        raise DecisionInvalida("Ese movimiento ya está asignado a otra sede. Pasa la factura a seguimiento con el motivo "
                               "«Movimiento usado por otra sede» y el administrador nacional lo revisa.")
    d = (mv.fecha_hora - f.fecha_hora).total_seconds()
    f.mov_id, f.mov_propuesto_id, f.estado, f.origen = mv.id, None, m.MANUAL, "MANUAL"
    f.dif_seg, f.dif_signed, f.nota = abs(d), d, nota[:300]
    f.motivo = ""
    f.decidido_por, f.decidido_en = usuario.id, dt.datetime.now()
    common.evento(db, usuario, "CONFIRMAR", "factura", f.id, f.sede_id, nro_oper=mv.nro_oper, dif=d)
    db.flush()


def excluir(db: Session, f: m.Factura, usuario: m.Usuario, nota: str, motivo: str = "OTRO", dias: int = 3) -> None:
    """Saca la factura del cruce y abre su seguimiento: queda con motivo, plazo y bitácora hasta resolverse."""
    from . import seguimiento
    if f.asiento_id:
        raise DecisionInvalida("La factura ya fue enviada a SAP")
    if len(nota.strip()) < 5:
        raise DecisionInvalida("Escribe una nota (mín. 5 caracteres)")
    try:
        seguimiento.abrir(db, f, usuario, motivo, nota, dias)
    except seguimiento.SeguimientoInvalido as e:
        raise DecisionInvalida(str(e)) from e
    f.estado, f.mov_id, f.mov_propuesto_id, f.origen = m.EXCLUIDO, None, None, "MANUAL"
    f.nota, f.decidido_por, f.decidido_en = nota.strip()[:300], usuario.id, dt.datetime.now()
    common.evento(db, usuario, "EXCLUIR", "factura", f.id, f.sede_id, nota=nota)
    db.flush()


def reabrir(db: Session, f: m.Factura, usuario: m.Usuario, _desde_seguimiento: bool = False) -> None:
    from . import seguimiento
    if f.asiento_id:
        raise DecisionInvalida("La factura ya fue enviada a SAP")
    abierto = seguimiento.abierto_de(db, f.id)
    if abierto and not _desde_seguimiento:
        seguimiento.cerrar(db, abierto, usuario, "REABIERTA", "Se deshizo la decisión")
    if f.estado not in (m.MANUAL, m.EXCLUIDO, m.SEGURO, m.PROBABLE):
        return
    f.mov_id = f.mov_propuesto_id = None
    f.estado, f.origen, f.nota, f.motivo = m.PENDIENTE_BANCO, "AUTO", "", ""
    f.dif_seg = f.dif_signed = f.confianza = None
    common.evento(db, usuario, "REABRIR", "factura", f.id, f.sede_id)
    db.flush()
    ejecutar(db)


def reasignar(db: Session, destino: m.Factura, mov_id: int, usuario: m.Usuario, nota: str = "") -> dict[str, str]:
    """Solo el administrador nacional: le quita el movimiento a la factura que lo tiene y se lo da a `destino`.

    La factura que lo tenía vuelve al cruce (puede quedar sin match o con otro candidato). Nada de lo enviado a SAP se toca.
    """
    if usuario.rol != "ADMIN":
        raise DecisionInvalida("Solo el administrador nacional puede reasignar un movimiento entre facturas")
    owner = db.scalar(select(m.Factura).where(m.Factura.mov_id == mov_id, m.Factura.id != destino.id))
    if owner is None:
        confirmar(db, destino, mov_id, usuario, nota)
        return {"antes": "libre"}
    if owner.asiento_id:
        raise DecisionInvalida(f"El movimiento pertenece a F-{owner.nro_factura} ({owner.sede.codigo}), que ya fue enviada a SAP")
    if destino.asiento_id:
        raise DecisionInvalida("La factura destino ya fue enviada a SAP")
    previo = f"{owner.sede.codigo} · F-{owner.nro_factura}"
    owner.mov_id = owner.mov_propuesto_id = None
    owner.estado, owner.origen, owner.nota, owner.motivo = m.PENDIENTE_BANCO, "AUTO", "", ""
    owner.dif_seg = owner.dif_signed = owner.confianza = None
    db.flush()
    confirmar(db, destino, mov_id, usuario, nota or f"Reasignado desde {previo}")
    common.evento(db, usuario, "REASIGNAR", "factura", destino.id, destino.sede_id, desde=previo, hacia=f"F-{destino.nro_factura}", mov=mov_id)
    ejecutar(db)                      # la factura que lo perdió se vuelve a evaluar sin ese movimiento
    return {"antes": previo}
