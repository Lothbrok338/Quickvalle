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


def test_la_otra_sede_ve_quien_lo_tiene_y_coordina(admin, db):
    fa, fb, lp = preparar(admin, db)
    cb = db.scalar(select(m.Sede).where(m.Sede.codigo == "CBBA"))
    db.add(m.Usuario(email="cb@t.com", nombre="Gabriel", pass_hash=hash_password("clave-cb-123456"), rol="CONTADOR", sede_id=cb.id))
    db.commit()
    assert fa.mov_id and not fb.mov_id                      # el abono lo tomó la factura más cercana (CBBA)
    det = lp.c.get(f"/revisar/{fb.id}/detalle").text
    assert "ya asignado a Cochabamba · F-1001" in det
    assert "Coordina la corrección con" in det and "cb@t.com" in det
    assert "Quitárselo" not in det
    r = lp.post(f"/api/facturas/{fb.id}/confirmar", {"mov_id": fa.mov_id})
    assert r.status_code == 422 and "F-1001" in r.json()["error"] and "cb@t.com" in r.json()["error"]
    assert lp.post(f"/api/facturas/{fb.id}/reasignar", {"mov_id": fa.mov_id}).status_code == 403
    # la sede que lo tiene NO puede ser forzada por la otra: no puede liberar facturas ajenas
    assert lp.post(f"/api/facturas/{fa.id}/liberar", {}).status_code == 404


def test_la_sede_duena_libera_y_la_otra_lo_toma_sin_el_nacional(admin, db):
    fa, fb, lp = preparar(admin, db)
    cb = db.scalar(select(m.Sede).where(m.Sede.codigo == "CBBA"))
    db.add(m.Usuario(email="cb@t.com", nombre="Gabriel", pass_hash=hash_password("clave-cb-123456"), rol="CONTADOR", sede_id=cb.id))
    db.commit()
    cbc = Cliente().login("cb@t.com", "clave-cb-123456")
    mid = fa.mov_id
    r = cbc.post(f"/api/facturas/{fa.id}/liberar", {})
    assert r.status_code == 200, r.text
    db.expire_all()
    fa2 = db.get(m.Factura, fa.id)
    assert fa2.mov_id is None and mid in (fa2.mov_rechazados or [])
    # no se lo vuelve a proponer solo, ni siquiera tras reevaluar todo
    from app.services import reconcile
    reconcile.ejecutar(db); db.commit(); db.expire_all()
    assert db.get(m.Factura, fa.id).mov_id is None
    assert db.get(m.Factura, fb.id).mov_id == mid or db.get(m.Factura, fb.id).estado in ("SEGURO", "PROBABLE", "REVISAR")
    # y la otra sede ya puede confirmarlo a mano
    assert lp.post(f"/api/facturas/{fb.id}/confirmar", {"mov_id": mid}).status_code in (200, 422)
    db.expire_all()
    assert db.get(m.Factura, fb.id).mov_id == mid
    # el seguro enviado a SAP no se libera
    assert cbc.post(f"/api/facturas/{fb.id}/liberar", {}).status_code == 404


def test_el_nacional_ve_quien_lo_tiene_y_puede_reasignar(admin, db):
    fa, fb, lp = preparar(admin, db)
    mid = fa.mov_id
    det = admin.c.get(f"/revisar/{fb.id}/detalle").text
    assert "ya asignado a Cochabamba · F-1001" in det and "Quitárselo y asignarlo aquí" in det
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


def test_encargado_reclama_tarjetas_para_su_sede(admin, db):
    lpz = db.scalar(select(m.Sede).where(m.Sede.codigo == "LPZ"))
    sc = db.scalar(select(m.Sede).where(m.Sede.codigo == "SCZ"))
    db.add_all([m.Usuario(email="lp@t.com", nombre="Carlos", pass_hash=hash_password("clave-lp-123456"), rol="CONTADOR", sede_id=lpz.id),
                m.Usuario(email="sc@t.com", nombre="Nataly", pass_hash=hash_password("clave-sc-123456"), rol="CONTADOR", sede_id=sc.id)])
    t1 = m.AtcTrx(comprobante="A1", autorizacion="1", fecha_hora=D(2026, 12, 2, 12, 0), importe_cent=10000, comision_cent=120,
                  neto_cent=9880, huella="h-a1")
    t2 = m.AtcTrx(comprobante="A2", autorizacion="2", fecha_hora=D(2026, 12, 2, 13, 0), importe_cent=20000, comision_cent=240,
                  neto_cent=19760, huella="h-a2")
    db.add_all([t1, t2]); db.commit()
    lp, sz = Cliente().login("lp@t.com", "clave-lp-123456"), Cliente().login("sc@t.com", "clave-sc-123456")
    assert "Es de mi sede" in lp.c.get("/tarjetas?per=2026-12").text
    assert lp.post(f"/api/atc/{t1.id}/sede", {"sede_id": lpz.id}).status_code == 200
    assert lp.post(f"/api/atc/{t2.id}/sede", {"sede_id": sc.id}).status_code == 403            # solo a su propia sede
    db.expire_all(); assert db.get(m.AtcTrx, t1.id).sede_id == lpz.id
    r = sz.post(f"/api/atc/{t1.id}/sede", {"sede_id": sc.id})                                  # ya es de La Paz
    assert r.status_code == 422 and "La Paz" in r.json()["error"] and "lp@t.com" in r.json()["error"]
    assert sz.post(f"/api/atc/{t1.id}/sede", {"sede_id": None}).status_code == 422            # tampoco la puede soltar
    assert lp.post(f"/api/atc/{t1.id}/sede", {"sede_id": None}).status_code == 200            # la dueña sí
    db.expire_all(); assert db.get(m.AtcTrx, t1.id).sede_id is None
