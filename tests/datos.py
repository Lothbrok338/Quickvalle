"""Generadores de archivos de prueba sintéticos (nada de datos reales)."""
import datetime as dt
import io

import openpyxl

D = dt.datetime


def siu(sede="COCHABAMBA", filas=(), caja="SFC151", ext="xlsx") -> tuple[str, bytes]:
    """filas: (nro_factura, datetime, monto, estudiante, tipo_pago, estado)"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "RPagosEnLinea"
    ws["G2"] = "UNIVERSIDAD PRIVADA DEL VALLE"
    ws["X4"], ws["AF4"] = "Caja:", caja
    ws["G10"] = f"SEDE {sede}"
    cab = ["Nro", "Fecha", "Número Factura", "Nit/C.I.", "Razon Social", "Nombre Estudiante", "Tipo Pago", "Monto",
           "Canal de Pago", "Estado"]
    for i, c in enumerate(cab, 1):
        ws.cell(13, i, c)
    for n, (nro, ts, monto, est, tipo, estado) in enumerate(filas, 1):
        ws.append([n, ts, str(nro), "123", "PAGOS", est, tipo, monto, "PagoEnLinea", estado])
    b = io.BytesIO()
    wb.save(b)
    return f"IngresosDiarios_{sede}.xlsx", b.getvalue()


def bcp(movs, nombre="BCP.xlsx") -> tuple[str, bytes]:
    """movs: (datetime, glosa, importe, nro_oper, ciudad|None)"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Fecha", "Hora", "Glosa", "Tipo", "Suc. Age.", "Usuario", "Importe", "Saldo", "Nro Oper. cod. Bancarizacion",
               "Cd, Confirmacion"])
    for ts, glosa, imp, oper, ciudad in movs:
        ws.append([ts.replace(hour=0, minute=0, second=0), ts.time(), glosa, 2401, 1, "X", imp, 0, oper, ciudad])
    b = io.BytesIO()
    wb.save(b)
    return nombre, b.getvalue()


def bnb(movs, nombre="BNB.xlsx") -> tuple[str, bytes]:
    """movs: (datetime, credito, codigo)"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Fecha", "Hora", "Oficina", "Descripción", "Referencia", "Código de transacción", "ITF", "Débitos", "Créditos",
               "Saldo"])
    for ts, cred, cod in movs:
        ws.append([ts.replace(hour=0, minute=0, second=0), ts.time(), "COCHABAMBA", "Abono Cta por WEB", 1, cod, 0, None, cred, 0])
    b = io.BytesIO()
    wb.save(b)
    return nombre, b.getvalue()


def atc(trx, nombre="atc.csv") -> tuple[str, bytes]:
    """trx: (datetime, importe, comision, comprobante)"""
    cab = ("Nro. Estab.,Nombre Establecimiento,Estado,Sucursal,Canal,Punto Entrada,Caja Terminal,Lote,Comprobante,"
           "Nro. Autorización,Fecha,Hora,Tarjeta,Tipo Tarjeta,Importe,Importe Comision,Importe Neto,Moneda,"
           "Codigo transacción,Importe en cuotas,Número de Cuota,Total cuotas")
    lineas = [cab]
    for ts, imp, com, comp in trx:
        lineas.append(f"1,UNIVALLE,Activo,COCHABAMBA,CS,TNP,92,1,{comp},9{comp},{ts:%Y-%m-%d},{ts:%H:%M:%S},4***1,1,{imp},{com},"
                      f"{round(imp - com, 2)},Bs.,,{imp},0/00,00")
    return nombre, ("\n".join(lineas) + "\n").encode()
