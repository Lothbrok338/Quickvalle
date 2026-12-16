"""Motor de conciliación QR (puro, sin base de datos ni Excel).

Evolución del matcher del notebook V4.3, misma lógica de negocio con 3 mejoras:

1. El pool de movimientos bancarios es NACIONAL: se asigna a la vez para todas las sedes,
   de modo que un movimiento BCP nunca lo reclaman dos sedes.
2. El grupo de asignación es solo el MONTO (no fecha+monto): un pago a las 23:59:58 y su
   abono a las 00:00:03 del día siguiente ya no se pierden. La ventana de tiempo sigue siendo
   la que manda.
3. Cada resultado trae una CONFIANZA (0-100) y la diferencia CON SIGNO (banco - factura),
   para mostrar el nivel de certeza en vez de forzar una respuesta.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

SEGURO, PROBABLE, REVISAR, SIN_MATCH = "SEGURO", "PROBABLE", "REVISAR", "SIN_MATCH"
COSTO_PROHIBIDO = 1e9


@dataclass(frozen=True)
class Umbrales:
    seguro_seg: float = 5.0
    probable_seg: float = 30.0
    revisar_seg: float = 120.0
    margen_ambiguo_seg: float = 2.0
    penal_otra_ciudad_seg: float = 60.0
    degradar_ambiguos: bool = True


@dataclass
class Inv:
    id: int
    ts: dt.datetime
    cents: int
    ciudades: frozenset[str] = frozenset()  # ciudades propias de la sede (normalizadas)


@dataclass
class Mov:
    id: int
    ts: dt.datetime
    cents: int
    ciudad: str = ""  # "Cd. Confirmación" normalizada ("" si no trae)


@dataclass
class Resultado:
    inv_id: int
    estado: str
    mov_id: int | None = None          # asignado (SEGURO/PROBABLE/REVISAR)
    delta: float | None = None         # |banco - factura| en segundos
    delta_signed: float | None = None  # banco - factura (negativo = el banco abonó antes)
    candidatos: int = 0
    segundo_delta: float | None = None
    ambiguo: bool = False
    confianza: int | None = None
    motivo: str = ""
    cercano_id: int | None = None      # solo SIN_MATCH: movimiento más cercano con ese monto
    cercano_delta: float | None = None


def humaniza(seg: float) -> str:
    """Segundos → '45 s', '16 min', '2 h 15 min', '7 días 3 h'."""
    s = int(round(abs(seg)))
    if s < 120:
        return f"{s} s"
    if s < 600:
        return f"{s // 60} min" + (f" {s % 60} s" if s % 60 else "")
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        h, mi = divmod(s // 60, 60)
        return f"{h} h" + (f" {mi} min" if mi else "")
    d, h = divmod(s // 3600, 24)
    return f"{d} día{'s' if d != 1 else ''}" + (f" {h} h" if h else "")


def _clasificar(delta: float, u: Umbrales) -> str:
    if delta <= u.seguro_seg:
        return SEGURO
    if delta <= u.probable_seg:
        return PROBABLE
    if delta <= u.revisar_seg:
        return REVISAR
    return SIN_MATCH


def confianza(delta: float, candidatos: int, ambiguo: bool, otra_ciudad: bool) -> int:
    """0-100. Baja con la diferencia horaria, la competencia de candidatos y la ciudad."""
    if delta <= 5:
        p = 100 - delta
    elif delta <= 30:
        p = 95 - (delta - 5) * 1.2
    else:
        p = 65 - (delta - 30) * 0.4
    p -= min(15, 5 * max(0, candidatos - 1))
    if ambiguo:
        p -= 20
    if otra_ciudad:
        p -= 25
    return int(max(5, min(100, round(p))))


def emparejar(invs: list[Inv], movs: list[Mov], u: Umbrales = Umbrales(),
              prohibidos: frozenset[tuple[int, int]] | set[tuple[int, int]] = frozenset()) -> dict[int, Resultado]:
    """Asignación 1 a 1 (algoritmo húngaro) dentro de cada grupo de monto."""
    por_monto_movs: dict[int, list[Mov]] = {}
    for m in movs:
        por_monto_movs.setdefault(m.cents, []).append(m)
    por_monto_invs: dict[int, list[Inv]] = {}
    for i in invs:
        por_monto_invs.setdefault(i.cents, []).append(i)

    out: dict[int, Resultado] = {}
    for cents, grupo in por_monto_invs.items():
        cand = por_monto_movs.get(cents, [])
        if not cand:
            for i in grupo:
                out[i.id] = Resultado(i.id, SIN_MATCH, motivo="Sin movimiento bancario con ese monto")
            continue
        out.update(_grupo(grupo, cand, u, prohibidos))
    return out


def _grupo(grupo: list[Inv], cand: list[Mov], u: Umbrales, prohibidos=frozenset()) -> dict[int, Resultado]:
    deltas = np.array([[1e12 if (i.id, m.id) in prohibidos else abs((i.ts - m.ts).total_seconds()) for m in cand] for i in grupo], dtype=float)
    otra = np.array([[bool(m.ciudad) and bool(i.ciudades) and m.ciudad not in i.ciudades for m in cand] for i in grupo])
    efectivo = deltas + otra * u.penal_otra_ciudad_seg
    costos = np.where(deltas <= u.revisar_seg, efectivo, COSTO_PROHIBIDO + efectivo)
    filas, cols = linear_sum_assignment(costos)
    asignado = {int(r): int(c) for r, c in zip(filas, cols) if deltas[r, c] <= u.revisar_seg}
    ocupados = set(asignado.values())

    res: dict[int, Resultado] = {}
    for r, inv in enumerate(grupo):
        en_ventana = [c for c in range(len(cand)) if deltas[r, c] <= u.revisar_seg]
        orden = sorted(en_ventana, key=lambda c: (deltas[r, c], cand[c].id))
        segundo = float(deltas[r, orden[1]]) if len(orden) > 1 else None
        c = asignado.get(r)
        if c is None:
            cercano = int(np.argmin(deltas[r]))
            if en_ventana:
                motivo = "El movimiento más cercano ya fue asignado a otra factura"
            else:
                motivo = (f"Ningún movimiento a menos de {humaniza(u.revisar_seg)}; el más cercano con ese monto "
                          f"está a {humaniza(deltas[r, cercano])}")
            res[inv.id] = Resultado(inv.id, SIN_MATCH, candidatos=len(en_ventana), segundo_delta=segundo,
                                    motivo=motivo, cercano_id=cand[cercano].id,
                                    cercano_delta=round(float(deltas[r, cercano]), 3))
            continue
        d = float(deltas[r, c])
        libre_cercano = any(k not in ocupados and deltas[r, k] <= d + u.margen_ambiguo_seg
                            for k in en_ventana if k != c)
        estado = _clasificar(d, u)
        motivos: list[str] = []
        if otra[r, c]:
            motivos.append(f"El movimiento trae ciudad '{cand[c].ciudad}', distinta a la de la sede")
            if estado in (SEGURO, PROBABLE):
                estado = REVISAR
        if libre_cercano and u.degradar_ambiguos and estado in (SEGURO, PROBABLE):
            motivos.append(f"Otro movimiento libre a menos de {u.margen_ambiguo_seg:g} s")
            estado = REVISAR
        res[inv.id] = Resultado(
            inv.id, estado, mov_id=cand[c].id, delta=round(d, 3),
            delta_signed=round((cand[c].ts - inv.ts).total_seconds(), 3),
            candidatos=len(en_ventana), segundo_delta=segundo, ambiguo=libre_cercano,
            confianza=confianza(d, len(en_ventana), libre_cercano, bool(otra[r, c])),
            motivo="; ".join(motivos))
    return res
