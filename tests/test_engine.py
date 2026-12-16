import datetime as dt

from quickvalle_core import engine as E

T0 = dt.datetime(2026, 12, 1, 10, 0, 0)


def inv(i, seg=0, cents=10000, ciudades=frozenset()):
    return E.Inv(i, T0 + dt.timedelta(seconds=seg), cents, ciudades)


def mov(i, seg=0, cents=10000, ciudad=""):
    return E.Mov(i, T0 + dt.timedelta(seconds=seg), cents, ciudad)


def test_clasificacion_por_umbrales():
    r = E.emparejar([inv(1)], [mov(10, -3)])
    assert r[1].estado == E.SEGURO and r[1].delta == 3 and r[1].delta_signed == -3
    assert E.emparejar([inv(1)], [mov(10, 20)])[1].estado == E.PROBABLE
    assert E.emparejar([inv(1)], [mov(10, 90)])[1].estado == E.REVISAR
    r = E.emparejar([inv(1)], [mov(10, 200)])[1]
    assert r.estado == E.SIN_MATCH and r.cercano_id == 10 and r.cercano_delta == 200


def test_sin_movimientos_con_ese_monto():
    r = E.emparejar([inv(1, cents=5)], [mov(10, 0, cents=6)])[1]
    assert r.estado == E.SIN_MATCH and r.cercano_id is None


def test_asignacion_uno_a_uno():
    # dos facturas del mismo monto y un solo movimiento: solo una lo recibe
    r = E.emparejar([inv(1, 0), inv(2, 1)], [mov(10, 0)])
    asignadas = [x for x in r.values() if x.mov_id]
    assert len(asignadas) == 1 and len([x for x in r.values() if x.estado == E.SIN_MATCH]) == 1


def test_hungaro_minimiza_diferencia_total():
    # a1 está a 2s de m1 y a 4s de m2; a2 a 3s de m1... el óptimo global asigna sin cruzar
    r = E.emparejar([inv(1, 0), inv(2, 10)], [mov(10, 1), mov(11, 11)])
    assert r[1].mov_id == 10 and r[2].mov_id == 11


def test_cruce_de_medianoche():
    a = E.Inv(1, dt.datetime(2026, 12, 1, 23, 59, 58), 100)
    b = E.Mov(9, dt.datetime(2026, 12, 2, 0, 0, 3), 100)
    assert E.emparejar([a], [b])[1].estado == E.SEGURO  # el notebook original lo perdía (misma fecha obligatoria)


def test_ambiguo_baja_a_revisar():
    r = E.emparejar([inv(1, 0)], [mov(10, 1), mov(11, 2)])[1]
    assert r.estado == E.REVISAR and r.ambiguo and "Otro movimiento libre" in r.motivo


def test_otra_ciudad_penaliza_y_pasa_a_revisar():
    sede = frozenset({"COCHABAMBA"})
    r = E.emparejar([inv(1, 0, ciudades=sede)], [mov(10, 1, ciudad="LA PAZ")])[1]
    assert r.estado == E.REVISAR and "LA PAZ" in r.motivo
    # prefiere el movimiento sin ciudad aunque esté un poco más lejos
    r = E.emparejar([inv(1, 0, ciudades=sede)], [mov(10, 1, ciudad="LA PAZ"), mov(11, 10)])[1]
    assert r.mov_id == 11


def test_sede_sin_ciudades_configuradas_no_penaliza():
    r = E.emparejar([inv(1, 0)], [mov(10, 1, ciudad="LA PAZ")])[1]
    assert r.estado == E.SEGURO


def test_dos_sedes_no_reclaman_el_mismo_movimiento():
    r = E.emparejar([inv(1, 0), inv(2, 3)], [mov(10, 0)])
    assert sum(1 for x in r.values() if x.mov_id == 10) == 1


def test_confianza_decrece():
    assert E.confianza(0, 1, False, False) == 100
    assert E.confianza(1, 1, False, False) > E.confianza(25, 1, False, False) > E.confianza(100, 1, False, False)
    assert E.confianza(1, 3, True, True) < E.confianza(1, 1, False, False)
