"""Seguimiento de facturas sacadas del cruce, deshacer decisiones, vista de sede y datos completos del banco."""
import datetime as dt

from sqlalchemy import select

from app import models as m
from quickvalle_core import engine as E
from tests import datos

D = dt.datetime


def preparar(admin):
    admin.subir(datos.siu(filas=[
        (1001, D(2026, 12, 1, 9, 0, 5), 100.0, "ANA PEREZ", "QR", "Válido"),
        (1002, D(2026, 12, 1, 10, 0, 0), 250.5, "LUIS GOMEZ", "QR", "Válido")]))
    admin.subir(datos.bcp([(D(2026, 12, 1, 9, 0, 3), "QR DE ANA", 100.0, "555", None),
                           (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "901", None)]))


def fact(db, nro):
    db.expire_all()
    return db.scalar(select(m.Factura).where(m.Factura.nro_factura == nro))


def test_cinco_sedes_precargadas(db):
    nombres = {s.nombre for s in db.scalars(select(m.Sede))}
    assert nombres == {"Cochabamba", "La Paz", "Santa Cruz", "Sucre", "Trinidad"}
    lpz = db.scalar(select(m.Sede).where(m.Sede.codigo == "LPZ"))
    assert lpz.config["ciudades"] == ["LA PAZ"] and "cuenta_qr" not in lpz.config     # sin cuentas inventadas


def test_excluir_abre_seguimiento_con_motivo_y_plazo(admin, db):
    preparar(admin)
    f = fact(db, "1002")
    assert f.estado == "SIN_MATCH"
    r = admin.post(f"/api/facturas/{f.id}/excluir", {"nota": "x", "motivo": "CONTACTAR_ESTUDIANTE"})
    assert r.status_code == 422                                              # la nota es obligatoria
    r = admin.post(f"/api/facturas/{f.id}/excluir", {"nota": "Se llamó al estudiante, dice que pagó en otro banco",
                                                    "motivo": "CONTACTAR_ESTUDIANTE", "dias": 5})
    assert r.status_code == 200, r.text
    db.expire_all()
    s = db.scalar(select(m.Seguimiento))
    assert s.estado == "ABIERTO" and s.motivo == "CONTACTAR_ESTUDIANTE" and s.vence == dt.date.today() + dt.timedelta(days=5)
    assert fact(db, "1002").estado == "EXCLUIDO" and len(s.bitacora) == 1
    page = admin.c.get("/seguimiento").text
    assert "F-1002" in page and "Contactar al estudiante" in page and "Vence en 5 días" in page
    assert "1 facturas en seguimiento" in admin.c.get("/panel").text                # aparece en «Qué hacer ahora»
    assert admin.post(f"/api/facturas/{f.id}/excluir", {"nota": "otra vez", "motivo": "OTRO"}).status_code == 422


def test_seguimiento_nota_vencido_y_resolver(admin, db):
    preparar(admin)
    f = fact(db, "1002")
    admin.post(f"/api/facturas/{f.id}/excluir", {"nota": "Hay que llamar al estudiante", "motivo": "CONTACTAR_ESTUDIANTE", "dias": 0})
    s = db.scalar(select(m.Seguimiento))
    s.vence = dt.date.today() - dt.timedelta(days=2)
    db.commit()
    assert "Vencido hace 2 días" in admin.c.get("/seguimiento").text
    r = admin.post(f"/api/seguimiento/{s.id}/nota", {"texto": "Llamé, no contesta"})
    assert r.status_code == 200
    r = admin.post(f"/api/seguimiento/{s.id}/resolver", {"resolucion": "OTRO", "nota": "x"})
    assert r.status_code == 422
    r = admin.post(f"/api/seguimiento/{s.id}/resolver", {"resolucion": "COBRADO_OTRO_MEDIO", "nota": "Pagó en caja con efectivo"})
    assert r.status_code == 200
    db.expire_all()
    s = db.get(m.Seguimiento, s.id)
    assert s.estado == "RESUELTO" and s.resolucion == "COBRADO_OTRO_MEDIO" and len(s.bitacora) == 3
    assert "F-1002" not in admin.c.get("/seguimiento").text and "F-1002" in admin.c.get("/seguimiento?ver=resueltos").text


def test_pago_encontrado_devuelve_la_factura_al_cruce(admin, db):
    preparar(admin)
    f = fact(db, "1002")
    admin.post(f"/api/facturas/{f.id}/excluir", {"nota": "A la espera del estudiante", "motivo": "CONTACTAR_ESTUDIANTE"})
    s = db.scalar(select(m.Seguimiento))
    admin.subir(datos.bcp([(D(2026, 12, 1, 10, 0, 2), "QR DE LUIS", 250.5, "777", None)], "BCP2.xlsx"))     # el pago aparece
    assert admin.post(f"/api/seguimiento/{s.id}/resolver", {"resolucion": "PAGO_ENCONTRADO", "nota": "Apareció el abono"}).status_code == 200
    assert fact(db, "1002").estado == "SEGURO"


