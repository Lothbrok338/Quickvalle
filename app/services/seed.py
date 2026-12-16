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


def crear_usuarios_iniciales(db, especificacion: str) -> int:
    """Crea usuarios a partir de un JSON [{email, nombre, rol, sede (código), clave}].

    Solo crea los que no existen y los obliga a cambiar la clave en su primer ingreso. Pensado para
    la puesta en marcha: se define la variable USUARIOS_INICIALES, se despliega y se borra.
    """
    import json
    try:
        filas = json.loads(especificacion)
    except ValueError:
        log.warning("USUARIOS_INICIALES no es un JSON válido; se ignora")
        return 0
    creados = 0
    for f in filas:
        email = str(f.get("email", "")).strip().lower()
        if not email or db.scalar(select(m.Usuario).where(m.Usuario.email == email)):
            continue
        rol = str(f.get("rol", "CONTADOR")).upper()
        sede = db.scalar(select(m.Sede).where(m.Sede.codigo == str(f.get("sede", "")).upper())) if f.get("sede") else None
        if rol not in ("ADMIN", "CONTADOR", "LECTOR") or len(str(f.get("clave", ""))) < 8 or (rol != "ADMIN" and sede is None):
            log.warning("Usuario inicial omitido por datos incompletos: %s", email)
            continue
        db.add(m.Usuario(email=email, nombre=str(f.get("nombre", email)), pass_hash=hash_password(str(f["clave"])), rol=rol,
                         sede_id=None if rol == "ADMIN" else sede.id, debe_cambiar_clave=True))
        creados += 1
    db.flush()
    return creados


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
        if os.environ.get("USUARIOS_INICIALES"):
            n = crear_usuarios_iniciales(db, os.environ["USUARIOS_INICIALES"])
            log.info("Usuarios iniciales creados: %s", n)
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
