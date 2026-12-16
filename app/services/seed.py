from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..config import settings
from ..db import Base, SessionLocal, engine
from ..security import hash_password
from . import asientos, common

log = logging.getLogger("quickvalle")

CBBA_CFG = {
    "glosa_caja": "SFC151 CAJA QUICK VALLE TIQUIPAYA CBBA", "asig_caja": "SFC151",
    "texto_cab_tarj": "SFC151", "ref_tarj": "SFC151",
    "asig_tarjeta": "UNID-CBBA", "asig_atc": "UNI-CBBA",
    "ciudades": ["COCHABAMBA", "CBBA", "CBB"],
}


# Las otras sedes se crean solo con su identidad. Cuentas, centro de beneficio, caja y asignaciones
# los completa el administrador (Administración → Sedes); hasta entonces no se generan sus asientos SAP.
SEDES_BASE = [
    ("LPZ", "La Paz", "LA PAZ", ["LA PAZ"]),
    ("SCZ", "Santa Cruz", "SANTA CRUZ", ["SANTA CRUZ"]),
    ("SUC", "Sucre", "SUCRE", []),
    ("TRI", "Trinidad", "TRINIDAD", []),
]


def _migrar() -> None:
    """Aplica las migraciones de Alembic (producción/desarrollo). Los tests crean las tablas directo."""
    if settings.entorno == "test":
        Base.metadata.create_all(engine)
        return
    from alembic import command
    from alembic.config import Config

    raiz = Path(__file__).resolve().parents[2]
    cfg = Config(str(raiz / "alembic.ini"))
    cfg.set_main_option("script_location", str(raiz / "alembic"))
    command.upgrade(cfg, "head")


def inicializar() -> None:
    _migrar()
    with SessionLocal() as db:
        if not db.scalar(select(m.Sede).where(m.Sede.codigo == "CBBA")):
            db.add(m.Sede(codigo="CBBA", nombre="Cochabamba", siu_nombre="COCHABAMBA", caja="SFC151", config=CBBA_CFG))
        for codigo, nombre, siu, ciudades in SEDES_BASE:
            if not db.scalar(select(m.Sede).where(m.Sede.codigo == codigo)):
                db.add(m.Sede(codigo=codigo, nombre=nombre, siu_nombre=siu, caja="", config={"ciudades": ciudades}))
        admin = db.scalar(select(m.Usuario).where(m.Usuario.email == settings.admin_email.lower()))
        if admin is None:
            pw = settings.admin_password
            if not pw:
                if settings.entorno == "prod":
                    log.warning("ADMIN_PASSWORD no definido: no se crea el administrador inicial")
                    pw = ""
                else:
                    pw = "admin1234"
                    log.warning("Entorno dev: administrador %s / %s", settings.admin_email, pw)
            if pw:
                # En producción la clave inicial es temporal: se obliga a cambiarla en el primer ingreso
                db.add(m.Usuario(email=settings.admin_email.lower(), nombre="Administrador nacional",
                                 pass_hash=hash_password(pw), rol="ADMIN",
                                 debe_cambiar_clave=settings.entorno == "prod"))
        db.flush()
        if asientos.plantilla_activa(db) is None:
            f = Path(os.environ.get("PLANTILLA_INICIAL", "plantillas/Plantilla_SAP_maestra.xlsx"))
            if f.is_file():
                admin = db.scalar(select(m.Usuario).where(m.Usuario.rol == "ADMIN"))
                if admin:
                    asientos.guardar_plantilla(db, admin, f.name, f.read_bytes())
        db.commit()
        if settings.entorno != "test":
            from . import reconcile
            reconcile.ejecutar(db)        # refresca textos y estados de lo abierto (idempotente)
            db.commit()