def test_anulada_en_siu_cierra_el_seguimiento_sola(admin, db):
    preparar(admin)
    f = fact(db, "1002")
    admin.post(f"/api/facturas/{f.id}/excluir", {"nota": "Se anulará la factura", "motivo": "ANULAR_FACTURA"})
    r = admin.subir(datos.siu(filas=[(1002, D(2026, 12, 1, 10, 0, 0), 250.5, "LUIS GOMEZ", "QR", "Anulado")]))[0]
    assert r["ok"] and "quedó anulada" in r["html"]
    db.expire_all()
    s = db.scalar(select(m.Seguimiento))
    assert s.estado == "RESUELTO" and s.resolucion == "FACTURA_ANULADA" and fact(db, "1002").estado == "ANULADA"


def test_deshacer_confirmacion_manual(admin, db):
    admin.subir(datos.siu(filas=[(1002, D(2026, 12, 1, 10, 0, 0), 250.5, "LUIS GOMEZ", "QR", "Válido")]))
    admin.subir(datos.bcp([(D(2026, 12, 1, 10, 1, 0), "QR DE LUIS", 250.5, "777", None), (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "9", None)]))
    f = fact(db, "1002")
    assert f.estado == "REVISAR"
    admin.post(f"/api/facturas/{f.id}/confirmar", {"mov_id": f.mov_propuesto_id})
    assert fact(db, "1002").estado == "MANUAL"
    assert "Decididas a mano" in admin.c.get("/revisar?tab=decididas").text
    det = admin.c.get(f"/revisar/{f.id}/detalle").text
    assert "Confirmada a mano" in det and "Deshacer confirmación" in det
    assert admin.post(f"/api/facturas/{f.id}/reabrir").status_code == 200
    assert fact(db, "1002").estado == "REVISAR"                                # vuelve a quedar como propuesta
    assert fact(db, "1002").mov_id is None


def test_vista_de_sede_es_solo_lectura(admin, db):
    preparar(admin)
    sede = db.scalar(select(m.Sede).where(m.Sede.codigo == "CBBA"))
    assert admin.c.get(f"/vista/{sede.id}", follow_redirects=False).status_code == 303
    pag = admin.c.get("/panel").text
    assert "Encargado de ingresos · Cochabamba" in pag and "solo lectura" in pag and "Sedes y accesos" not in pag
    assert admin.c.get("/admin/sedes").status_code == 403                      # ve lo que ve el encargado: sin administración
    f = fact(db, "1002")
    assert admin.post(f"/api/facturas/{f.id}/excluir", {"nota": "intento desde la vista", "motivo": "OTRO"}).status_code == 403
    assert fact(db, "1002").estado == "SIN_MATCH"
    assert admin.c.get("/vista/salir", follow_redirects=False).status_code == 303
    assert admin.c.get("/admin/sedes").status_code == 200


def test_datos_completos_del_banco_y_relleno_de_los_ya_cargados(admin, db):
    admin.subir(datos.siu(filas=[(1, D(2026, 12, 1, 10, 0, 0), 250.5, "LUIS GOMEZ", "QR", "Válido")]))
    admin.subir(datos.bcp([(D(2026, 12, 1, 10, 1, 0), "QR DE LUIS", 250.5, "777", "LA PAZ"), (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "9", None)]))
    mv = db.scalar(select(m.Movimiento).where(m.Movimiento.nro_oper == "777"))
    assert mv.extra["usuario"] == "X" and mv.extra["tipo"] == "2401" and mv.extra["sucursal"] == "1" and mv.extra["ciudad_txt"] == "LA PAZ"
    f = fact(db, "1")
    det = admin.c.get(f"/revisar/{f.id}/detalle").text
    assert "Usuario" in det and "Suc. / Age." in det and "Saldo" in det and "Cd. confirmación" in det
    mv.extra = None                                              # simula un movimiento cargado antes de guardar el detalle
    db.commit()
    r = admin.subir(datos.bcp([(D(2026, 12, 1, 10, 1, 0), "QR DE LUIS", 250.5, "777", "LA PAZ"), (D(2026, 12, 16, 23, 0, 0), "QR X", 11.0, "9", None)]))[0]
    db.expire_all()
    assert r["ok"] and db.scalar(select(m.Movimiento).where(m.Movimiento.nro_oper == "777")).extra["usuario"] == "X"


def test_duraciones_legibles():
    assert [E.humaniza(s) for s in (45, 143, 960, 7500, 90000, 618282, 172800)] == [
        "45 s", "2 min 23 s", "16 min", "2 h 5 min", "1 día 1 h", "7 días 3 h", "2 días"]
    from app.ui import delta
    assert delta(-5) == "−5 s" and delta(960) == "+16 min" and delta(618282) == "+7 días 3 h" and delta(0) == "0 s"


def test_carga_devuelve_a_donde_ir(admin, db):
    admin.subir(datos.siu(filas=[(1, D(2026, 12, 1, 10, 0, 0), 250.5, "LUIS GOMEZ", "QR", "Válido")]))
    r = admin.c.post("/api/cargar", files=[("archivos", datos.bcp([(D(2026, 12, 1, 10, 1, 0), "QR", 250.5, "7", None),
                                                                 (D(2026, 12, 16, 23, 0, 0), "QR", 3.0, "9", None)]))],
                     headers={"X-CSRF-Token": admin.csrf}).json()
    assert r["siguiente"]["revisar"] == 1 and r["siguiente"]["url"] == "/revisar?tab=revisar" and r["siguiente"]["hay_que_revisar"]
