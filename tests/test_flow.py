"""Flujo completo contra la API: pendientes que esperan al banco, decisiones manuales, SAP, permisos."""
import datetime as dt
import io
import re
import zipfile

import openpyxl
from sqlalchemy import func, select

from app import models as m
from app.security import hash_password
from tests import datos
from tests.conftest import Cliente

D = dt.datetime


def estados(db):
    db.expire_all()
    return {f.nro_factura: f.estado for f in db.scalars(select(m.Factura))}


def siu_basico():
    return datos.siu(filas=[
        (1001, D(2026, 12, 1, 9, 0, 5), 100.0, "ANA PEREZ", "QR", "Válido"),
        (1002, D(2026, 12, 1, 10, 0, 0), 250.5, "LUIS GOMEZ", "QR", "Válido"),
        (1003, D(2026, 12, 16, 10, 0, 0), 300.0, "MARIA RIOS", "QR", "Válido"),   # día que el BCP aún no cubre
        (1004, D(2026, 12, 2, 8, 0, 0), 800.0, "JOSE LUNA", "Tarjeta D/C", "Válido"),
        (1005, D(2026, 12, 2, 9, 0, 0), 90.0, "ELSA RUIZ", "QR", "Anulado"),
    ])


def test_pendientes_esperan_al_banco_y_se_resuelven_solos(admin, db):
    r = admin.subir(siu_basico())
    assert r[0]["ok"], r
    assert estados(db) == {"1001": "PENDIENTE_BANCO", "1002": "PENDIENTE_BANCO", "1003": "PENDIENTE_BANCO",
                           "1004": "NO_QR", "1005": "ANULADA"}
    # BCP del 1 al 15: cubre 1001 y 1002 (1002 sin abono = sin match real); 1003 (16/12) sigue pendiente
    r = admin.subir(datos.bcp([
        (D(2026, 12, 1, 9, 0, 3), "QR DE ANA", 100.0, "555", None),
        (D(2026, 12, 15, 23, 0, 0), "QR DE OTRO", 10.0, "556", None),
    ]))
    assert r[0]["ok"], r
    assert estados(db)["1001"] == "SEGURO"
    assert estados(db)["1002"] == "SIN_MATCH"        # el banco ya cubre su fecha y no hay abono
    assert estados(db)["1003"] == "PENDIENTE_BANCO"  # el banco aún no llega al 16/12
    # llega el BCP del 16/12: la pendiente se concilia SOLA
    r = admin.subir(datos.bcp([(D(2026, 12, 16, 10, 0, 2), "QR DE MARIA", 300.0, "900", None),
                               (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "901", None)], "BCP2.xlsx"))
    assert r[0]["ok"], r
    db.expire_all()
    f3 = db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1003"))
    assert f3.estado == "SEGURO" and f3.mov.nro_oper == "900"


def test_resubir_es_idempotente(admin, db):
    admin.subir(siu_basico())
    r = admin.subir(siu_basico())[0]
    assert r["ok"] and "0 nuevas" in r["html"]
    b = datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR DE ANA", 100.0, "555", None)])
    admin.subir(b)
    r = admin.subir(b)[0]
    assert "0 movimientos nuevos" in r["html"]
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(m.Movimiento)) == 1
    assert db.scalar(select(func.count()).select_from(m.Factura)) == 5


def test_confirmar_excluir_y_reabrir(admin, db):
    admin.subir(siu_basico())
    admin.subir(datos.bcp([(D(2026, 12, 1, 10, 1, 0), "QR DE LUIS", 250.5, "777", None),
                           (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "901", None)]))
    db.expire_all()
    f = db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1002"))
    assert f.estado == "REVISAR" and f.mov_propuesto_id and not f.mov_id
    r = admin.post(f"/api/facturas/{f.id}/confirmar", {"mov_id": f.mov_propuesto_id})
    assert r.status_code == 200
    db.expire_all()
    assert db.get(m.Factura, f.id).estado == "MANUAL"
    assert admin.post(f"/api/facturas/{f.id}/reabrir").status_code == 200
    assert admin.post(f"/api/facturas/{f.id}/excluir", {"nota": "x"}).status_code == 422
    assert admin.post(f"/api/facturas/{f.id}/excluir", {"nota": "Pago por otro banco"}).status_code == 200
    db.expire_all()
    assert db.get(m.Factura, f.id).estado == "EXCLUIDO"


