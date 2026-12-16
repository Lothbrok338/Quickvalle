"""Llenado de la PLANTILLA MAESTRA SAP sin alterarla.

La plantilla ("Upload entrada de diario general", hoja "03") trae el complemento de
SAP (webextension), metadatos y estilos. Cualquier librería que "reescriba" el libro
(openpyxl, pandas, etc.) los pierde y la plantilla deja de funcionar.

Por eso aquí NO se reescribe el libro: se abre el .xlsx como zip, se parchea solo
`xl/worksheets/sheet1.xml` (filas 10 y 16 en adelante), se agregan cadenas al final de
`xl/sharedStrings.xml` y UN estilo al final de `xl/styles.xml` (formato dd/mm/aaaa).
Todas las demás partes del zip se copian byte a byte y en el mismo orden.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from dataclasses import dataclass
from xml.sax.saxutils import escape

HOJA_XML = "xl/worksheets/sheet1.xml"
SST_XML = "xl/sharedStrings.xml"
STYLES_XML = "xl/styles.xml"

# Columnas de detalle que usa el proceso actual (VBA): B,C,D,E,F,L,O,R
MAX_POSICIONES_SAP = 600

# Verificación de que la plantilla es la correcta (igual que el VBA).
FIRMAS = {"B8": "BUKRS", "C14": "HKONT", "D14": "SGTXT", "E14": "WRSOL",
          "F14": "WRHAB", "L14": "PRCTR", "O14": "VALUT", "R14": "ZUONR"}


class PlantillaInvalida(ValueError):
    pass


@dataclass
class Cabecera:
    sociedad: str          # B10  BUKRS
    tipo_doc: str          # C10  BLART
    fecha: dt.date         # D10/E10 BLDAT/BUDAT (cierre de mes)
    mes: int               # F10  MONAT (texto)
    texto: str             # G10  BKTXT
    moneda: str            # H10  WAERS
    referencia: str        # L10  XBLNR


@dataclass
class Linea:
    cuenta: int            # C  HKONT
    glosa: str             # D  SGTXT (máx. 50)
    debe: float | None     # E  WRSOL
    haber: float | None    # F  WRHAB
    centro_beneficio: int  # L  PRCTR
    fecha_valor: dt.date   # O  VALUT
    asignacion: str | int  # R  ZUONR (máx. 18)


def _serial(d: dt.date) -> int:
    return (d - dt.date(1899, 12, 30)).days


def _num(x: float | int) -> str:
    if isinstance(x, int):
        return str(x)
    return repr(round(float(x), 2))


class _Sst:
    """Agrega cadenas al final de sharedStrings.xml sin tocar las existentes."""

    def __init__(self, xml: str):
        self.xml = xml
        m = re.search(r'<sst [^>]*?count="(\d+)"[^>]*?uniqueCount="(\d+)"', xml)
        if not m:
            raise PlantillaInvalida("sharedStrings.xml no tiene count/uniqueCount")
        self.count, self.unique = int(m.group(1)), int(m.group(2))
        self.n0 = self.unique
        self.nuevos: dict[str, int] = {}
        self.cadenas_existentes: dict[str, int] = {}
        for i, si in enumerate(re.findall(r"<si>(.*?)</si>", xml, re.S)):
            m2 = re.fullmatch(r"<t(?: xml:space=\"preserve\")?>(.*?)</t>", si, re.S)
            if m2 and m2.group(1) not in self.cadenas_existentes:
                self.cadenas_existentes[m2.group(1)] = i
        self.refs = 0

    def idx(self, texto: str) -> int:
        self.refs += 1
        clave = escape(texto)
        if clave in self.cadenas_existentes:
            return self.cadenas_existentes[clave]
        if texto in self.nuevos:
            return self.nuevos[texto]
        i = self.n0 + len(self.nuevos)
        self.nuevos[texto] = i
        return i

    def render(self) -> str:
        if not self.nuevos and not self.refs:
            return self.xml
        def _si(t: str) -> str:
            attr = ' xml:space="preserve"' if t != t.strip() else ""
            return f"<si><t{attr}>{escape(t)}</t></si>"

        extra = "".join(_si(t) for t in self.nuevos)
        xml = self.xml.replace("</sst>", extra + "</sst>")
        xml = re.sub(r'count="\d+"', f'count="{self.count + self.refs}"', xml, count=1)
        xml = re.sub(r'uniqueCount="\d+"', f'uniqueCount="{self.unique + len(self.nuevos)}"', xml, count=1)
        return xml


def _agregar_estilo_fecha(styles: str) -> tuple[str, int]:
    """Agrega al final de cellXfs un estilo idéntico al de columna (id 2) con fecha 14."""
    m = re.search(r'<cellXfs count="(\d+)">(.*?)</cellXfs>', styles, re.S)
    if not m:
        raise PlantillaInvalida("styles.xml sin cellXfs")
    n = int(m.group(1))
    nuevo = ('<xf numFmtId="14" fontId="11" fillId="0" borderId="0" xfId="0" '
             'applyNumberFormat="1" applyFont="1" applyAlignment="1"><alignment vertical="top"/></xf>')
    styles = styles.replace(m.group(0), f'<cellXfs count="{n + 1}">{m.group(2)}{nuevo}</cellXfs>', 1)
    return styles, n


def _celda_texto(ref: str, s: int, sst: _Sst, texto: str) -> str:
    return f'<c r="{ref}" s="{s}" t="s"><v>{sst.idx(texto)}</v></c>'


def _celda_num(ref: str, s: int, valor) -> str:
    return f'<c r="{ref}" s="{s}"><v>{_num(valor)}</v></c>'


def validar_plantilla(contenido: bytes) -> None:
    """Comprueba que es la plantilla maestra SAP (mismas firmas que el VBA)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(contenido))
        hoja = z.read(HOJA_XML).decode("utf-8")
        sst = z.read(SST_XML).decode("utf-8")
        z.read(STYLES_XML)
    except Exception as e:  # noqa: BLE001
        raise PlantillaInvalida(f"No es un .xlsx válido de plantilla SAP: {e}") from e
    cadenas = [re.sub(r"<[^>]+>", "", s) for s in re.findall(r"<si>(.*?)</si>", sst, re.S)]
    for ref, esperado in FIRMAS.items():
        m = re.search(rf'<c r="{ref}"[^>]*? t="s"[^>]*><v>(\d+)</v>', hoja)
        if not m or cadenas[int(m.group(1))].strip() != esperado:
            raise PlantillaInvalida(f"La plantilla no coincide: {ref} debe ser {esperado}")
    if "webextension" not in "".join(z.namelist()).lower():
        # No es obligatorio, pero lo avisamos: la plantilla original sí lo trae.
        pass


