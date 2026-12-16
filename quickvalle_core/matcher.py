"""Matcher entre el reporte de ingresos de una sede y el extracto BCP nacional.

Llave de cruce: misma fecha + mismo monto + hora más cercana, con asignación 1 a 1
(scipy.optimize.linear_sum_assignment) dentro de cada grupo fecha+monto.
Port fiel del notebook QUICKVALLE V4.3 (lógica de negocio sin cambios).
"""
from __future__ import annotations

import datetime as dt
import os
import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

import numpy as np
from scipy.optimize import linear_sum_assignment

REQUERIDOS_CBB = ("Fecha", "Numero Factura", "Monto", "Nombre Estudiante")
REQUERIDOS_BCP = ("Fecha", "Hora", "Importe", "Nro Oper")
MAX_FILAS_ESCANEO = 60

COLUMNAS_CBB = {
    "Nro": ("Nro", "Nro.", "N"),
    "Fecha": ("Fecha",),
    "Numero Factura": ("Numero Factura", "Nro Factura", "Factura"),
    "Nit/C.I.": ("Nit C I", "Nit CI", "Nit"),
    "Razon Social": ("Razon Social",),
    "Nombre Estudiante": ("Nombre Estudiante", "Estudiante"),
    "Tipo Pago": ("Tipo Pago",),
    "Monto": ("Monto",),
    "Canal de Pago": ("Canal de Pago", "Canal"),
    "Estado": ("Estado",),
}
COLUMNAS_BCP = {
    "Fecha": ("Fecha",),
    "Hora": ("Hora",),
    "Glosa": ("Glosa", "Descripcion"),
    "Importe": ("Importe", "Monto"),
    "Nro Oper": ("Nro Oper", "Numero Operacion", "Nro Operacion"),
    "Cd Confirmacion": ("Cd Confirmacion", "Cod Confirmacion", "Codigo Confirmacion"),
}
OBLIGATORIAS_CBB = ("Fecha", "Numero Factura", "Monto")
OBLIGATORIAS_BCP = ("Fecha", "Hora", "Importe", "Nro Oper")

ESTADO_SEGURO = "MATCH_SEGURO"
ESTADO_PROBABLE = "MATCH_PROBABLE"
ESTADO_REVISAR = "REVISAR"
ESTADO_SIN_MATCH = "SIN_MATCH"
ESTADO_INCOMPLETO = "DATOS_INCOMPLETOS"
ESTADO_NO_QR = "NO_QR"
ESTADO_HISTORICO = "MATCH_HISTORICO_CERRADO"
COSTO_PROHIBIDO = 1e9


@dataclass(frozen=True)
class Config:
    seguro_seg: float = 5.0
    probable_seg: float = 30.0
    revisar_seg: float = 120.0
    margen_ambiguo_seg: float = 2.0
    degradar_ambiguos: bool = True
    solo_qr_bcp: bool = True
    patron_qr_glosa: str = "QR"
    tipos_pago_qr: tuple[str, ...] = ("QR",)
    ciudad_propia: tuple[str, ...] = ("COCHABAMBA", "CBBA", "CBB")


# ----------------------------- normalización ------------------------------ #

def norm_texto(valor: Any) -> str:
    if valor is None:
        return ""
    s = unicodedata.normalize("NFD", str(valor))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = re.sub(r"[^A-Za-z0-9]+", " ", s.upper())
    return re.sub(r"\s+", " ", s).strip()


def norm_id(valor: Any) -> str:
    if valor is None:
        return ""
    if isinstance(valor, bool):
        return str(valor)
    if isinstance(valor, int):
        return str(valor)
    if isinstance(valor, float):
        return str(int(valor)) if valor.is_integer() else repr(valor)
    s = re.sub(r"\s+", "", str(valor).strip())
    if re.fullmatch(r"-?\d+\.0+", s):
        s = s.split(".")[0]
    return s


def _contiene_palabras(celda_norm: str, requerido_norm: str) -> bool:
    if not celda_norm or not requerido_norm:
        return False
    return re.search(r"(?:^| )" + re.escape(requerido_norm) + r"(?:$| )", celda_norm) is not None


