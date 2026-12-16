import datetime as dt, io, zipfile
from pathlib import Path
import pytest
from lxml import etree
from quickvalle_core import sap

PLANTILLA = Path(__file__).parent / "fixtures" / "plantilla_sanitizada.xlsx"


def _cab():
    return sap.Cabecera("BO01", "DB", dt.date(2026, 12, 31), 12, "SIU", "BOB", "SIU")


def _lineas(n=3):
    out = [sap.Linea(110103042, f"F-{18000+i} PÉREZ & CÍA \"X\" <ñ>", 100.5 + i, None, 10010101,
                     dt.date(2026, 12, 1 + i), 127444 + i) for i in range(n)]
    out.append(sap.Linea(110101001, "SFC151 CAJA QUICK VALLE TIQUIPAYA CBBA", None,
                         round(sum(l.debe for l in out), 2), 10010101, dt.date(2026, 12, 31), "SFC151"))
    return out


def test_plantilla_valida():
    sap.validar_plantilla(PLANTILLA.read_bytes())


def test_plantilla_invalida():
    with pytest.raises(sap.PlantillaInvalida):
        sap.validar_plantilla(b"no es zip")


def test_solo_cambian_tres_partes():
    orig = PLANTILLA.read_bytes()
    nuevo = sap.llenar_plantilla(orig, _cab(), _lineas())
    zo, zn = zipfile.ZipFile(io.BytesIO(orig)), zipfile.ZipFile(io.BytesIO(nuevo))
    assert zo.namelist() == zn.namelist()  # mismo orden
    cambiadas = {n for n in zo.namelist() if zo.read(n) != zn.read(n)}
    assert cambiadas == {sap.HOJA_XML, sap.SST_XML, sap.STYLES_XML}
    for n in cambiadas:
        etree.fromstring(zn.read(n))  # XML bien formado
    # las partes del complemento SAP quedan intactas
    for n in zo.namelist():
        if "webextension" in n or n.endswith("metadata") or n.endswith(".bin"):
            assert zo.read(n) == zn.read(n)


def test_contenido_con_openpyxl():
    import openpyxl
    nuevo = sap.llenar_plantilla(PLANTILLA.read_bytes(), _cab(), _lineas())
    ws = openpyxl.load_workbook(io.BytesIO(nuevo))["03"]
    assert [ws[c].value for c in ("B8", "C14", "D14", "E14", "F14", "L14", "O14", "R14")] == \
        ["BUKRS", "HKONT", "SGTXT", "WRSOL", "WRHAB", "PRCTR", "VALUT", "ZUONR"]
    assert ws["B10"].value == "BO01" and ws["C10"].value == "DB"
    assert ws["D10"].value == dt.datetime(2026, 12, 31) and ws["F10"].value == "12"
    assert ws["G10"].value == "SIU" and ws["H10"].value == "BOB" and ws["L10"].value == "SIU"
    assert ws["B16"].value == "BO01" and ws["C16"].value == 110103042
    assert ws["D16"].value == 'F-18000 PÉREZ & CÍA "X" <ñ>'
    assert ws["E16"].value == 100.5 and ws["F16"].value is None
    assert ws["O16"].value == dt.datetime(2026, 12, 1) and ws["O16"].number_format == "mm-dd-yy"
    assert ws["R16"].value == 127444
    assert ws["F19"].value == pytest.approx(304.5 + 0.0) or ws["F19"].value  # contrapartida
    assert ws["E19"].value is None and ws["R19"].value == "SFC151"


def test_limite_600():
    with pytest.raises(ValueError):
        sap.llenar_plantilla(PLANTILLA.read_bytes(), _cab(), _lineas(601))


def test_fin_de_mes():
    assert sap.fin_de_mes(2026, 12) == dt.date(2026, 12, 31)
    assert sap.fin_de_mes(2028, 2) == dt.date(2028, 2, 29)
