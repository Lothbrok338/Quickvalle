"""Plantillas Jinja, formatos es-BO e iconos."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from . import models as m

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE / "templates"))

ICONS = {
    "panel": '<rect width="7" height="9" x="3" y="3" rx="1"/><rect width="7" height="5" x="14" y="3" rx="1"/><rect width="7" height="9" x="14" y="12" rx="1"/><rect width="7" height="5" x="3" y="16" rx="1"/>',
    "upload": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" x2="12" y1="3" y2="15"/>',
    "review": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    "list": '<line x1="8" x2="21" y1="6" y2="6"/><line x1="8" x2="21" y1="12" y2="12"/><line x1="8" x2="21" y1="18" y2="18"/><line x1="3" x2="3.01" y1="6" y2="6"/><line x1="3" x2="3.01" y1="12" y2="12"/><line x1="3" x2="3.01" y1="18" y2="18"/>',
    "card": '<rect width="20" height="14" x="2" y="5" rx="2"/><line x1="2" x2="22" y1="10" y2="10"/>',
    "file": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
    "shield": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
    "search": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    "alert": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/>',
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "arrow": '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
    "logout": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" x2="9" y1="12" y2="12"/>',
    "moon": '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    "building": '<rect width="16" height="20" x="4" y="2" rx="2"/><path d="M9 22v-4h6v4"/><path d="M8 6h.01M16 6h.01M12 6h.01M12 10h.01M12 14h.01M16 10h.01M16 14h.01M8 10h.01M8 14h.01"/>',
    "bank": '<line x1="3" x2="21" y1="22" y2="22"/><line x1="6" x2="6" y1="18" y2="11"/><line x1="10" x2="10" y1="18" y2="11"/><line x1="14" x2="14" y1="18" y2="11"/><line x1="18" x2="18" y1="18" y2="11"/><polygon points="12 2 20 7 4 7"/>',
    "users": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    "history": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
    "menu": '<line x1="4" x2="20" y1="6" y2="6"/><line x1="4" x2="20" y1="12" y2="12"/><line x1="4" x2="20" y1="18" y2="18"/>',
    "q": '<path d="M9 12.5 11.2 15 15.5 9"/><rect x="3" y="3" width="18" height="18" rx="5"/>',
    "refresh": '<path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M8 16H3v5"/>',
    "plus": '<path d="M5 12h14"/><path d="M12 5v14"/>',
    "info": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    "lock": '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
}


def icon(name: str, cls: str = "") -> Markup:
    return Markup(f'<svg class="i {cls}" viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>')


def bs(cent: int | float | None, con_signo: bool = False) -> str:
    """Bs en formato boliviano: 1.234,56"""
    if cent is None:
        return "—"
    v = cent / 100
    s = f"{abs(v):,.2f}".replace(",", "§").replace(".", ",").replace("§", ".")
    return ("-" if v < 0 else ("+" if con_signo and v > 0 else "")) + s


def fecha(v: dt.datetime | dt.date | None, hora: bool = True) -> str:
    if v is None:
        return "—"
    if isinstance(v, dt.datetime):
        return v.strftime("%d/%m/%Y %H:%M:%S") if hora else v.strftime("%d/%m/%Y")
    return v.strftime("%d/%m/%Y")


def hora(v: dt.datetime | None) -> str:
    return "—" if v is None else v.strftime("%H:%M:%S")


def corta(v: dt.datetime | None) -> str:
    return "—" if v is None else v.strftime("%d/%m %H:%M")


def duracion(seg: float | None) -> str:
    """'45 s', '16 min', '2 h 15 min', '7 días 3 h' (sin signo)."""
    if seg is None:
        return "—"
    from quickvalle_core.engine import humaniza
    return humaniza(seg)


def delta(seg: float | None) -> str:
    """Diferencia con signo, en la unidad que se lea mejor."""
    if seg is None:
        return "—"
    s = round(seg)
    if s == 0:
        return "0 s"
    return ("+" if s > 0 else "−") + duracion(abs(s))


ESTADOS = {
    m.SEGURO: ("Seguro", "ok"), m.PROBABLE: ("Probable", "info"), m.MANUAL: ("Confirmado", "ok"),
    m.REVISAR: ("Por revisar", "warn"), m.SIN_MATCH: ("Sin match", "bad"), m.PENDIENTE_BANCO: ("Esperando banco", "wait"),
    m.EXCLUIDO: ("En seguimiento", "wait"), m.ANULADA: ("Anulada", ""), m.NO_QR: ("Tarjeta", ""),
    "CONCILIADA": ("Conciliada", "ok"), "PENDIENTE_BNB": ("Esperando BNB", "wait"), "SIN_ABONO": ("Sin abono", "bad"),
}


def chip(estado: str) -> Markup:
    label, cls = ESTADOS.get(estado, (estado, ""))
    return Markup(f'<span class="chip {cls}">{escape(label)}</span>')


def conf(v: int | None) -> Markup:
    if v is None:
        return Markup('<span class="muted">—</span>')
    k = "" if v >= 85 else ("mid" if v >= 60 else "low")
    return Markup(f'<span class="conf {k}" title="Confianza del cruce"><i><b style="width:{v}%"></b></i>{v}</span>')


def iniciales(nombre: str) -> str:
    p = [x for x in nombre.split() if x]
    return (p[0][0] + (p[1][0] if len(p) > 1 else "")).upper() if p else "?"


templates.env.globals.update(icon=icon, bs=bs, duracion=duracion, fecha=fecha, hora=hora, corta=corta, delta=delta, chip=chip,
                             conf=conf, iniciales=iniciales, ESTADOS=ESTADOS)
templates.env.filters.update(bs=bs, fecha=fecha, hora=hora, corta=corta, delta=delta, chip=chip, conf=conf)
