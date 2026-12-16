"""Bitácora de accesos y freno de fuerza bruta (en base de datos: sirve con varias réplicas)."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from ..ctx import agente_var, ip_var

MAX_FALLOS_CUENTA = 6      # intentos fallidos seguidos por correo
MAX_FALLOS_IP = 30         # por IP (más alto: varias sedes pueden salir por la misma red)
VENTANA_MIN = 15


def registrar(db: Session, evento: str, usuario: m.Usuario | None = None, email: str = "", detalle: str = "") -> None:
    db.add(m.Acceso(usuario_id=usuario.id if usuario else None, email=(email or (usuario.email if usuario else ""))[:120],
                    evento=evento, ip=ip_var.get(), agente=agente_var.get(), detalle=detalle[:200]))


def bloqueado(db: Session, email: str) -> bool:
    desde = dt.datetime.now() - dt.timedelta(minutes=VENTANA_MIN)
    ultimo_ok = db.scalar(select(func.max(m.Acceso.ts)).where(m.Acceso.email == email, m.Acceso.evento == "LOGIN_OK"))
    ref = max(desde, ultimo_ok) if ultimo_ok else desde
    por_cuenta = db.scalar(select(func.count()).where(m.Acceso.email == email, m.Acceso.evento == "LOGIN_FALLIDO",
                                                      m.Acceso.ts > ref)) or 0
    por_ip = db.scalar(select(func.count()).where(m.Acceso.ip == ip_var.get(), m.Acceso.evento == "LOGIN_FALLIDO",
                                                  m.Acceso.ts > desde)) or 0
    return por_cuenta >= MAX_FALLOS_CUENTA or por_ip >= MAX_FALLOS_IP


def dispositivo(ua: str) -> str:
    """Resumen legible del User-Agent: 'Chrome · Windows'."""
    u = ua or ""
    nav = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                               ("Safari/", "Safari")) if k in u), "Navegador")
    so = next((n for k, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                              ("Mac OS", "macOS"), ("Linux", "Linux")) if k in u), "")
    return f"{nav} · {so}" if so else nav
