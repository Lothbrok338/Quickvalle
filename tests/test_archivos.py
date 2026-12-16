"""Archivos cargados: eliminar, reemplazar, bloqueo por SAP, permisos y usuarios iniciales."""
import datetime as dt
import json

from sqlalchemy import func, select

from app import models as m
from app.security import hash_password
from app.services import seed
from tests import datos
from tests.conftest import Cliente

D = dt.datetime


def contar(db, modelo, *cond):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(modelo).where(*cond))


def cargar_base(admin):
    admin.subir(datos.siu(filas=[(1001, D(2026, 12, 1, 9, 0, 5), 100.0, "ANA PEREZ", "QR", "Válido"),
                                 (1002, D(2026, 12, 1, 10, 0, 0), 250.5, "LUIS GOMEZ", "QR", "Válido")]))
    admin.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR DE ANA", 100.0, "555", None),
                           (D(2026, 12, 1, 10, 0, 2), "QR DE LUIS", 250.5, "777", None),
                           (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "901", None)]))


def archivo(db, tipo):
    db.expire_all()
    return db.scalar(select(m.Archivo).where(m.Archivo.tipo == tipo, m.Archivo.estado == "ACTIVO").order_by(m.Archivo.id.desc()))


def test_eliminar_el_banco_devuelve_las_facturas_a_pendiente(admin, db):
    cargar_base(admin)
    a = archivo(db, "BCP")
    imp = admin.c.get(f"/api/archivos/{a.id}/impacto").json()["impacto"]
    assert imp["elimina"] == 3 and imp["reinician"] == 2 and not imp["bloqueado"]
    assert admin.post(f"/api/archivos/{a.id}/eliminar").status_code == 200
    assert contar(db, m.Movimiento) == 0
    assert {f.estado for f in db.scalars(select(m.Factura))} == {"PENDIENTE_BANCO"}
    assert db.scalar(select(m.Factura)).mov_id is None
    assert db.get(m.Archivo, a.id).estado == "ELIMINADO"
    assert admin.post(f"/api/archivos/{a.id}/eliminar").status_code == 422            # ya no existe como activo
    admin.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR DE ANA", 100.0, "555", None), (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "901", None)], "otra.xlsx"))
    assert db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1001")).estado == "SEGURO"      # se puede volver a cargar


def test_no_se_elimina_lo_enviado_a_sap(admin, db):
    cargar_base(admin)
    assert admin.post("/api/asientos", {"tipo": "QR", "sede_id": 1, "periodo": "2026-12"}).status_code == 200
    a = archivo(db, "BCP")
    imp = admin.c.get(f"/api/archivos/{a.id}/impacto").json()["impacto"]
    assert imp["bloqueado"] and "SAP" in imp["motivo"]
    r = admin.post(f"/api/archivos/{a.id}/eliminar")
    assert r.status_code == 422 and "SAP" in r.json()["error"]
    assert contar(db, m.Movimiento) == 3                                              # nada cambió
    s = archivo(db, "SIU")
    assert admin.post(f"/api/archivos/{s.id}/eliminar").status_code == 422


def test_eliminar_siu_borra_facturas_y_sus_seguimientos(admin, db):
    cargar_base(admin)
    f = db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1001"))
    f2 = db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1002"))
    admin.post(f"/api/facturas/{f2.id}/excluir", {"nota": "Contactar al estudiante", "motivo": "CONTACTAR_ESTUDIANTE"})
    s = archivo(db, "SIU")
    imp = admin.c.get(f"/api/archivos/{s.id}/impacto").json()["impacto"]
    assert imp["elimina"] == 2 and imp["seguimientos"] == 1 and imp["manuales"] == 1
    assert admin.post(f"/api/archivos/{s.id}/eliminar").status_code == 200
    assert contar(db, m.Factura) == 0 and contar(db, m.Seguimiento) == 0


def test_reemplazar_siu_quita_lo_anterior_y_carga_lo_nuevo(admin, db):
    cargar_base(admin)
    s = archivo(db, "SIU")
    nuevo = datos.siu(filas=[(1001, D(2026, 12, 1, 9, 0, 5), 100.0, "ANA PEREZ", "QR", "Válido"),
                             (1003, D(2026, 12, 1, 11, 0, 0), 80.0, "MARIA RIOS", "QR", "Válido")])      # 1002 ya no está; 1003 es nueva
    r = admin.c.post(f"/api/archivos/{s.id}/reemplazar", files={"archivo": nuevo}, headers={"X-CSRF-Token": admin.csrf})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert {f.nro_factura for f in db.scalars(select(m.Factura))} == {"1001", "1003"}
    assert db.get(m.Archivo, s.id).estado == "REEMPLAZADO"
    assert archivo(db, "SIU").id != s.id
    assert db.scalar(select(m.Factura).where(m.Factura.nro_factura == "1001")).estado in ("SEGURO", "PENDIENTE_BANCO", "REVISAR")