def a_datetime(valor: Any) -> dt.datetime | None:
    if valor is None or valor == "":
        return None
    if isinstance(valor, dt.datetime):
        return valor
    if isinstance(valor, dt.date):
        return dt.datetime(valor.year, valor.month, valor.day)
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        try:
            return dt.datetime(1899, 12, 30) + dt.timedelta(days=float(valor))
        except (OverflowError, ValueError):
            return None
    texto = str(valor).strip()
    if not texto:
        return None
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y %H:%M:%S",
                "%d-%m-%Y %H:%M", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(texto, fmt)
        except ValueError:
            continue
    return None


def redondear_a_segundo(valor: dt.datetime | None) -> dt.datetime | None:
    if valor is None or valor.microsecond == 0:
        return valor
    return (valor + dt.timedelta(microseconds=500000)).replace(microsecond=0)


def a_time(valor: Any) -> dt.time | None:
    if valor is None or valor == "":
        return None
    if isinstance(valor, dt.datetime):
        return valor.time()
    if isinstance(valor, dt.time):
        return valor
    if isinstance(valor, dt.timedelta):
        t = int(valor.total_seconds()) % 86400
        return dt.time(t // 3600, (t % 3600) // 60, t % 60)
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        t = int(round((float(valor) % 1.0) * 86400)) % 86400
        return dt.time(t // 3600, (t % 3600) // 60, t % 60)
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            return dt.datetime.strptime(str(valor).strip(), fmt).time()
        except ValueError:
            continue
    return None


def a_centavos(valor: Any) -> int | None:
    if valor is None or valor == "" or isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return int(round(float(valor) * 100))
    texto = str(valor).strip().replace(" ", "")
    if not texto:
        return None
    if "," in texto and "." in texto:
        texto = texto.replace(",", "") if texto.rfind(".") > texto.rfind(",") else texto.replace(".", "").replace(",", ".")
    elif "," in texto:
        texto = texto.replace(",", ".") if len(texto.split(",")[-1]) <= 2 else texto.replace(",", "")
    try:
        return int(round(float(texto) * 100))
    except ValueError:
        return None


def centavos_a_float(c: int | None) -> float | None:
    return None if c is None else c / 100.0


# ------------------------------- lectura ---------------------------------- #

def leer_libro(ruta: str) -> list[tuple[str, list[list[Any]]]]:
    ext = os.path.splitext(ruta)[1].lower()
    if ext == ".xls":
        return _leer_xls(ruta)
    if ext in (".xlsx", ".xlsm"):
        return _leer_xlsx(ruta)
    raise ValueError(f"Extension no soportada: {ruta}")


def _leer_xls(ruta):
    import xlrd
    libro = xlrd.open_workbook(ruta)
    hojas = []
    for nombre in libro.sheet_names():
        hoja = libro.sheet_by_name(nombre)
        filas = []
        for r in range(hoja.nrows):
            fila = []
            for c in range(hoja.ncols):
                celda = hoja.cell(r, c)
                if celda.ctype == xlrd.XL_CELL_DATE:
                    fila.append(_xls_fecha(celda.value, libro.datemode))
                elif celda.ctype == xlrd.XL_CELL_EMPTY:
                    fila.append(None)
                elif celda.ctype == xlrd.XL_CELL_BOOLEAN:
                    fila.append(bool(celda.value))
                else:
                    fila.append(celda.value)
            filas.append(fila)
        hojas.append((nombre, filas))
    return hojas


def _xls_fecha(valor, datemode):
    import xlrd
    try:
        if valor < 1:
            return xlrd.xldate_as_datetime(valor, datemode).time()
        return xlrd.xldate_as_datetime(valor, datemode)
    except (ValueError, OverflowError, xlrd.XLDateError):
        return valor


def _leer_xlsx(ruta):
    import openpyxl
    libro = openpyxl.load_workbook(ruta, data_only=True, read_only=True)
    try:
        return [(n, [list(f) for f in libro[n].iter_rows(values_only=True)]) for n in libro.sheetnames]
    finally:
        libro.close()


# ------------------------ detección de encabezados ------------------------ #

def detectar_fila_encabezado(filas, requeridos: Iterable[str]) -> int | None:
    req = [norm_texto(r) for r in requeridos]
    for i, fila in enumerate(filas[:MAX_FILAS_ESCANEO]):
        celdas = [norm_texto(v) for v in fila]
        if all(any(c == r or _contiene_palabras(c, r) for c in celdas) for r in req):
            return i
    return None


def mapear_columnas(encabezado, definicion) -> dict[str, int]:
    celdas = [norm_texto(v) for v in encabezado]
    mapa, usados = {}, set()
    for canonico, variantes in definicion.items():
        idx = _buscar_columna(celdas, variantes, usados)
        if idx is not None:
            mapa[canonico] = idx
            usados.add(idx)
    return mapa


def _buscar_columna(celdas, variantes, usados):
    for v in variantes:
        nv = norm_texto(v)
        for i, c in enumerate(celdas):
            if i not in usados and c == nv:
                return i
    for v in variantes:
        nv = norm_texto(v)
        for i, c in enumerate(celdas):
            if i not in usados and _contiene_palabras(c, nv):
                return i
    return None


@dataclass
class TablaDetectada:
    ruta: str
    hoja: str
    fila_encabezado: int
    filas: list[list[Any]]
    columnas: dict[str, int]


def identificar_tablas(rutas: Sequence[str]) -> tuple[TablaDetectada, TablaDetectada]:
    cbb, bcp = [], []
    for ruta in rutas:
        for hoja, filas in leer_libro(ruta):
            f = detectar_fila_encabezado(filas, REQUERIDOS_CBB)
            if f is not None:
                cols = mapear_columnas(filas[f], COLUMNAS_CBB)
                if all(c in cols for c in OBLIGATORIAS_CBB):
                    cbb.append(TablaDetectada(ruta, hoja, f, filas, cols))
                    continue
            f = detectar_fila_encabezado(filas, REQUERIDOS_BCP)
            if f is not None:
                cols = mapear_columnas(filas[f], COLUMNAS_BCP)
                if all(c in cols for c in OBLIGATORIAS_BCP):
                    bcp.append(TablaDetectada(ruta, hoja, f, filas, cols))
    if not cbb or not bcp:
        raise ValueError(f"No pude identificar ambas tablas. CBB={[(c.ruta, c.hoja) for c in cbb]} BCP={[(c.ruta, c.hoja) for c in bcp]}")
    if len(cbb) > 1 or len(bcp) > 1:
        raise ValueError("Identificación ambigua: más de una hoja califica.")
    return cbb[0], bcp[0]


# ------------------------------- registros -------------------------------- #

@dataclass
class RegistroCBB:
    fila_excel: int
    crudo: dict[str, Any]
    fecha_hora: dt.datetime | None
    centavos: int | None
    es_qr: bool
    problemas: list[str] = field(default_factory=list)

    @property
    def fecha(self):
        return None if self.fecha_hora is None else self.fecha_hora.date()

    @property
    def utilizable(self):
        return self.fecha_hora is not None and self.centavos is not None


@dataclass
class MovimientoBCP:
    fila_excel: int
    crudo: dict[str, Any]
    fecha_hora: dt.datetime | None
    centavos: int | None
    nro_oper: Any
    nro_oper_norm: str
    glosa: str
    cd_confirmacion: Any
    es_qr: bool

    @property
    def fecha(self):
        return None if self.fecha_hora is None else self.fecha_hora.date()

    @property
    def elegible(self):
        return self.fecha_hora is not None and self.centavos is not None and self.centavos > 0


def _celda(fila, idx):
    return fila[idx] if idx < len(fila) else None


def cargar_cochabamba(tabla: TablaDetectada, cfg: Config) -> list[RegistroCBB]:
    cols = tabla.columnas
    out = []
    for i in range(tabla.fila_encabezado + 1, len(tabla.filas)):
        fila = tabla.filas[i]
        crudo = {c: _celda(fila, idx) for c, idx in cols.items()}
        if not _es_fila_datos_cbb(crudo):
            continue
        fecha_hora = redondear_a_segundo(a_datetime(crudo.get("Fecha")))
        centavos = a_centavos(crudo.get("Monto"))
        tipo_pago = norm_texto(crudo.get("Tipo Pago"))
        canal = norm_texto(crudo.get("Canal de Pago"))
        qr_norm = [norm_texto(t) for t in cfg.tipos_pago_qr]
        es_qr = any(t in (tipo_pago, canal) for t in qr_norm) or any(
            _contiene_palabras(tipo_pago, t) or _contiene_palabras(canal, t) for t in qr_norm)
        problemas = []
        if fecha_hora is None:
            problemas.append("FECHA_INVALIDA")
        elif fecha_hora.time() == dt.time(0, 0, 0):
            problemas.append("SIN_HORA")
        if centavos is None:
            problemas.append("MONTO_NO_NUMERICO")
        elif centavos <= 0:
            problemas.append("MONTO_NO_POSITIVO")
        if not norm_id(crudo.get("Numero Factura")):
            problemas.append("SIN_NUMERO_FACTURA")
        estado = norm_texto(crudo.get("Estado"))
        if estado and estado != "VALIDO":
            problemas.append(f"ESTADO_{estado}")
        out.append(RegistroCBB(i + 1, crudo, fecha_hora, centavos, es_qr, problemas))
    return out


def _es_fila_datos_cbb(crudo) -> bool:
    if all(v is None or str(v).strip() == "" for v in crudo.values()):
        return False
    if norm_texto(crudo.get("Fecha")) == "FECHA" and norm_texto(crudo.get("Monto")) == "MONTO":
        return False
    tiene_nro = isinstance(crudo.get("Nro"), (int, float)) and not isinstance(crudo.get("Nro"), bool)
    return tiene_nro or bool(norm_id(crudo.get("Numero Factura")))


def cargar_bcp(tabla: TablaDetectada, cfg: Config) -> list[MovimientoBCP]:
    cols = tabla.columnas
    out = []
    for i in range(tabla.fila_encabezado + 1, len(tabla.filas)):
        fila = tabla.filas[i]
        crudo = {c: _celda(fila, idx) for c, idx in cols.items()}
        if all(v is None or str(v).strip() == "" for v in crudo.values()):
            continue
        if norm_texto(crudo.get("Fecha")) == "FECHA" and norm_texto(crudo.get("Importe")) == "IMPORTE":
            continue
        fecha = a_datetime(crudo.get("Fecha"))
        hora = a_time(crudo.get("Hora"))
        fecha_hora = None
        if fecha is not None:
            fecha_hora = redondear_a_segundo(dt.datetime.combine(fecha.date(), hora) if hora is not None else fecha)
        glosa = "" if crudo.get("Glosa") is None else str(crudo["Glosa"])
        out.append(MovimientoBCP(
            i + 1, crudo, fecha_hora, a_centavos(crudo.get("Importe")), crudo.get("Nro Oper"),
            norm_id(crudo.get("Nro Oper")), glosa, crudo.get("Cd Confirmacion"),
            _contiene_palabras(norm_texto(glosa), norm_texto(cfg.patron_qr_glosa))))
    return out


# -------------------------------- matching -------------------------------- #

@dataclass
class Resultado:
    registro: RegistroCBB
    movimiento: MovimientoBCP | None
    diferencia_seg: float | None
    estado: str
    candidatos: int
    segundo_delta: float | None
    margen: float | None
    ambiguo: bool
    motivo: str
    candidato_cercano: MovimientoBCP | None = None
    candidato_cercano_delta: float | None = None
    origen: str = "AUTOMÁTICO"
    historico: bool = False
    inconsistencia_historica: str = ""


def emparejar(registros, movimientos, cfg: Config = Config()) -> list[Resultado]:
    elegibles = [m for m in movimientos if m.elegible and (m.es_qr or not cfg.solo_qr_bcp)]
    grupos_bcp: dict[tuple, list[MovimientoBCP]] = {}
    for m in elegibles:
        grupos_bcp.setdefault((m.fecha, m.centavos), []).append(m)
    resultados, grupos_cbb = [], {}
    for reg in registros:
        if not reg.es_qr:
            resultados.append(_simple(reg, ESTADO_NO_QR, "Tipo de pago no QR"))
            continue
        if not reg.utilizable:
            resultados.append(_simple(reg, ESTADO_INCOMPLETO, ", ".join(reg.problemas) or "Fecha o monto inválido"))
            continue
        grupos_cbb.setdefault((reg.fecha, reg.centavos), []).append(reg)
    for clave, grupo in grupos_cbb.items():
        resultados.extend(_emparejar_grupo(grupo, grupos_bcp.get(clave, []), cfg))
    resultados.sort(key=lambda r: r.registro.fila_excel)
    return resultados


def _simple(reg, estado, motivo):
    return Resultado(reg, None, None, estado, 0, None, None, False, motivo)


def _emparejar_grupo(grupo, candidatos, cfg: Config) -> list[Resultado]:
    if not candidatos:
        return [_simple(r, ESTADO_SIN_MATCH, "Sin ningún movimiento BCP con la misma fecha y monto") for r in grupo]
    deltas = np.array([[abs((r.fecha_hora - m.fecha_hora).total_seconds()) for m in candidatos] for r in grupo], dtype=float)
    costos = np.where(deltas <= cfg.revisar_seg, deltas, COSTO_PROHIBIDO + deltas)
    filas, columnas = linear_sum_assignment(costos)
    asignado = {int(i): int(j) for i, j in zip(filas, columnas) if deltas[i, j] <= cfg.revisar_seg}
    ocupados = set(asignado.values())
    resultados = []
    for i, reg in enumerate(grupo):
        en_ventana = [j for j in range(len(candidatos)) if deltas[i, j] <= cfg.revisar_seg]
        ordenados = sorted(en_ventana, key=lambda j: (deltas[i, j], candidatos[j].fila_excel))
        segundo = float(deltas[i, ordenados[1]]) if len(ordenados) > 1 else None
        j = asignado.get(i)
        if j is None:
            cercano = int(np.argmin(deltas[i]))
            if en_ventana:
                motivo = "El movimiento BCP más cercano ya fue asignado a otro pago"
            else:
                motivo = (f"Ningún movimiento BCP dentro de {cfg.revisar_seg:g} s; el más cercano con la misma "
                          f"fecha y monto está a {deltas[i, cercano]:.0f} s (Nro Oper. {candidatos[cercano].nro_oper}, no asignado)")
            resultados.append(Resultado(reg, None, None, ESTADO_SIN_MATCH, len(en_ventana), segundo, None, False,
                                        motivo, candidatos[cercano], round(float(deltas[i, cercano]), 3)))
            continue
        delta = float(deltas[i, j])
        margen = None if segundo is None else round(segundo - delta, 3)
        libre_cercano = any(k not in ocupados and deltas[i, k] <= delta + cfg.margen_ambiguo_seg
                            for k in en_ventana if k != j)
        estado = _clasificar(delta, cfg)
        motivo = ""
        if libre_cercano and cfg.degradar_ambiguos and estado in (ESTADO_SEGURO, ESTADO_PROBABLE):
            motivo = f"Degradado a REVISAR: hay otro movimiento BCP libre a menos de {cfg.margen_ambiguo_seg:g} s"
            estado = ESTADO_REVISAR
        resultados.append(Resultado(reg, candidatos[j], round(delta, 3), estado, len(en_ventana), segundo, margen,
                                    libre_cercano, motivo))
    return resultados


def _clasificar(delta, cfg):
    if delta <= cfg.seguro_seg:
        return ESTADO_SEGURO
    if delta <= cfg.probable_seg:
        return ESTADO_PROBABLE
    if delta <= cfg.revisar_seg:
        return ESTADO_REVISAR
    return ESTADO_SIN_MATCH


def conflicto_ciudad(res: Resultado, cfg: Config) -> bool:
    if res.movimiento is None:
        return False
    v = norm_texto(res.movimiento.cd_confirmacion)
    return bool(v) and v not in cfg.ciudad_propia


def ejecutar(ruta_cbb_bcp: Sequence[str], cfg: Config = Config()) -> dict[str, Any]:
    tabla_cbb, tabla_bcp = identificar_tablas(ruta_cbb_bcp)
    registros = cargar_cochabamba(tabla_cbb, cfg)
    movimientos = cargar_bcp(tabla_bcp, cfg)
    resultados = emparejar(registros, movimientos, cfg)
    return {"tabla_cbb": tabla_cbb, "tabla_bcp": tabla_bcp, "registros": registros,
            "movimientos": movimientos, "resultados": resultados}
