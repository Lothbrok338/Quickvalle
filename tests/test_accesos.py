"""Trazabilidad: quién entra, cuándo, desde dónde; bloqueo por intentos; clave temporal; inactividad."""
import re
import time

from sqlalchemy import select

from app import models as m
from app import security
from app.services import accesos
from tests.conftest import Cliente


def eventos_acceso(db):
    db.expire_all()
    return list(db.scalars(select(m.Acceso).order_by(m.Acceso.id)))


def post_login(c, email, pw):
    tok = re.search(r'name="csrf" value="([^"]+)"', c.c.get("/login").text).group(1)
    return c.c.post("/login", data={"email": email, "password": pw, "csrf": tok}, follow_redirects=False)


def test_ingreso_y_salida_quedan_registrados_con_hora_ip_y_dispositivo(admin, db):
    admin.c.post("/logout", data={"csrf": admin.csrf})
    ev = eventos_acceso(db)
    assert [e.evento for e in ev] == ["LOGIN_OK", "LOGOUT"]
    assert ev[0].email == "admin@test.com" and ev[0].usuario_id and ev[0].ip == "testclient"
    assert "Chrome" in ev[0].agente and accesos.dispositivo(ev[0].agente) == "Chrome · Windows"
    assert ev[0].ts is not None


def test_intentos_fallidos_y_bloqueo(db):
    c = Cliente()
    assert post_login(c, "admin@test.com", "mal").status_code == 401
    assert post_login(c, "nadie@test.com", "mal").status_code == 401
    ev = eventos_acceso(db)
    assert [e.evento for e in ev] == ["LOGIN_FALLIDO", "LOGIN_FALLIDO"]
    assert ev[0].detalle == "contraseña incorrecta" and ev[1].detalle == "usuario inexistente" and ev[1].usuario_id is None
    for _ in range(accesos.MAX_FALLOS_CUENTA):
        post_login(c, "admin@test.com", "mal")
    r = post_login(c, "admin@test.com", "clave-admin-123")          # ni con la clave correcta mientras está bloqueado
    assert r.status_code == 429
    assert "BLOQUEADO" in [e.evento for e in eventos_acceso(db)]


def test_exito_reinicia_el_conteo_de_fallos(db):
    c = Cliente()
    for _ in range(accesos.MAX_FALLOS_CUENTA - 1):
        post_login(c, "admin@test.com", "mal")
    assert post_login(c, "admin@test.com", "clave-admin-123").status_code == 303
    for _ in range(accesos.MAX_FALLOS_CUENTA - 1):
        assert post_login(c, "admin@test.com", "mal").status_code == 401   # no se bloquea: el éxito reinició la cuenta


def test_usuario_nuevo_entra_con_clave_temporal_y_debe_cambiarla(admin, db):
    sede = db.scalar(select(m.Sede))
    r = admin.c.post("/admin/usuarios", data={"csrf": admin.csrf, "id": "0", "nombre": "Contador CBBA", "email": "cbba@t.com",
                                              "rol": "CONTADOR", "sede_id": str(sede.id), "password": "temporal-123"},
                     follow_redirects=False)
    assert r.status_code == 303 and "ok=1" in r.headers["location"]
    u = Cliente()
    assert post_login(u, "cbba@t.com", "temporal-123").headers["location"] == "/cuenta"
    assert u.c.get("/panel", follow_redirects=False).headers["location"] == "/cuenta"       # no avanza sin cambiarla
    assert u.c.post("/api/cargar", headers={"X-CSRF-Token": "x"}).status_code in (403,)
    page = u.c.get("/cuenta")
    assert page.status_code == 200 and "Define tu contraseña personal" in page.text
    csrf = re.search(r'name="csrf" content="([^"]+)"', page.text).group(1)
    mala = u.c.post("/cuenta", data={"csrf": csrf, "actual": "temporal-123", "nueva": "corta", "repetir": "corta"}, follow_redirects=False)
    assert "al%20menos" in mala.headers["location"]
    ok = u.c.post("/cuenta", data={"csrf": csrf, "actual": "temporal-123", "nueva": "mi-clave-personal-9", "repetir": "mi-clave-personal-9"},
                  follow_redirects=False)
    assert ok.headers["location"] == "/panel"
    assert u.c.get("/panel").status_code == 200
    assert post_login(Cliente(), "cbba@t.com", "temporal-123").status_code == 401
    assert post_login(Cliente(), "cbba@t.com", "mi-clave-personal-9").headers["location"] == "/panel"
    assert "CLAVE" in [e.evento for e in eventos_acceso(db)]


def test_usuario_desactivado_no_entra(admin, db):
    sede = db.scalar(select(m.Sede))
    admin.c.post("/admin/usuarios", data={"csrf": admin.csrf, "id": "0", "nombre": "X", "email": "x@t.com", "rol": "LECTOR",
                                          "sede_id": str(sede.id), "password": "temporal-123"})
    x = db.scalar(select(m.Usuario).where(m.Usuario.email == "x@t.com"))
    admin.c.post("/admin/usuarios", data={"csrf": admin.csrf, "id": str(x.id), "nombre": "X", "email": "x@t.com", "rol": "LECTOR",
                                          "sede_id": str(sede.id)})      # sin marcar «activo»
    assert post_login(Cliente(), "x@t.com", "temporal-123").status_code == 401
    ev = eventos_acceso(db)
    assert ev[-1].evento == "LOGIN_FALLIDO" and ev[-1].detalle == "usuario desactivado"


def test_sesion_expira_por_inactividad(admin, db, monkeypatch):
    assert admin.c.get("/panel").status_code == 200
    real = time.time
    monkeypatch.setattr(security.time, "time", lambda: real() + (security.IDLE_MIN + 5) * 60)
    r = admin.c.get("/panel", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert "EXPIRADA" in [e.evento for e in eventos_acceso(db)]


def test_acciones_de_auditoria_llevan_la_ip(admin, db):
    from tests import datos
    import datetime as dt
    admin.subir(datos.siu(filas=[(1, dt.datetime(2026, 12, 1, 9, 0, 0), 100.0, "A", "QR", "Válido")]))
    db.expire_all()
    cargas = list(db.scalars(select(m.Evento).where(m.Evento.accion == "CARGA")))
    assert cargas and cargas[0].ip == "testclient" and cargas[0].usuario_id


def test_pantalla_de_accesos_solo_admin(admin, db):
    r = admin.c.get("/admin/accesos")
    assert r.status_code == 200 and "Ingresos hoy" in r.text and "Chrome · Windows" in r.text
    sede = db.scalar(select(m.Sede))
    admin.c.post("/admin/usuarios", data={"csrf": admin.csrf, "id": "0", "nombre": "Y", "email": "y@t.com", "rol": "CONTADOR",
                                          "sede_id": str(sede.id), "password": "temporal-123"})
    y = Cliente()
    post_login(y, "y@t.com", "temporal-123")
    csrf = re.search(r'name="csrf" content="([^"]+)"', y.c.get("/cuenta").text).group(1)
    y.c.post("/cuenta", data={"csrf": csrf, "actual": "temporal-123", "nueva": "otra-clave-larga-1", "repetir": "otra-clave-larga-1"})
    assert y.c.get("/admin/accesos").status_code == 403
    assert "Mis últimos accesos" in y.c.get("/cuenta").text
