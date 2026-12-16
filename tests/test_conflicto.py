"""Un movimiento del banco ya tomado por otra sede: qué ve y qué puede hacer cada rol."""
import datetime as dt
import re

from sqlalchemy import select

from app import models as m
from app.security import hash_password
from tests import datos
from tests.conftest import Cliente

D = dt.datetime


def preparar(admin, db):
    """CBBA (F-1001) y LPZ (F-2001) cobraron el mismo monto casi a la vez; hay un solo abono en el banco."""
    lpz = db.scalar(select(m.Sede).where(m.Sede.codigo == "LPZ"))
    db.add(m.Usuario(email="lp@t.com", nombre="Carlos", pass_hash=hash_password("clave-lp-123456"), rol="CONTADOR", sede_id=lpz.id))
    db.commit()
    admin.subir(datos.siu(filas=[(1001, D(2026, 12, 1, 9, 0, 0), 500.0, "ANA PEREZ", "QR", "Válido")]))
    admin.subir(datos.siu(sede="LA PAZ", filas=[(2001, D(2026, 12, 1, 9, 0, 4), 500.0, "LUIS GOMEZ", "QR", "Válido")]))
    admin.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 1), "QR DE ANA", 500.0, "999", None), (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "9", None)]))
    db.expire_all()
    fa = db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1001"))
    fb = db.scalar(select(m.Factura).where(m.Factura.nro_factura == "2001"))
    return fa, fb, Cliente().login("lp@t.com", "clave-lp-123456")


def test_la_sede_no_ve_datos_de_la_otra_ni_puede_confirmar(admin, db):
    fa, fb, lp = preparar(admin, db)
    assert fa.mov_id and not fb.mov_id                      # el abono lo tomó la factura más cercana (CBBA)
    det = lp.c.get(f"/revisar/{fb.id}/detalle").text
    assert "ya asignado a otra sede" in det
    assert "CBBA" not in det and "F-1001" not in det
    assert "Quitárselo" not in det and "Movimiento usado por otra sede" in det
    r = lp.post(f"/api/facturas/{fb.id}/confirmar", {"mov_id": fa.mov_id})
    assert r.status_code == 422 and "otra sede" in r.json()["error"] and "F-1001" not in r.json()["error"]
    assert lp.post(f"/api/facturas/{fb.id}/reasignar", {"mov_id": fa.mov_id}).status_code == 403
    # sí puede avisar al nacional pasando la factura a seguimiento con el motivo de conflicto
    r = lp.post(f"/api/facturas/{fb.id}/excluir", {"nota": "El abono es nuestro: pago de La Paz", "motivo": "CONFLICTO_OTRA_SEDE", "dias": 1})
    assert r.status_code == 200
    assert "Movimiento usado por otra sede" in admin.c.get("/seguimiento").text          # el nacional lo ve


def test_el_nacional_ve_quien_lo_tiene_y_puede_reasignar(admin, db):
    fa, fb, lp = preparar(admin, db)
    mid = fa.mov_id
    det = admin.c.get(f"/revisar/{fb.id}/detalle").text
    assert "ya asignado a CBBA · F-1001" in det and "Quitárselo y asignarlo aquí" in det
    r = admin.post(f"/api/facturas/{fb.id}/reasignar", {"mov_id": mid, "nota": "Pago de La Paz según comprobante"})
    assert r.status_code == 200, r.text
    db.expire_all()
    fa2, fb2 = db.get(m.Factura, fa.id), db.get(m.Factura, fb.id)
    assert fb2.estado == "MANUAL" and fb2.mov_id == mid and fb2.nota.startswith("Pago de La Paz")
    assert fa2.mov_id is None and fa2.estado == "SIN_MATCH"                 # CBBA vuelve al cruce sin ese movimiento
    ev = db.scalar(select(m.Evento).where(m.Evento.accion == "REASIGNAR"))
    assert ev and ev.detalle["desde"] == "CBBA · F-1001"


def test_no_se_reasigna_lo_enviado_a_sap(admin, db):
    fa, fb, lp = preparar(admin, db)
    mid = fa.mov_id
    assert admin.post("/api/asientos", {"tipo": "QR", "sede_id": fa.sede_id, "periodo": "2026-12"}).status_code == 200
    r = admin.post(f"/api/facturas/{fb.id}/reasignar", {"mov_id": mid})
    assert r.status_code == 422 and "SAP" in r.json()["error"]
    db.expire_all()
    assert db.get(m.Factura, fa.id).mov_id is not None
    assert "ya en SAP" in admin.c.get(f"/revisar/{fb.id}/detalle").text
