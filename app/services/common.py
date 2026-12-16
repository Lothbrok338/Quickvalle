from __future__ import annotations

import datetime as dt
import re
import unicodedata
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..ctx import ip_var

DEFAULT_SEDE_CFG: dict[str, Any] = {
    "sociedad": "BO01", "tipo_doc": "DB", "moneda": "BOB", "centro_beneficio": 10010101,
    "cuenta_qr": 110103042, "cuenta_tarjeta": 210103002, "cuenta_caja": 110101001,
    "glosa_caja": "", "asig_caja": "",
    "texto_cab_qr": "SIU", "ref_qr": "SIU", "texto_cab_tarj": "", "ref_tarj": "",
    "asig_tarjeta": "", "asig_atc": "", "ciudades": [], "max_debes": 500,
}

DEFAULT_AJUSTES: dict[str, dict[str, Any]] = {
    "umbrales": {"seguro_seg": 5.0, "probable_seg": 30.0, "revisar_seg": 120.0, "margen_ambiguo_seg": 2.0,
                 "penal_otra_ciudad_seg": 60.0, "degradar_ambiguos": True},
    "atc": {"cuenta_banco": 110103012, "cuenta_comision": 110201008, "cuenta_transitoria": 210103002,
            "ventana_dias": 4, "asig_comision": "QUICKVALLE", "texto_cab": "SFC151", "referencia": "SFC151",
            "centro_beneficio": 10010101, "sociedad": "BO01", "tipo_doc": "DB", "moneda": "BOB",
            "desfase_horas_csv": 4},
}


def norm(texto: Any) -> str:
    if texto is None:
        return ""
    s = unicodedata.normalize("NFD", str(texto))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9]+", " ", s.upper())).strip()


def ajuste(db: Session, clave: str) -> dict[str, Any]:
    fila = db.get(m.Ajuste, clave)
    base = dict(DEFAULT_AJUSTES.get(clave, {}))
    if fila:
        base.update(fila.valor or {})
    return base


def guardar_ajuste(db: Session, clave: str, valor: dict[str, Any]) -> None:
    fila = db.get(m.Ajuste, clave)
    if fila is None:
        db.add(m.Ajuste(clave=clave, valor=valor))
    else:
        fila.valor = valor
    db.flush()


def cfg_sede(sede: m.Sede) -> dict[str, Any]:
    c = dict(DEFAULT_SEDE_CFG)
    c.update(sede.config or {})
    return c


def evento(db: Session, usuario: m.Usuario | None, accion: str, entidad: str = "", entidad_id: int | None = None,
           sede_id: int | None = None, **detalle: Any) -> None:
    db.add(m.Evento(usuario_id=usuario.id if usuario else None, sede_id=sede_id, accion=accion,
                    entidad=entidad, entidad_id=entidad_id, detalle=detalle, ip=ip_var.get()))


def periodo(fecha: dt.datetime | dt.date) -> str:
    return f"{fecha.year:04d}-{fecha.month:02d}"


def rango_periodo(p: str) -> tuple[dt.datetime, dt.datetime]:
    a, mth = int(p[:4]), int(p[5:7])
    ini = dt.datetime(a, mth, 1)
    fin = dt.datetime(a + (mth == 12), (mth % 12) + 1, 1)
    return ini, fin


def sedes_activas(db: Session) -> list[m.Sede]:
    return list(db.scalars(select(m.Sede).where(m.Sede.activa).order_by(m.Sede.nombre)))
