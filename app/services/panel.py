"""Cifras del panel, cobertura de datos y gráfico diario (SVG generado en servidor)."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any

from markupsafe import Markup
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from . import common

CONCILIADOS = (m.SEGURO, m.PROBABLE, m.MANUAL)


def periodos_disponibles(db: Session, sede_ids: list[int]) -> list[str]:
    q = select(func.min(m.Factura.fecha_hora), func.max(m.Factura.fecha_hora))
    if sede_ids:
        q = q.where(m.Factura.sede_id.in_(sede_ids))
    a, b = db.execute(q).one()
    hoy = common.periodo(dt.date.today())
    if a is None:
        return [hoy]
    out, y, mth = [], a.year, a.month
    while (y, mth) <= (b.year, b.month):
        out.append(f"{y:04d}-{mth:02d}")
        y, mth = (y + 1, 1) if mth == 12 else (y, mth + 1)
    return list(reversed(out))


def nombre_periodo(p: str) -> str:
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
             "octubre", "noviembre", "diciembre"]
    return f"{meses[int(p[5:7]) - 1].capitalize()} {p[:4]}"


def resumen(db: Session, sede_ids: list[int], per: str) -> dict[str, Any]:
    ini, fin = common.rango_periodo(per)
    base = [m.Factura.fecha_hora >= ini, m.Factura.fecha_hora < fin]
    if sede_ids:
        base.append(m.Factura.sede_id.in_(sede_ids))
    filas = db.execute(select(m.Factura.sede_id, m.Factura.estado, func.count(), func.coalesce(func.sum(m.Factura.monto_cent), 0))
                       .where(*base).group_by(m.Factura.sede_id, m.Factura.estado)).all()
    por_estado: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    por_sede: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for sid, est, n, tot in filas:
        por_estado[est][0] += n
        por_estado[est][1] += tot
        por_sede[sid][est] += n
    cnt = lambda *e: sum(por_estado[x][0] for x in e)   # noqa: E731
    amt = lambda *e: sum(por_estado[x][1] for x in e)   # noqa: E731
    qr_total = cnt(*CONCILIADOS, m.REVISAR, m.SIN_MATCH, m.PENDIENTE_BANCO)
    concil = cnt(*CONCILIADOS)
    listos_q = select(func.count(), func.coalesce(func.sum(m.Factura.monto_cent), 0)).where(
        *base, m.Factura.es_qr, m.Factura.estado.in_(m.LISTOS), m.Factura.asiento_id.is_(None))
    listos_n, listos_amt = db.execute(listos_q).one()
    enviados = db.scalar(select(func.count()).where(*base, m.Factura.asiento_id.is_not(None)))
    return {
        "periodo": per, "qr_total": qr_total, "conciliadas": concil,
        "pct": (concil / qr_total) if qr_total else 0.0,
        "conciliadas_amt": amt(*CONCILIADOS), "revisar": cnt(m.REVISAR), "revisar_amt": amt(m.REVISAR),
        "sin_match": cnt(m.SIN_MATCH), "sin_match_amt": amt(m.SIN_MATCH),
        "pendiente": cnt(m.PENDIENTE_BANCO), "pendiente_amt": amt(m.PENDIENTE_BANCO),
        "excluidas": cnt(m.EXCLUIDO), "tarjetas": cnt(m.NO_QR), "tarjetas_amt": amt(m.NO_QR), "anuladas": cnt(m.ANULADA),
        "listos": listos_n, "listos_amt": listos_amt, "enviados": enviados,
        "por_sede": {k: dict(v) for k, v in por_sede.items()},
    }


def cobertura(db: Session) -> dict[str, Any]:
    def rng(banco: str):
        return db.execute(select(func.min(m.Movimiento.fecha_hora), func.max(m.Movimiento.fecha_hora))
                          .where(m.Movimiento.banco == banco)).one()
    bcp, bnb = rng("BCP"), rng("BNB")
    atc = db.execute(select(func.min(m.AtcTrx.fecha_hora), func.max(m.AtcTrx.fecha_hora))).one()
    siu = {sid: (mx, ultimo) for sid, mx, ultimo in db.execute(
        select(m.Factura.sede_id, func.max(m.Factura.fecha_hora), func.max(m.Factura.creado)).group_by(m.Factura.sede_id))}
    return {"bcp": bcp, "bnb": bnb, "atc": atc, "siu": siu}


def actividad(db: Session, sede_ids: list[int], limite: int = 8) -> list[m.Archivo]:
    q = select(m.Archivo).where(m.Archivo.estado == "ACTIVO").order_by(m.Archivo.id.desc()).limit(limite)
    if sede_ids:
        q = q.where((m.Archivo.sede_id.in_(sede_ids)) | (m.Archivo.sede_id.is_(None)))
    return list(db.scalars(q))


def por_dia(db: Session, sede_ids: list[int], per: str) -> list[dict[str, Any]]:
    ini, fin = common.rango_periodo(per)
    q = select(m.Factura.fecha_hora, m.Factura.estado).where(
        m.Factura.fecha_hora >= ini, m.Factura.fecha_hora < fin, m.Factura.es_qr, m.Factura.estado != m.ANULADA)
    if sede_ids:
        q = q.where(m.Factura.sede_id.in_(sede_ids))
    dias: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for ts, est in db.execute(q):
        k = "ok" if est in CONCILIADOS else {"REVISAR": "warn", "SIN_MATCH": "bad", "PENDIENTE_BANCO": "wait"}.get(est)
        if k:
            dias[ts.day][k] += 1
    ultimo = (fin - dt.timedelta(days=1)).day
    return [{"dia": d, **{k: dias[d].get(k, 0) for k in ("ok", "warn", "bad", "wait")}} for d in range(1, ultimo + 1)]


LEYENDA = [("ok", "Conciliadas", "var(--ok)"), ("warn", "Por revisar", "var(--warn)"),
           ("bad", "Sin match", "var(--bad)"), ("wait", "Esperando banco", "var(--wait)")]


def grafico_diario(datos: list[dict[str, Any]], per: str) -> Markup:
    """Barras apiladas por día. Separación de 2px entre segmentos, base recta, ejes recesivos."""
    W, H, L, B, T = 760, 210, 34, 24, 10
    n = len(datos)
    tope = max([sum(d[k] for k in ("ok", "warn", "bad", "wait")) for d in datos] + [1])
    paso = max(1, -(-tope // 4))
    tope = paso * 4
    ancho = (W - L) / n
    bw = max(6, ancho * 0.62)
    esc = (H - B - T) / tope
    p = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Facturas QR por día y estado de conciliación">', '<g class="grid">']
    for i in range(5):
        y = H - B - i * paso * esc
        p.append(f'<line x1="{L}" x2="{W}" y1="{y:.1f}" y2="{y:.1f}"/><text x="{L - 8}" y="{y + 4:.1f}" text-anchor="end">{i * paso}</text>')
    p.append("</g>")
    for i, d in enumerate(datos):
        x = L + i * ancho + (ancho - bw) / 2
        y = H - B
        total = sum(d[k] for k in ("ok", "warn", "bad", "wait"))
        tip = (f"{d['dia']:02d}/{per[5:7]}: {total} facturas QR · conciliadas {d['ok']} · por revisar {d['warn']} · "
               f"sin match {d['bad']} · esperando banco {d['wait']}")
        p.append(f'<g class="bar"><title>{tip}</title>')
        for k in ("ok", "warn", "bad", "wait"):
            if d[k]:
                h = d[k] * esc
                gap = 2 if y < H - B else 0
                p.append(f'<rect class="s-{k}" x="{x:.1f}" y="{y - h:.1f}" width="{bw:.1f}" height="{max(h - gap, 1):.1f}" rx="3"/>')
                y -= h
        p.append("</g>")
        if d["dia"] == 1 or d["dia"] % 5 == 0:
            p.append(f'<text x="{x + bw / 2:.1f}" y="{H - 6}" text-anchor="middle">{d["dia"]}</text>')
    p.append("</svg>")
    return Markup("".join(p))
