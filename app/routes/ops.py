"""Páginas y API de operación diaria: panel, carga, revisión, conciliación, tarjetas y asientos."""
from __future__ import annotations

import datetime as dt
import io
from typing import Any

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import ambito, contexto, escritor, factura_permitida
from ..security import solo_admin, usuario_actual
from ..services import archivos, asientos, atc, common, ingest, panel, reconcile, seguimiento
from ..ui import bs, templates

router = APIRouter()
PAGINA = 100


def _json_seguro(d: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        if isinstance(v, (dt.datetime, dt.date)):
            out[k] = v.isoformat()
        elif isinstance(v, dict):
            out[k] = _json_seguro(v)
        elif isinstance(v, (int, float, str, bool, list)) or v is None:
            out[k] = v
    return out


@router.get("/")
def raiz():
    return Response(status_code=303, headers={"Location": "/panel"})


# --------------------------------------------------------------------------- panel

@router.get("/panel", response_class=HTMLResponse)
def panel_page(request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    ctx = contexto(request, db, u, "panel")
    sede_ids, per = ctx["sede_ids"], ctx["per"]
    res = panel.resumen(db, sede_ids, per)
    cov = panel.cobertura(db)
    tareas: list[dict[str, Any]] = []
    if res["revisar"]:
        tareas.append(dict(tono="warn", icono="review", titulo=f"{res['revisar']} casos por revisar",
                           detalle="El sistema propone un movimiento; confírmalo o elige otro", url="/revisar?tab=revisar"))
    if res["sin_match"]:
        tareas.append(dict(tono="bad", icono="search", titulo=f"{res['sin_match']} facturas sin movimiento bancario",
                           detalle="Hay extracto que cubre su fecha pero no aparece el abono", url="/revisar?tab=sin_match"))
    if res["pendiente"]:
        hasta = cov["bcp"][1]
        tareas.append(dict(tono="wait", icono="clock", titulo=f"{res['pendiente']} facturas esperan el extracto BCP",
                           detalle=(f"El BCP cargado llega hasta {hasta:%d/%m %H:%M}. Se concilian solas al cargar el siguiente."
                                    if hasta else "Aún no hay extracto BCP cargado"), url="/cargar"))
    seg = ctx["seg"]
    if seg["abiertos"]:
        venc = f" · {seg['vencidos']} vencidos" if seg["vencidos"] else ""
        tareas.append(dict(tono="bad" if seg["vencidos"] else "wait", icono="history", titulo=f"{seg['abiertos']} facturas en seguimiento{venc}",
                           detalle="Contactar al estudiante, anular la factura o verificar otro banco", url="/seguimiento"))
    if res["listos"]:
        tareas.append(dict(tono="ok", icono="file", titulo=f"{res['listos']} facturas listas para SAP",
                           detalle=f"Bs {bs(res['listos_amt'])} · genera la copia de la plantilla",
                           url="/asientos"))
    sedes_tabla = []
    if u.rol == "ADMIN" and not sede_ids:
        for s in ctx["sedes"]:
            d = res["por_sede"].get(s.id, {})
            conc = sum(d.get(k, 0) for k in panel.CONCILIADOS)
            tot = conc + d.get(m.REVISAR, 0) + d.get(m.SIN_MATCH, 0) + d.get(m.PENDIENTE_BANCO, 0)
            sedes_tabla.append(dict(sede=s, conc=conc, revisar=d.get(m.REVISAR, 0), sin=d.get(m.SIN_MATCH, 0),
                                    pend=d.get(m.PENDIENTE_BANCO, 0), total=tot, ultimo=cov["siu"].get(s.id, (None, None))[0]))
    ctx.update(res=res, cov=cov, tareas=tareas, sedes_tabla=sedes_tabla,
               grafico=panel.grafico_diario(panel.por_dia(db, sede_ids, per), per), leyenda=panel.LEYENDA,
               actividad=panel.actividad(db, sede_ids))
    return templates.TemplateResponse(request, "panel.html", ctx)


# --------------------------------------------------------------------------- carga

@router.get("/cargar", response_class=HTMLResponse)
def cargar_page(request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    ctx = contexto(request, db, u, "cargar")
    ctx.update(cov=panel.cobertura(db), actividad=panel.actividad(db, ctx["sede_ids"], 12),
               pendientes_totales=db.scalar(select(func.count()).where(m.Factura.estado == m.PENDIENTE_BANCO)))
    return templates.TemplateResponse(request, "cargar.html", ctx)


@router.post("/api/cargar")
async def api_cargar(request: Request, archivos: list[UploadFile] = File(...), db: Session = Depends(get_db),
                     u: m.Usuario = Depends(escritor)):
    # SIU primero, luego bancos, luego ATC: así el resultado de cada paso ya ve los datos del anterior
    orden = {"IngresosDiarios": 0}
    items = []
    for a in archivos:
        items.append((a.filename or "archivo", await a.read()))
    resultados = []
    for nombre, data in sorted(items, key=lambda x: 0 if x[0].lower().endswith(".xls") else 1):
        try:
            r = ingest.procesar(db, u, nombre, data)
            html = templates.get_template("_resultado.html").render(r=r, ok=True)
            resultados.append({"ok": True, "nombre": nombre, "html": html, "tipo": r["tipo"]})
        except ingest.CargaInvalida as e:
            db.rollback()
            html = templates.get_template("_resultado.html").render(r={"nombre": nombre, "error": str(e)}, ok=False)
            resultados.append({"ok": False, "nombre": nombre, "html": html, "error": str(e)})
        except Exception as e:  # noqa: BLE001
            db.rollback()
            msg = f"Error inesperado al procesar el archivo: {type(e).__name__}"
            html = templates.get_template("_resultado.html").render(r={"nombre": nombre, "error": msg}, ok=False)
            resultados.append({"ok": False, "nombre": nombre, "html": html, "error": msg})
    sede_ids, _ = ambito(request, u, db)
    per = panel.periodos_disponibles(db, sede_ids)[0]
    res = panel.resumen(db, sede_ids, per)
    pendientes = res["revisar"] + res["sin_match"]
    return {"ok": True, "resultados": resultados, "siguiente": {
        "revisar": res["revisar"], "sin_match": res["sin_match"], "pendiente": res["pendiente"], "listos": res["listos"],
        "url": "/revisar?tab=revisar" if res["revisar"] else ("/revisar?tab=sin_match" if res["sin_match"] else "/panel"),
        "hay_que_revisar": pendientes > 0}}


# --------------------------------------------------------------------------- revisar

TABS = {"revisar": ((m.REVISAR,), "Por revisar"), "sin_match": ((m.SIN_MATCH,), "Sin match"),
        "pendientes": ((m.PENDIENTE_BANCO,), "Esperando banco"),
        "decididas": ((m.MANUAL, m.EXCLUIDO), "Decididas a mano")}


def _cola(db: Session, sede_ids: list[int], per: str, estados: tuple[str, ...]) -> list[m.Factura]:
    ini, fin = common.rango_periodo(per)
    q = select(m.Factura).where(m.Factura.estado.in_(estados), m.Factura.fecha_hora >= ini, m.Factura.fecha_hora < fin)
    if sede_ids:
        q = q.where(m.Factura.sede_id.in_(sede_ids))
    if m.MANUAL in estados:     # lo último decidido primero: es lo que uno quiere corregir
        return list(db.scalars(q.order_by(m.Factura.decidido_en.desc(), m.Factura.id.desc())))
    return list(db.scalars(q.order_by(m.Factura.fecha_hora, m.Factura.id)))


def _eje(f: m.Factura, cands: list[dict[str, Any]], rango: int = 150) -> dict[str, Any] | None:
    pts = [c for c in cands if abs(c["dif_signed"]) <= rango]
    if not pts:
        return None
    pos = lambda s: 50 + max(-rango, min(rango, s)) / (2 * rango) * 100   # noqa: E731
    return {"rango": rango, "zona": (pos(-30), pos(30)),
            "puntos": [{"x": pos(c["dif_signed"]), "d": c["dif_signed"], "propuesto": c["propuesto"], "libre": c["libre"]}
                       for c in pts]}


def _detalle_ctx(db: Session, u: m.Usuario, f: m.Factura) -> dict[str, Any]:
    cands = reconcile.candidatos(db, f, viewer=u) if f.estado in (m.REVISAR, m.SIN_MATCH, m.MANUAL, m.SEGURO, m.PROBABLE, m.PENDIENTE_BANCO) else []
    if f.estado == m.MANUAL:                     # al revisar lo ya decidido solo interesa el movimiento elegido
        cands = [c for c in cands if c["propuesto"]]
    bcp_min, bcp_max = reconcile.cobertura_bcp(db)
    decisor = db.get(m.Usuario, f.decidido_por) if f.decidido_por else None
    seg = seguimiento.abierto_de(db, f.id) if f.estado == m.EXCLUIDO else None
    return {"f": f, "cands": cands, "eje": _eje(f, cands), "bcp_max": bcp_max, "u": u, "csrf": "",
            "decisor": decisor, "seg": seg, "MOTIVOS": m.MOTIVOS_SEGUIMIENTO, "hoy": dt.date.today(),
            "puede": u.rol != "LECTOR" and f.asiento_id is None}


@router.get("/revisar", response_class=HTMLResponse)
def revisar_page(request: Request, tab: str = "revisar", id: int | None = None, db: Session = Depends(get_db),
                 u: m.Usuario = Depends(usuario_actual)):
    ctx = contexto(request, db, u, "revisar")
    if tab not in TABS:
        tab = "revisar"
    conteos = {k: len(_cola(db, ctx["sede_ids"], ctx["per"], v[0])) for k, v in TABS.items()}
    cola = _cola(db, ctx["sede_ids"], ctx["per"], TABS[tab][0])
    sel = next((f for f in cola if f.id == id), cola[0] if cola else None)
    det = _detalle_ctx(db, u, sel) if sel else None
    if det:
        det["csrf"] = ctx["csrf"]
    ctx.update(tab=tab, tabs=TABS, conteos=conteos, cola=cola, sel=sel)
    if det:
        ctx.update({k: v for k, v in det.items() if k not in ("u", "csrf")})
    return templates.TemplateResponse(request, "revisar.html", ctx)


@router.get("/revisar/{fid}/detalle", response_class=HTMLResponse)
def revisar_detalle(fid: int, request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    f = factura_permitida(db, u, fid)
    det = _detalle_ctx(db, u, f)
    from ..security import csrf_token
    det["csrf"] = csrf_token(request)
    return templates.TemplateResponse(request, "_detalle.html", det)


def _accion(db: Session, fn) -> JSONResponse:
    try:
        fn()
        db.commit()
        return JSONResponse({"ok": True})
    except reconcile.DecisionInvalida as e:
        db.rollback()
        return JSONResponse({"ok": False, "error": str(e)}, status_code=422)


@router.post("/api/facturas/{fid}/confirmar")
def api_confirmar(fid: int, datos: dict = Body(...), db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    f = factura_permitida(db, u, fid)
    return _accion(db, lambda: reconcile.confirmar(db, f, int(datos.get("mov_id", 0)), u, str(datos.get("nota", ""))))


@router.post("/api/facturas/{fid}/reasignar")
def api_reasignar(fid: int, datos: dict = Body(...), db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    f = factura_permitida(db, u, fid)
    return _accion(db, lambda: reconcile.reasignar(db, f, int(datos.get("mov_id", 0)), u, str(datos.get("nota", ""))))


@router.post("/api/facturas/{fid}/liberar")
def api_liberar(fid: int, datos: dict = Body(default={}), db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    f = factura_permitida(db, u, fid)
    return _accion(db, lambda: reconcile.liberar(db, f, u, str(datos.get("nota", ""))))


@router.post("/api/facturas/{fid}/excluir")
def api_excluir(fid: int, datos: dict = Body(...), db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    f = factura_permitida(db, u, fid)
    return _accion(db, lambda: reconcile.excluir(db, f, u, str(datos.get("nota", "")),
                                                 str(datos.get("motivo", "OTRO")), int(datos.get("dias", 3) or 0)))


@router.post("/api/facturas/{fid}/reabrir")
def api_reabrir(fid: int, db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    f = factura_permitida(db, u, fid)
    return _accion(db, lambda: reconcile.reabrir(db, f, u))


# --------------------------------------------------------------------------- conciliación

FILTROS = [("todas", "Todas", None), ("ok", "Conciliadas", m.LISTOS), ("revisar", "Por revisar", (m.REVISAR,)),
           ("sin_match", "Sin match", (m.SIN_MATCH,)), ("pendiente", "Esperando banco", (m.PENDIENTE_BANCO,)),
           ("excluidas", "En seguimiento", (m.EXCLUIDO,)), ("tarjetas", "Tarjeta", (m.NO_QR,))]


def _consulta(db: Session, sede_ids: list[int], per: str, f: str, q: str):
    ini, fin = common.rango_periodo(per)
    cond = [m.Factura.fecha_hora >= ini, m.Factura.fecha_hora < fin]
    if sede_ids:
        cond.append(m.Factura.sede_id.in_(sede_ids))
    estados = next((e for k, _, e in FILTROS if k == f), None)
    if estados:
        cond.append(m.Factura.estado.in_(estados))
    if q:
        like = f"%{q.strip()}%"
        cond.append(or_(m.Factura.nro_factura.like(like), m.Factura.estudiante.ilike(like), m.Factura.nit.like(like)))
    return cond


@router.get("/conciliacion", response_class=HTMLResponse)
def conciliacion_page(request: Request, f: str = "todas", q: str = "", pag: int = 1, db: Session = Depends(get_db),
                      u: m.Usuario = Depends(usuario_actual)):
    ctx = contexto(request, db, u, "conciliacion")
    cond = _consulta(db, ctx["sede_ids"], ctx["per"], f, q)
    total = db.scalar(select(func.count()).where(*cond)) or 0
    filas = list(db.scalars(select(m.Factura).where(*cond).order_by(m.Factura.fecha_hora.desc(), m.Factura.id.desc())
                            .limit(PAGINA).offset((max(pag, 1) - 1) * PAGINA)))
    conteo = dict(db.execute(select(m.Factura.estado, func.count()).where(
        *_consulta(db, ctx["sede_ids"], ctx["per"], "todas", "")).group_by(m.Factura.estado)).all())
    cuentas = {"todas": sum(conteo.values())}
    for k, _, ests in FILTROS[1:]:
        cuentas[k] = sum(conteo.get(e, 0) for e in ests)
    ctx.update(filtro=f, q=q, pag=max(pag, 1), filas=filas, total=total, paginas=max(1, -(-total // PAGINA)),
               filtros=FILTROS, cuentas=cuentas, hay_varias_sedes=len(ctx["sede_ids"]) != 1)
    return templates.TemplateResponse(request, "conciliacion.html", ctx)


@router.get("/exportar/conciliacion.xlsx")
def exportar_conciliacion(request: Request, f: str = "todas", q: str = "", db: Session = Depends(get_db),
                          u: m.Usuario = Depends(usuario_actual)):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    ctx = contexto(request, db, u, "conciliacion")
    cond = _consulta(db, ctx["sede_ids"], ctx["per"], f, q)
    filas = db.scalars(select(m.Factura).where(*cond).order_by(m.Factura.fecha_hora, m.Factura.id))
    wb = Workbook()
    ws = wb.active
    ws.title = "Conciliación"
    ws.append(["Sede", "Factura", "Fecha y hora", "Estudiante", "Tipo pago", "Monto Bs", "Estado", "Fecha y hora BCP",
               "Nro Oper BCP", "Glosa BCP", "Δ seg (banco − factura)", "Confianza", "Motivo / nota"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="3857E8")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for fa in filas:
        mv = fa.mov or fa.mov_propuesto
        ws.append([fa.sede.codigo, fa.nro_factura, fa.fecha_hora, fa.estudiante, fa.tipo_pago, fa.monto_cent / 100,
                   fa.estado, mv.fecha_hora if mv else None, mv.nro_oper if mv else None, mv.glosa if mv else None,
                   fa.dif_signed, fa.confianza, fa.nota or fa.motivo])
    for r in range(2, ws.max_row + 1):
        ws[f"C{r}"].number_format = ws[f"H{r}"].number_format = "DD/MM/YYYY HH:MM:SS"
        ws[f"F{r}"].number_format = "#,##0.00"
    for col, w in zip("ABCDEFGHIJKLM", (8, 10, 20, 34, 12, 13, 18, 20, 14, 28, 14, 11, 40)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    nombre = f"conciliacion_{ctx['per']}.xlsx"
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


# --------------------------------------------------------------------------- tarjetas

@router.get("/tarjetas", response_class=HTMLResponse)
def tarjetas_page(request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    ctx = contexto(request, db, u, "tarjetas")
    ini, fin = common.rango_periodo(ctx["per"])
    liqs = [x for x in atc.liquidaciones(db) if ini.date() <= x["fecha"] < fin.date()]
    sede_ids = ctx["sede_ids"]
    if u.rol != "ADMIN" or sede_ids:
        liqs = [x for x in liqs if any(s in x["por_sede_id"] for s in sede_ids)]
    sin_sede = list(db.scalars(select(m.AtcTrx).where(m.AtcTrx.sede_id.is_(None), m.AtcTrx.fecha_hora >= ini,
                                                      m.AtcTrx.fecha_hora < fin).order_by(m.AtcTrx.fecha_hora)))
    propias = []
    if u.rol != "ADMIN" and u.sede_id:
        propias = list(db.scalars(select(m.AtcTrx).where(
            m.AtcTrx.sede_id == u.sede_id, m.AtcTrx.asiento_id.is_(None), m.AtcTrx.fecha_hora >= ini,
            m.AtcTrx.fecha_hora < fin).order_by(m.AtcTrx.fecha_hora)))
    ctx.update(propias=propias, liqs=liqs, sin_sede=sin_sede, vista_nacional=(u.rol == "ADMIN" and not sede_ids),
               mis_ids=sede_ids, sedes_map={s.id: s for s in ctx["sedes"]})
    return templates.TemplateResponse(request, "tarjetas.html", ctx)


@router.post("/api/atc/{tid}/sede")
def api_atc_sede(tid: int, datos: dict = Body(...), db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    t = db.get(m.AtcTrx, tid)
    if t is None:
        raise HTTPException(404, "Transacción no encontrada")
    sid = int(datos["sede_id"]) if datos.get("sede_id") else None
    if sid and db.get(m.Sede, sid) is None:
        raise HTTPException(422, "Sede inexistente")
    if u.rol != "ADMIN":
        # El encargado solo reclama lo que no tiene sede para la suya, o suelta lo que es de la suya.
        if t.asiento_id:
            raise HTTPException(422, "Esa transacción ya fue enviada a SAP")
        if t.sede_id and t.sede_id != u.sede_id:
            otra = db.get(m.Sede, t.sede_id)
            cont = reconcile.contactos_sede(db, t.sede_id)
            raise HTTPException(422, f"Esa transacción ya está asignada a {otra.nombre}. Coordina la corrección con esa sede"
                                + (f": {', '.join(cont)}." if cont else "."))
        if sid not in (None, u.sede_id):
            raise HTTPException(403, "Solo puedes asignar transacciones a tu propia sede")
        if sid is None and t.sede_id != u.sede_id:
            raise HTTPException(422, "Esa transacción no está asignada a tu sede")
    elif t.asiento_id:
        raise HTTPException(422, "Esa transacción ya fue enviada a SAP")
    atc.asignar_sede(db, t, sid, u, str(datos.get("nota", "")))
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------- asientos SAP

@router.get("/asientos", response_class=HTMLResponse)
def asientos_page(request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    ctx = contexto(request, db, u, "asientos")
    per = ctx["per"]
    filas = []
    for s in ctx["sedes"]:
        if ctx["sede_ids"] and s.id not in ctx["sede_ids"]:
            continue
        qr = asientos.pendientes_qr(db, s, per)
        tj = asientos.pendientes_tarjeta(db, s, per)
        d = panel.resumen(db, [s.id], per)
        filas.append(dict(sede=s, qr_n=len(qr), qr_amt=sum(f.monto_cent for f in qr), tj_n=len(tj),
                          tj_amt=sum(f.monto_cent for f in tj), revisar=d["revisar"], sin=d["sin_match"],
                          pend=d["pendiente"], enviados=d["enviados"],
                          partes_qr=max(1, -(-len(qr) // int(common.cfg_sede(s)["max_debes"]))) if qr else 0,
                          completa=all(str(common.cfg_sede(s)[k]).strip() for k in ("glosa_caja", "asig_caja"))))
    ini, fin = common.rango_periodo(per)
    liqs = [x for x in atc.liquidaciones(db) if x["estado"] == "CONCILIADA" and x["abono"] and ini <= x["abono"].fecha_hora < fin]
    atc_listas = [x for x in liqs if not x["bloqueada"]]
    q = select(m.Asiento).where(m.Asiento.periodo == per).order_by(m.Asiento.id.desc())
    if u.rol != "ADMIN" or ctx["sede_ids"]:
        q = q.where(m.Asiento.sede_id.in_(ctx["sede_ids"]))
    ctx.update(filas=filas, plantilla=asientos.plantilla_activa(db), historial=list(db.scalars(q.limit(40))),
               atc_listas=len(atc_listas), atc_bloq=len(liqs) - len(atc_listas),
               atc_amt=sum(x["bruto"] for x in atc_listas))
    return templates.TemplateResponse(request, "asientos.html", ctx)


@router.post("/api/asientos")
def api_asientos(datos: dict = Body(...), db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    tipo, per = str(datos.get("tipo")), str(datos.get("periodo"))
    reemitir = bool(datos.get("reemitir"))
    try:
        if tipo == "ATC":
            if u.rol != "ADMIN":
                raise HTTPException(403, "El asiento ATC nacional lo genera el administrador")
            gen = asientos.generar_atc(db, u, per)
        else:
            sede = db.get(m.Sede, int(datos.get("sede_id", 0)))
            if sede is None or (u.rol != "ADMIN" and sede.id != u.sede_id):
                raise HTTPException(404, "Sede no encontrada")
            gen = (asientos.generar_qr if tipo == "QR" else asientos.generar_tarjetas)(db, u, sede, per, reemitir)
        db.commit()
    except (asientos.AsientoInvalido, ValueError) as e:
        db.rollback()
        return JSONResponse({"ok": False, "error": str(e)}, status_code=422)
    return {"ok": True, "archivos": [{"id": a.id, "nombre": a.nombre, "posiciones": a.posiciones,
                                      "total": a.total_debe_cent / 100} for a in gen]}


@router.get("/asientos/{aid}/descargar")
def asiento_descargar(aid: int, db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    a = db.get(m.Asiento, aid)
    if a is None or (u.rol != "ADMIN" and a.sede_id != u.sede_id):
        raise HTTPException(404, "Archivo no encontrado")
    return Response(a.contenido, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{a.nombre}"'})


# --------------------------------------------------------------------------- vista de una sede (solo lectura)

@router.get("/vista/salir")
def vista_salir(request: Request):
    request.session.pop("vista_sede", None)
    return Response(status_code=303, headers={"Location": "/admin/sedes"})


@router.get("/vista/{sede_id}")
def vista_entrar(sede_id: int, request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(solo_admin)):
    s = db.get(m.Sede, sede_id)
    if s is None:
        raise HTTPException(404, "Sede no encontrada")
    request.session["vista_sede"] = s.id
    request.session.pop("sede", None)
    common.evento(db, u, "VISTA_SEDE", "sede", s.id, s.id)
    db.commit()
    return Response(status_code=303, headers={"Location": "/panel"})


# --------------------------------------------------------------------------- seguimiento

def _seg_permitido(db: Session, u: m.Usuario, sid: int) -> m.Seguimiento:
    s = db.get(m.Seguimiento, sid)
    if s is None or (u.rol != "ADMIN" and s.sede_id != u.sede_id):
        raise HTTPException(404, "Seguimiento no encontrado")
    return s


@router.get("/seguimiento", response_class=HTMLResponse)
def seguimiento_page(request: Request, ver: str = "abiertos", db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    ctx = contexto(request, db, u, "seguimiento")
    estado = "RESUELTO" if ver == "resueltos" else "ABIERTO"
    filas = seguimiento.listar(db, ctx["sede_ids"], estado)
    ctx.update(ver=ver, filas=filas, conteo=seguimiento.conteos(db, ctx["sede_ids"]), hoy=dt.date.today(),
               motivos=m.MOTIVOS_SEGUIMIENTO, resoluciones=m.RESOLUCIONES_SEGUIMIENTO, hay_varias_sedes=len(ctx["sede_ids"]) != 1)
    return templates.TemplateResponse(request, "seguimiento.html", ctx)


def _seg_accion(db: Session, fn) -> JSONResponse:
    try:
        fn()
        db.commit()
        return JSONResponse({"ok": True})
    except (seguimiento.SeguimientoInvalido, reconcile.DecisionInvalida) as e:
        db.rollback()
        return JSONResponse({"ok": False, "error": str(e)}, status_code=422)


@router.post("/api/seguimiento/{sid}/nota")
def api_seg_nota(sid: int, datos: dict = Body(...), db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    s = _seg_permitido(db, u, sid)
    vence = None
    if datos.get("vence"):
        try:
            vence = dt.date.fromisoformat(str(datos["vence"]))
        except ValueError:
            return JSONResponse({"ok": False, "error": "Fecha no válida"}, status_code=422)
    return _seg_accion(db, lambda: seguimiento.anotar(db, s, u, str(datos.get("texto", "")), vence))


@router.post("/api/seguimiento/{sid}/resolver")
def api_seg_resolver(sid: int, datos: dict = Body(...), db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    s = _seg_permitido(db, u, sid)
    return _seg_accion(db, lambda: seguimiento.resolver(db, s, u, str(datos.get("resolucion", "")), str(datos.get("nota", ""))))


# --------------------------------------------------------------------------- archivos cargados

def _archivo_permitido(db: Session, u: m.Usuario, aid: int) -> m.Archivo:
    a = db.get(m.Archivo, aid)
    if a is None or (u.rol != "ADMIN" and a.sede_id not in (None, u.sede_id)):
        raise HTTPException(404, "Archivo no encontrado")
    return a


@router.get("/archivos", response_class=HTMLResponse)
def archivos_page(request: Request, db: Session = Depends(get_db), u: m.Usuario = Depends(usuario_actual)):
    ctx = contexto(request, db, u, "archivos")
    ctx.update(filas=archivos.listar(db, u, ctx["sede_ids"]))
    return templates.TemplateResponse(request, "archivos.html", ctx)


@router.get("/api/archivos/{aid}/impacto")
def api_archivo_impacto(aid: int, db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    a = _archivo_permitido(db, u, aid)
    if not archivos.puede_gestionar(u, a):
        raise HTTPException(403, "No tienes permiso para gestionar este archivo")
    try:
        return {"ok": True, "impacto": _json_seguro(archivos.impacto(db, a))}
    except archivos.ArchivoInvalido as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=422)


@router.post("/api/archivos/{aid}/eliminar")
def api_archivo_eliminar(aid: int, db: Session = Depends(get_db), u: m.Usuario = Depends(escritor)):
    a = _archivo_permitido(db, u, aid)
    try:
        res = archivos.eliminar(db, u, a)
        db.commit()
        return {"ok": True, **res}
    except archivos.ArchivoInvalido as e:
        db.rollback()
        return JSONResponse({"ok": False, "error": str(e)}, status_code=422)


@router.post("/api/archivos/{aid}/reemplazar")
async def api_archivo_reemplazar(aid: int, archivo: UploadFile = File(...), db: Session = Depends(get_db),
                                 u: m.Usuario = Depends(escritor)):
    a = _archivo_permitido(db, u, aid)
    data = await archivo.read()
    try:
        r = archivos.reemplazar(db, u, a, archivo.filename or "archivo", data)
        html = templates.get_template("_resultado.html").render(r=r, ok=True)
        return {"ok": True, "html": html}
    except archivos.ArchivoInvalido as e:
        db.rollback()
        return JSONResponse({"ok": False, "error": str(e)}, status_code=422)