def test_un_movimiento_no_se_asigna_dos_veces(admin, db):
    admin.subir(datos.siu(filas=[
        (1, D(2026, 12, 1, 9, 0, 0), 100.0, "A", "QR", "Válido"), (2, D(2026, 12, 1, 9, 0, 1), 100.0, "B", "QR", "Válido")]))
    admin.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 0), "QR", 100.0, "1", None), (D(2026, 12, 2, 1, 0, 0), "QR", 5.0, "9", None)]))
    db.expire_all()
    fs = list(db.scalars(select(m.Factura)))
    asignadas = [f for f in fs if f.mov_id]
    assert len(asignadas) == 1
    otra = next(f for f in fs if not f.mov_id)
    r = admin.post(f"/api/facturas/{otra.id}/confirmar", {"mov_id": asignadas[0].mov_id})
    assert r.status_code == 422 and "ya está asignado" in r.json()["error"]


def test_asiento_qr_copia_la_plantilla_sin_tocarla(admin, db):
    admin.subir(siu_basico())
    admin.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR DE ANA", 100.0, "555", None), (D(2026, 12, 16, 23, 0, 0), "QR", 3.0, "9", None)]))
    r = admin.post("/api/asientos", {"tipo": "QR", "sede_id": 1, "periodo": "2026-12"})
    assert r.status_code == 200, r.text
    a = db.scalar(select(m.Asiento))
    plantilla = db.scalar(select(m.Plantilla)).contenido
    zo, zn = zipfile.ZipFile(io.BytesIO(plantilla)), zipfile.ZipFile(io.BytesIO(a.contenido))
    assert {n for n in zo.namelist() if zo.read(n) != zn.read(n)} == {
        "xl/worksheets/sheet1.xml", "xl/sharedStrings.xml", "xl/styles.xml"}
    ws = openpyxl.load_workbook(io.BytesIO(a.contenido))["03"]
    assert ws["B16"].value == "BO01" and ws["C16"].value == 110103042 and ws["E16"].value == 100.0
    assert ws["R16"].value == 555 and ws["D16"].value == "F-1001 ANA PEREZ"
    assert ws["C17"].value == 110101001 and ws["F17"].value == 100.0 and ws["R17"].value == "SFC151"
    assert ws["D10"].value == D(2026, 12, 31)
    assert db.scalar(select(m.Plantilla)).contenido == plantilla          # la plantilla guardada no cambió
    assert admin.post("/api/asientos", {"tipo": "QR", "sede_id": 1, "periodo": "2026-12"}).status_code == 422
    db.expire_all()
    assert db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1001")).asiento_id == a.id


def test_factura_enviada_a_sap_no_se_puede_cambiar(admin, db):
    admin.subir(siu_basico())
    admin.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR", 100.0, "555", None), (D(2026, 12, 16, 23, 0, 0), "QR", 3.0, "9", None)]))
    admin.post("/api/asientos", {"tipo": "QR", "sede_id": 1, "periodo": "2026-12"})
    f = db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1001"))
    assert admin.post(f"/api/facturas/{f.id}/reabrir").status_code == 422
    nuevo = datos.siu(filas=[(1001, D(2026, 12, 1, 9, 0, 5), 999.0, "ANA PEREZ", "QR", "Válido")])
    r = admin.subir(nuevo)[0]
    assert "ya está en un asiento SAP" in r["html"]
    db.expire_all()
    assert db.get(m.Factura, f.id).estado == "SEGURO" and db.get(m.Factura, f.id).monto_cent == 10000


def test_cambio_en_siu_reinicia_la_conciliacion(admin, db):
    admin.subir(siu_basico())
    admin.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR", 100.0, "555", None), (D(2026, 12, 16, 23, 0, 0), "QR", 3.0, "9", None)]))
    assert estados(db)["1001"] == "SEGURO"
    admin.subir(datos.siu(filas=[(1001, D(2026, 12, 1, 9, 0, 5), 100.0, "ANA PEREZ", "QR", "Anulado")]))
    assert estados(db)["1001"] == "ANULADA"
    db.expire_all()
    assert db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1001")).mov_id is None


