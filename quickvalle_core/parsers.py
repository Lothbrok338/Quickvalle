"""Lectores de archivos de entrada (SIU, BCP, BNB, ATC). Detectan el tipo por estructura."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import os
from dataclasses import dataclass, field
from typing import Any

from .matcher import (a_centavos, a_datetime, a_time, norm_id, norm_texto, redondear_a_segundo,
                      detectar_fila_encabezado, mapear_columnas, _contiene_palabras,
                      REQUERIDOS_CBB, REQUERIDOS_BCP, COLUMNAS_CBB, COLUMNAS_BCP,
                      OBLIGATORIAS_CBB, OBLIGATORIAS_BCP, _xls_fecha)

SIU, BCP, BNB, ATC_CSV, ATC_CLASIF = "SIU", "BCP", "BNB", "ATC_CSV", "ATC_CLASIF"

REQ_BNB = ("Fecha", "Hora", "Creditos", "Codigo de transaccion")
REQ_ATC_CSV = ("Sucursal", "Fecha", "Hora", "Importe", "Importe Comision", "Importe Neto")
REQ_ATC_CLASIF = ("Fecha", "Importe", "Importe Comision", "Importe Neto", "Sede", "Comprobante", "Nro Autorizacion")


class ArchivoNoReconocido(ValueError):
    pass


# ----------------------------------------------------------------------------- lectura

def leer_hojas(data: bytes, nombre: str) -> list[tuple[str, list[list[Any]]]]:
    ext = os.path.splitext(nombre)[1].lower()
    if ext == ".xls":
        import xlrd
        libro = xlrd.open_workbook(file_contents=data)
        hojas = []
        for n in libro.sheet_names():
            h = libro.sheet_by_name(n)
            filas = []
            for r in range(h.nrows):
                fila = []
                for c in range(h.ncols):
                    cel = h.cell(r, c)
                    if cel.ctype == xlrd.XL_CELL_DATE:
                        fila.append(_xls_fecha(cel.value, libro.datemode))
                    elif cel.ctype == xlrd.XL_CELL_EMPTY:
                        fila.append(None)
                    elif cel.ctype == xlrd.XL_CELL_BOOLEAN:
                        fila.append(bool(cel.value))
                    else:
                        fila.append(cel.value)
                filas.append(fila)
            hojas.append((n, filas))
        return hojas
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        libro = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        try:
            return [(n, [list(f) for f in libro[n].iter_rows(values_only=True)]) for n in libro.sheetnames]
        finally:
            libro.close()
    raise ArchivoNoReconocido(f"Extensión no soportada: {nombre}")


def _csv_filas(data: bytes) -> list[dict[str, str]] | None:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            texto = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return None
    try:
        dialecto = csv.Sniffer().sniff(texto[:4096], delimiters=",;\t")
    except csv.Error:
        dialecto = csv.excel
    lector = csv.DictReader(io.StringIO(texto), dialect=dialecto)
    if not lector.fieldnames:
        return None
    cab = {norm_texto(h): h for h in lector.fieldnames if h}
    if not all(norm_texto(r) in cab for r in REQ_ATC_CSV):
        return None
    return [{norm_texto(k): v for k, v in fila.items() if k} for fila in lector]


def detectar(data: bytes, nombre: str) -> str:
    ext = os.path.splitext(nombre)[1].lower()
    if ext == ".csv":
        if _csv_filas(data) is not None:
            return ATC_CSV
        raise ArchivoNoReconocido("El CSV no tiene la estructura del reporte ATC (Sucursal, Fecha, Hora, Importe, Comisión, Neto)")
    try:
        hojas = leer_hojas(data, nombre)
    except ArchivoNoReconocido:
        raise
    except Exception as e:  # noqa: BLE001  (zip corrupto, formato inválido, etc.)
        raise ArchivoNoReconocido("El archivo está dañado o no es un Excel válido") from e
    for _, filas in hojas:
        if detectar_fila_encabezado(filas, REQUERIDOS_CBB) is not None:
            f = detectar_fila_encabezado(filas, REQUERIDOS_CBB)
            if all(c in mapear_columnas(filas[f], COLUMNAS_CBB) for c in OBLIGATORIAS_CBB):
                return SIU
        f = detectar_fila_encabezado(filas, REQUERIDOS_BCP)
        if f is not None and all(c in mapear_columnas(filas[f], COLUMNAS_BCP) for c in OBLIGATORIAS_BCP):
            return BCP
        if detectar_fila_encabezado(filas, REQ_ATC_CLASIF) is not None:
            return ATC_CLASIF
        if detectar_fila_encabezado(filas, REQ_BNB) is not None:
            return BNB
    raise ArchivoNoReconocido("No reconozco el archivo: no coincide con SIU, BCP, BNB ni ATC")


# ----------------------------------------------------------------------------- modelos

@dataclass
class FilaSiu:
    nro: int | None
    nro_factura: str
    fecha_hora: dt.datetime | None
    monto_cent: int | None
    tipo_pago: str
    canal: str
    estudiante: str
    nit: str
    razon_social: str
    estado: str
    fila: int


@dataclass
class ReporteSiu:
    sede_texto: str          # "COCHABAMBA" (texto tras "SEDE ")
    caja: str                # "SFC151"
    filas: list[FilaSiu] = field(default_factory=list)


@dataclass
class FilaBanco:
    banco: str
    fecha_hora: dt.datetime
    monto_cent: int
    nro_oper: str
    glosa: str
    ciudad: str
    codigo: str
    huella: str
    es_qr: bool
    extra: dict = field(default_factory=dict)


@dataclass
class FilaAtc:
    comprobante: str
    autorizacion: str
    fecha_hora: dt.datetime
    importe_cent: int
    comision_cent: int
    neto_cent: int
    cuotas: str
    sucursal: str
    sede_texto: str  # solo en ATC_CLASIF
    huella: str


# ----------------------------------------------------------------------------- SIU

def _txt(v: Any) -> str:
    return "" if v is None else str(v).strip()


def parse_siu(data: bytes, nombre: str) -> ReporteSiu:
    for _, filas in leer_hojas(data, nombre):
        f = detectar_fila_encabezado(filas, REQUERIDOS_CBB)
        if f is None:
            continue
        cols = mapear_columnas(filas[f], COLUMNAS_CBB)
        if not all(c in cols for c in OBLIGATORIAS_CBB):
            continue
        sede_texto, caja = "", ""
        for fila in filas[:f]:
            celdas = [_txt(c) for c in fila]
            for i, c in enumerate(celdas):
                n = norm_texto(c)
                if n.startswith("SEDE ") and not sede_texto:
                    sede_texto = n[5:].strip()
                if n == "CAJA" and not caja:
                    caja = next((x for x in celdas[i + 1:] if x), "")
        rep = ReporteSiu(sede_texto=sede_texto, caja=caja)
        for i in range(f + 1, len(filas)):
            fila = filas[i]
            crudo = {c: (fila[idx] if idx < len(fila) else None) for c, idx in cols.items()}
            if all(v is None or str(v).strip() == "" for v in crudo.values()):
                continue
            if norm_texto(crudo.get("Fecha")) == "FECHA":
                continue
            nro = crudo.get("Nro")
            nro_f = norm_id(crudo.get("Numero Factura"))
            if not (isinstance(nro, (int, float)) and not isinstance(nro, bool)) and not nro_f:
                continue  # pie de totales
            rep.filas.append(FilaSiu(
                nro=int(nro) if isinstance(nro, (int, float)) and not isinstance(nro, bool) else None,
                nro_factura=nro_f,
                fecha_hora=redondear_a_segundo(a_datetime(crudo.get("Fecha"))),
                monto_cent=a_centavos(crudo.get("Monto")),
                tipo_pago=_txt(crudo.get("Tipo Pago")), canal=_txt(crudo.get("Canal de Pago")),
                estudiante=_txt(crudo.get("Nombre Estudiante")), nit=norm_id(crudo.get("Nit/C.I.")),
                razon_social=_txt(crudo.get("Razon Social")), estado=_txt(crudo.get("Estado")), fila=i + 1))
        return rep
    raise ArchivoNoReconocido("No encontré la tabla del reporte de ingresos SIU")


# ----------------------------------------------------------------------------- bancos

def _huella(*partes: Any) -> str:
    return hashlib.sha1("|".join(str(p) for p in partes).encode("utf-8")).hexdigest()[:24]


def _con_secuencia(filas: list, ) -> None:
    """Dos filas idénticas en un mismo archivo no deben colisionar: se les agrega secuencia."""
    vistas: dict[str, int] = {}
    for f in filas:
        n = vistas.get(f.huella, 0)
        vistas[f.huella] = n + 1
        if n:
            f.huella = f"{f.huella}#{n}"


def parse_bcp(data: bytes, nombre: str) -> list[FilaBanco]:
    for _, filas in leer_hojas(data, nombre):
        f = detectar_fila_encabezado(filas, REQUERIDOS_BCP)
        if f is None:
            continue
        cols = mapear_columnas(filas[f], COLUMNAS_BCP)
        if not all(c in cols for c in OBLIGATORIAS_BCP):
            continue
        cab = {norm_texto(v): i for i, v in enumerate(filas[f]) if v is not None}
        ex = lambda fila, k: _txt(fila[cab[k]]) if k in cab and cab[k] < len(fila) and fila[cab[k]] is not None else ""  # noqa: E731
        out: list[FilaBanco] = []
        for fila in filas[f + 1:]:
            crudo = {c: (fila[idx] if idx < len(fila) else None) for c, idx in cols.items()}
            if all(v is None or str(v).strip() == "" for v in crudo.values()):
                continue
            fecha, hora = a_datetime(crudo.get("Fecha")), a_time(crudo.get("Hora"))
            cents = a_centavos(crudo.get("Importe"))
            if fecha is None or cents is None:
                continue
            ts = redondear_a_segundo(dt.datetime.combine(fecha.date(), hora) if hora else fecha)
            glosa = _txt(crudo.get("Glosa"))
            oper = norm_id(crudo.get("Nro Oper"))
            saldo = a_centavos(fila[cab["SALDO"]]) if "SALDO" in cab and cab["SALDO"] < len(fila) else None
            extra = {k: v for k, v in {"tipo": ex(fila, "TIPO"), "sucursal": ex(fila, "SUC AGE"), "usuario": ex(fila, "USUARIO"),
                                       "saldo": saldo, "ciudad_txt": _txt(crudo.get("Cd Confirmacion"))}.items() if v not in ("", None)}
            out.append(FilaBanco(BCP, ts, cents, oper, glosa, norm_texto(crudo.get("Cd Confirmacion")), "",
                                 _huella(BCP, ts, cents, oper, glosa),
                                 _contiene_palabras(norm_texto(glosa), "QR"), extra))
        _con_secuencia(out)
        return out
    raise ArchivoNoReconocido("No encontré la tabla del extracto BCP")


def parse_bnb(data: bytes, nombre: str) -> list[FilaBanco]:
    for _, filas in leer_hojas(data, nombre):
        f = detectar_fila_encabezado(filas, REQ_BNB)
        if f is None:
            continue
        cab = {norm_texto(v): i for i, v in enumerate(filas[f]) if v is not None}
        g = lambda fila, k: fila[cab[k]] if k in cab and cab[k] < len(fila) else None  # noqa: E731
        out: list[FilaBanco] = []
        for fila in filas[f + 1:]:
            fecha, hora = a_datetime(g(fila, "FECHA")), a_time(g(fila, "HORA"))
            cred, deb = a_centavos(g(fila, "CREDITOS")), a_centavos(g(fila, "DEBITOS"))
            monto = (cred or 0) - (deb or 0)
            if fecha is None or not monto:
                continue
            ts = dt.datetime.combine(fecha.date(), hora or dt.time(0, 0))
            codigo = _txt(g(fila, "CODIGO DE TRANSACCION"))
            desc = _txt(g(fila, "DESCRIPCION"))
            saldo = a_centavos(g(fila, "SALDO"))
            extra = {k: v for k, v in {"oficina": _txt(g(fila, "OFICINA")), "adicionales": _txt(g(fila, "ADICIONALES")),
                                       "confirmacion": _txt(g(fila, "CONFIRMACION")), "saldo": saldo}.items() if v not in ("", None)}
            out.append(FilaBanco(BNB, ts, monto, norm_id(g(fila, "REFERENCIA")), desc, "", codigo,
                                 _huella(BNB, ts, monto, codigo), False, extra))
        _con_secuencia(out)
        return out
    raise ArchivoNoReconocido("No encontré la tabla del extracto BNB")


# ----------------------------------------------------------------------------- ATC

def _fecha_atc(valor: Any) -> dt.date | None:
    if isinstance(valor, dt.datetime):
        return valor.date()
    if isinstance(valor, dt.date):
        return valor
    s = _txt(valor)
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def parse_atc_csv(data: bytes, nombre: str) -> list[FilaAtc]:
    filas = _csv_filas(data)
    if filas is None:
        raise ArchivoNoReconocido("CSV ATC no reconocido")
    out: list[FilaAtc] = []
    for r in filas:
        fecha = _fecha_atc(r.get("FECHA"))
        hora = a_time(r.get("HORA")) or dt.time(0, 0)
        imp, com, neto = a_centavos(r.get("IMPORTE")), a_centavos(r.get("IMPORTE COMISION")), a_centavos(r.get("IMPORTE NETO"))
        if fecha is None or imp is None or com is None or neto is None:
            continue
        ts = dt.datetime.combine(fecha, hora)
        comp, aut = _txt(r.get("COMPROBANTE")), _txt(r.get("NRO AUTORIZACION"))
        out.append(FilaAtc(comp, aut, ts, imp, com, neto, _txt(r.get("NUMERO DE CUOTA")),
                           _txt(r.get("SUCURSAL")), "", _huella(ATC_CSV, comp, aut, ts, imp)))
    _con_secuencia(out)
    return out


def parse_atc_clasificado(data: bytes, nombre: str) -> list[FilaAtc]:
    """Excel ATC nacional ya clasificado a mano por SEDE (se usa para importar la clasificación)."""
    for _, filas in leer_hojas(data, nombre):
        f = detectar_fila_encabezado(filas, REQ_ATC_CLASIF)
        if f is None:
            continue
        cab = {norm_texto(v): i for i, v in enumerate(filas[f]) if v is not None}
        g = lambda fila, k: fila[cab[k]] if k in cab and cab[k] < len(fila) else None  # noqa: E731
        out: list[FilaAtc] = []
        for fila in filas[f + 1:]:
            fecha = _fecha_atc(g(fila, "FECHA"))
            hora = a_time(g(fila, "HORA")) or dt.time(0, 0)
            imp, com, neto = (a_centavos(g(fila, "IMPORTE")), a_centavos(g(fila, "IMPORTE COMISION")),
                              a_centavos(g(fila, "IMPORTE NETO")))
            if fecha is None or imp is None or com is None or neto is None:
                continue
            ts = dt.datetime.combine(fecha, hora)
            comp, aut = _txt(g(fila, "COMPROBANTE")), _txt(g(fila, "NRO AUTORIZACION"))
            out.append(FilaAtc(comp, aut, ts, imp, com, neto, "", _txt(g(fila, "SUCURSAL")),
                               norm_texto(g(fila, "SEDE")), _huella(ATC_CSV, comp, aut, ts, imp)))
        _con_secuencia(out)
        return out
    raise ArchivoNoReconocido("No encontré la tabla del ATC clasificado")