def test_reemplazar_es_todo_o_nada(admin, db):
    cargar_base(admin)
    s = archivo(db, "SIU")
    r = admin.c.post(f"/api/archivos/{s.id}/reemplazar", files={"archivo": datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR", 1.0, "1", None)])},
                     headers={"X-CSRF-Token": admin.csrf})
    assert r.status_code == 422 and "es Extracto BCP" in r.json()["error"]
    r = admin.c.post(f"/api/archivos/{s.id}/reemplazar", files={"archivo": datos.siu(sede="LA PAZ", filas=[(1, D(2026, 12, 1, 9, 0, 0), 5.0, "X", "QR", "Válido")])},
                     headers={"X-CSRF-Token": admin.csrf})
    assert r.status_code == 422 and "sede" in r.json()["error"]
    r = admin.c.post(f"/api/archivos/{s.id}/reemplazar", files={"archivo": ("roto.xlsx", b"no es excel")}, headers={"X-CSRF-Token": admin.csrf})
    assert r.status_code == 422
    assert contar(db, m.Factura) == 2 and db.get(m.Archivo, s.id).estado == "ACTIVO"       # nada se perdió


def test_archivo_incluido_en_una_carga_posterior_no_se_gestiona_aparte(admin, db):
    cargar_base(admin)
    admin.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR DE ANA", 100.0, "555", None), (D(2026, 12, 1, 10, 0, 2), "QR DE LUIS", 250.5, "777", None),
                           (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "901", None), (D(2026, 12, 17, 9, 0, 0), "QR Y", 12.0, "902", None)], "completo.xlsx"))
    html = admin.c.get("/archivos").text
    assert "Incluido en «completo.xlsx»" in html and html.count('data-accion="eliminar"') == 2       # el SIU y el BCP completo


def test_permisos_en_archivos(admin, db):
    cargar_base(admin)
    sede = db.scalar(select(m.Sede).where(m.Sede.codigo == "CBBA"))
    db.add(m.Usuario(email="enc@t.com", nombre="Encargado", pass_hash=hash_password("clave-enc-12345"), rol="CONTADOR", sede_id=sede.id))
    lpz = db.scalar(select(m.Sede).where(m.Sede.codigo == "LPZ"))
    db.add(m.Usuario(email="lp@t.com", nombre="Otro", pass_hash=hash_password("clave-lp-123456"), rol="CONTADOR", sede_id=lpz.id))
    db.commit()
    enc, otro = Cliente().login("enc@t.com", "clave-enc-12345"), Cliente().login("lp@t.com", "clave-lp-123456")
    bcp, siu = archivo(db, "BCP"), archivo(db, "SIU")
    assert enc.post(f"/api/archivos/{bcp.id}/eliminar").status_code in (403, 422)           # el banco es del nacional
    assert contar(db, m.Movimiento) == 3
    assert otro.post(f"/api/archivos/{siu.id}/eliminar").status_code == 404                  # el SIU de otra sede ni lo ve
    assert enc.c.get("/archivos").status_code == 200 and 'data-accion="reemplazar"' in enc.c.get("/archivos").text
    assert enc.post(f"/api/archivos/{siu.id}/eliminar").status_code == 200                   # el suyo sí


def test_usuarios_iniciales(db):
    spec = json.dumps([{"email": "G@u.edu", "nombre": "Gabriel", "rol": "ADMIN", "clave": "temporal-1234"},
                       {"email": "n@u.edu", "nombre": "Nataly", "rol": "CONTADOR", "sede": "LPZ", "clave": "temporal-1234"},
                       {"email": "x@u.edu", "nombre": "Sin sede", "rol": "CONTADOR", "clave": "temporal-1234"},
                       {"email": "c@u.edu", "nombre": "Clave corta", "rol": "ADMIN", "clave": "123"}])
    assert seed.crear_usuarios_iniciales(db, spec) == 2
    assert seed.crear_usuarios_iniciales(db, spec) == 0                                      # idempotente
    db.commit()
    g = db.scalar(select(m.Usuario).where(m.Usuario.email == "g@u.edu"))
    n = db.scalar(select(m.Usuario).where(m.Usuario.email == "n@u.edu"))
    assert g.rol == "ADMIN" and g.sede_id is None and g.debe_cambiar_clave
    assert n.sede.codigo == "LPZ" and n.debe_cambiar_clave