def test_atc_clasifica_por_siu_y_concilia_con_bnb(admin, db):
    admin.subir(siu_basico())
    admin.subir(datos.atc([(D(2026, 12, 2, 12, 0, 0), 800.0, 9.6, "111"), (D(2026, 12, 2, 13, 0, 0), 500.0, 6.0, "222")]))
    db.expire_all()
    trx = {t.comprobante: t for t in db.scalars(select(m.AtcTrx))}
    assert trx["111"].sede_id == 1 and trx["111"].clasif == "AUTO"      # coincide con el SIU de Cochabamba (1004)
    assert trx["222"].sede_id is None                                    # es de otra sede (aún sin SIU)
    admin.subir(datos.bnb([(D(2026, 12, 3, 8, 0, 0), 1284.4, "3P0001")]))   # neto exacto de las dos transacciones
    r = admin.post("/api/asientos", {"tipo": "ATC", "periodo": "2026-12"})
    assert r.status_code == 422 and "100% clasificadas" in r.json()["error"]
    s2 = m.Sede(codigo="LPZ", nombre="La Paz", siu_nombre="LA PAZ", caja="SFC999",
                config={"asig_atc": "UNI-LPZ", "glosa_caja": "x", "asig_caja": "x"})
    db.add(s2)
    db.commit()
    assert admin.post(f"/api/atc/{trx['222'].id}/sede", {"sede_id": s2.id}).status_code == 200
    r = admin.post("/api/asientos", {"tipo": "ATC", "periodo": "2026-12"})
    assert r.status_code == 200, r.text
    a = db.scalar(select(m.Asiento).where(m.Asiento.tipo == "ATC"))
    ws = openpyxl.load_workbook(io.BytesIO(a.contenido))["03"]
    filas = [[ws.cell(r_, c).value for c in (3, 4, 5, 6, 18)] for r_ in range(16, 16 + a.posiciones)]
    assert filas[0][0] == 110103012 and filas[0][2] == 1284.4 and filas[0][4] == "3P0001"
    assert filas[1][0] == 110201008 and filas[1][2] == 15.6
    assert {(f[0], f[3], f[4]) for f in filas[2:]} == {(210103002, 800.0, "UNI-CBBA"), (210103002, 500.0, "UNI-LPZ")}
    assert a.total_debe_cent == a.total_haber_cent == 130000


def test_permisos_por_sede_y_solo_lectura(admin, db):
    admin.subir(siu_basico())
    s2 = m.Sede(codigo="LPZ", nombre="La Paz", siu_nombre="LA PAZ", caja="SFC999")
    db.add(s2)
    db.flush()
    db.add_all([m.Usuario(email="lpz@t.com", nombre="Contador LP", pass_hash=hash_password("clave-lpz-1234"), rol="CONTADOR", sede_id=s2.id),
                m.Usuario(email="lec@t.com", nombre="Lector", pass_hash=hash_password("clave-lec-1234"), rol="LECTOR", sede_id=1)])
    db.commit()
    lp = Cliente().login("lpz@t.com", "clave-lpz-1234")
    f = db.scalar(select(m.Factura))
    assert lp.c.get(f"/revisar/{f.id}/detalle").status_code == 404
    assert "F-1001" not in lp.c.get("/conciliacion").text
    assert lp.c.get("/admin/sedes").status_code == 403
    r = lp.subir(siu_basico())[0]
    assert not r["ok"] and "otra sede" in r["error"]
    r = lp.subir(datos.bnb([(D(2026, 12, 3, 8, 0, 0), 100.0, "3P0001")]))[0]
    assert not r["ok"] and "administrador nacional" in r["error"]       # el BNB lo carga solo el nacional
    r = lp.subir(datos.atc([(D(2026, 12, 2, 12, 0, 0), 800.0, 9.6, "111")]))[0]
    assert not r["ok"] and "administrador nacional" in r["error"]       # el ATC también
    assert lp.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR", 100.0, "555", None)]))[0]["ok"]   # el BCP es común
    lec = Cliente().login("lec@t.com", "clave-lec-1234")
    assert lec.post(f"/api/facturas/{f.id}/excluir", {"nota": "intento de escritura"}).status_code == 403
    assert lec.c.post("/api/cargar", files=[("archivos", ("x.xlsx", b"x"))], headers={"X-CSRF-Token": lec.csrf}).status_code == 403


def test_csrf_y_sesion(admin, db):
    assert admin.c.post("/api/asientos", json={"tipo": "QR"}).status_code == 403
    anon = Cliente()
    assert anon.c.get("/panel", follow_redirects=False).status_code == 303
    r = anon.c.get("/login")
    tok = re.search(r'name="csrf" value="([^"]+)"', r.text).group(1)
    assert anon.c.post("/login", data={"email": "admin@test.com", "password": "mal", "csrf": tok}).status_code == 401


def test_archivo_no_reconocido(admin):
    wb = openpyxl.Workbook()
    wb.active.append(["a", "b"])
    b = io.BytesIO()
    wb.save(b)
    r = admin.subir(("raro.xlsx", b.getvalue()))[0]
    assert not r["ok"] and "No reconozco" in r["error"]
    r = admin.subir(("roto.xlsx", b"esto no es un excel"))[0]
    assert not r["ok"]


def test_paginas_cargan(admin, db):
    admin.subir(siu_basico())
    for u in ["/panel", "/cargar", "/revisar", "/revisar?tab=pendientes", "/conciliacion", "/tarjetas", "/asientos",
              "/admin/sedes", "/admin/usuarios", "/admin/plantilla", "/admin/parametros", "/admin/auditoria", "/salud"]:
        assert admin.c.get(u).status_code == 200, u
    r = admin.c.get("/exportar/conciliacion.xlsx")
    assert r.status_code == 200 and openpyxl.load_workbook(io.BytesIO(r.content)).active["B2"].value