def llenar_plantilla(plantilla: bytes, cab: Cabecera, lineas: list[Linea],
                     asignacion_numerica_si_digitos: bool = True) -> bytes:
    """Devuelve una copia de la plantilla con cabecera (fila 10) y detalle (fila 16+)."""
    validar_plantilla(plantilla)
    if len(lineas) > MAX_POSICIONES_SAP:
        raise ValueError(f"SAP admite máximo {MAX_POSICIONES_SAP} posiciones por importación")
    zin = zipfile.ZipFile(io.BytesIO(plantilla))
    hoja = zin.read(HOJA_XML).decode("utf-8")
    sst = _Sst(zin.read(SST_XML).decode("utf-8"))
    styles, s_fecha = _agregar_estilo_fecha(zin.read(STYLES_XML).decode("utf-8"))

    # ---- fila 10 (cabecera) ------------------------------------------------
    cierre = _serial(cab.fecha)
    fila10 = (
        '<row r="10" spans="1:25" x14ac:dyDescent="0.25">'
        + _celda_texto("B10", 2, sst, cab.sociedad)
        + _celda_texto("C10", 2, sst, cab.tipo_doc)
        + f'<c r="D10" s="11"><v>{cierre}</v></c>'
        + f'<c r="E10" s="11"><v>{cierre}</v></c>'
        + _celda_texto("F10", 12, sst, str(cab.mes))
        + _celda_texto("G10", 13, sst, cab.texto)
        + _celda_texto("H10", 2, sst, cab.moneda)
        + _celda_texto("L10", 14, sst, cab.referencia)
        + "</row>"
    )
    hoja, n = re.subn(r'<row r="10" [^>]*>.*?</row>', lambda _m: fila10, hoja, count=1, flags=re.S)
    if n != 1:
        raise PlantillaInvalida("No encontré la fila 10 de cabecera")

    # ---- detalle (fila 16 en adelante) ----------------------------------------
    filas = []
    for i, ln in enumerate(lineas):
        r = 16 + i
        c = [_celda_texto(f"B{r}", 2, sst, cab.sociedad),
             _celda_num(f"C{r}", 2, int(ln.cuenta)),
             _celda_texto(f"D{r}", 2, sst, ln.glosa[:50])]
        if ln.debe:
            c.append(_celda_num(f"E{r}", 2, round(ln.debe, 2)))
        if ln.haber:
            c.append(_celda_num(f"F{r}", 2, round(ln.haber, 2)))
        c.append(_celda_num(f"L{r}", 2, int(ln.centro_beneficio)))
        c.append(f'<c r="O{r}" s="{s_fecha}"><v>{_serial(ln.fecha_valor)}</v></c>')
        asig = ln.asignacion
        if asignacion_numerica_si_digitos and re.fullmatch(r"\d{1,15}", str(asig)):
            c.append(_celda_num(f"R{r}", 3, int(asig)))
        else:
            c.append(_celda_texto(f"R{r}", 3, sst, str(asig)[:18]))
        filas.append(f'<row r="{r}" spans="1:25" x14ac:dyDescent="0.25">{"".join(c)}</row>')
    if filas:
        hoja = hoja.replace("</sheetData>", "".join(filas) + "</sheetData>", 1)
        ultima = 15 + len(filas)
        hoja = re.sub(r'<dimension ref="A1:Y\d+"/>', f'<dimension ref="A1:Y{ultima}"/>', hoja, count=1)

    # ---- reescribir el zip: solo 3 partes cambian --------------------------------
    cambios = {HOJA_XML: hoja.encode("utf-8"), SST_XML: sst.render().encode("utf-8"),
               STYLES_XML: styles.encode("utf-8")}
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w") as zout:
        for info in zin.infolist():
            datos = cambios.get(info.filename, zin.read(info.filename))
            nuevo = zipfile.ZipInfo(info.filename, info.date_time)
            nuevo.compress_type = info.compress_type
            nuevo.external_attr = info.external_attr
            nuevo.create_system = info.create_system
            zout.writestr(nuevo, datos)
    return salida.getvalue()


def particionar(lineas_debe: list[Linea], max_debes: int = 500) -> list[list[Linea]]:
    """Parte una lista de líneas DEBE en bloques de `max_debes` (cada asiento lleva +1 HABER)."""
    return [lineas_debe[i:i + max_debes] for i in range(0, len(lineas_debe), max_debes)]


def fin_de_mes(anio: int, mes: int) -> dt.date:
    siguiente = dt.date(anio + (mes == 12), (mes % 12) + 1, 1)
    return siguiente - dt.timedelta(days=1)
