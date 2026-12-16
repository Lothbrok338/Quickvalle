"""Modelo de datos. Montos SIEMPRE en centavos enteros (sin floats)."""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import (JSON, false, BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, LargeBinary,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def ahora() -> dt.datetime:
    return dt.datetime.now()


# Estados de conciliación de una factura QR
PENDIENTE_BANCO = "PENDIENTE_BANCO"   # el extracto aún no llega a su fecha
SEGURO, PROBABLE, REVISAR, SIN_MATCH = "SEGURO", "PROBABLE", "REVISAR", "SIN_MATCH"
MANUAL = "MANUAL"                     # confirmado por una persona
EXCLUIDO = "EXCLUIDO"                 # sacado del cruce con justificación
ANULADA = "ANULADA"                   # factura anulada en SIU
NO_QR = "NO_QR"                       # tarjeta u otro medio

LISTOS = (SEGURO, PROBABLE, MANUAL)   # estados que van a SAP
ABIERTOS = (PENDIENTE_BANCO, SIN_MATCH, REVISAR)


class Sede(Base):
    __tablename__ = "sedes"
    id: Mapped[int] = mapped_column(primary_key=True)
    codigo: Mapped[str] = mapped_column(String(10), unique=True)        # CBBA
    nombre: Mapped[str] = mapped_column(String(60))                      # Cochabamba
    siu_nombre: Mapped[str] = mapped_column(String(60))                  # texto tras "SEDE " en el SIU (normalizado)
    caja: Mapped[str] = mapped_column(String(20), default="")            # SFC151
    activa: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)   # cuentas, centro de beneficio, umbrales…


class Usuario(Base):
    __tablename__ = "usuarios"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(120), unique=True)
    nombre: Mapped[str] = mapped_column(String(80))
    pass_hash: Mapped[str] = mapped_column(String(200))
    rol: Mapped[str] = mapped_column(String(10), default="CONTADOR")     # ADMIN | CONTADOR | LECTOR
    sede_id: Mapped[int | None] = mapped_column(ForeignKey("sedes.id"), nullable=True)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    ultimo_acceso: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    ultima_actividad: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    debe_cambiar_clave: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    sede: Mapped[Sede | None] = relationship()


class Acceso(Base):
    """Bitácora de accesos: cada intento de ingreso (bueno o malo), cierre de sesión y bloqueo."""
    __tablename__ = "accesos"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora, index=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True, index=True)
    email: Mapped[str] = mapped_column(String(120), default="")
    evento: Mapped[str] = mapped_column(String(20), index=True)   # LOGIN_OK | LOGIN_FALLIDO | LOGOUT | BLOQUEADO | EXPIRADA | CLAVE
    ip: Mapped[str] = mapped_column(String(64), default="")
    agente: Mapped[str] = mapped_column(String(240), default="")
    detalle: Mapped[str] = mapped_column(String(200), default="")
    usuario: Mapped[Usuario | None] = relationship()


class Archivo(Base):
    __tablename__ = "archivos"
    id: Mapped[int] = mapped_column(primary_key=True)
    tipo: Mapped[str] = mapped_column(String(12))
    nombre: Mapped[str] = mapped_column(String(200))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    sede_id: Mapped[int | None] = mapped_column(ForeignKey("sedes.id"), nullable=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    filas: Mapped[int] = mapped_column(Integer, default=0)
    desde: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    hasta: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    resumen: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)
    estado: Mapped[str] = mapped_column(String(12), default="ACTIVO", server_default="ACTIVO")   # ACTIVO | ELIMINADO | REEMPLAZADO
    eliminado_por: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    eliminado_en: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    sede: Mapped[Sede | None] = relationship()
    usuario: Mapped[Usuario | None] = relationship(foreign_keys=[usuario_id])


class Movimiento(Base):
    """Movimiento de extracto bancario (BCP o BNB). Único por huella: re-subir no duplica."""
    __tablename__ = "movimientos"
    id: Mapped[int] = mapped_column(primary_key=True)
    banco: Mapped[str] = mapped_column(String(4), index=True)
    fecha_hora: Mapped[dt.datetime] = mapped_column(DateTime, index=True)
    monto_cent: Mapped[int] = mapped_column(BigInteger, index=True)
    nro_oper: Mapped[str] = mapped_column(String(40), default="")
    glosa: Mapped[str] = mapped_column(String(240), default="")
    ciudad: Mapped[str] = mapped_column(String(40), default="")
    codigo: Mapped[str] = mapped_column(String(40), default="")
    es_qr: Mapped[bool] = mapped_column(Boolean, default=False)
    huella: Mapped[str] = mapped_column(String(40), unique=True)
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)   # tipo, sucursal, usuario, saldo…
    archivo_id: Mapped[int | None] = mapped_column(ForeignKey("archivos.id"), nullable=True)


class Factura(Base):
    __tablename__ = "facturas"
    __table_args__ = (UniqueConstraint("sede_id", "nro_factura", name="uq_factura_sede"),
                      Index("ix_factura_estado", "sede_id", "estado"))
    id: Mapped[int] = mapped_column(primary_key=True)
    sede_id: Mapped[int] = mapped_column(ForeignKey("sedes.id"), index=True)
    nro_factura: Mapped[str] = mapped_column(String(20))
    fecha_hora: Mapped[dt.datetime] = mapped_column(DateTime, index=True)
    monto_cent: Mapped[int] = mapped_column(BigInteger, index=True)
    tipo_pago: Mapped[str] = mapped_column(String(30), default="")
    canal: Mapped[str] = mapped_column(String(40), default="")
    estudiante: Mapped[str] = mapped_column(String(120), default="")
    nit: Mapped[str] = mapped_column(String(30), default="")
    razon_social: Mapped[str] = mapped_column(String(120), default="")
    estado_siu: Mapped[str] = mapped_column(String(20), default="")
    es_qr: Mapped[bool] = mapped_column(Boolean, default=False)
    es_tarjeta: Mapped[bool] = mapped_column(Boolean, default=False)
    # ---- conciliación
    estado: Mapped[str] = mapped_column(String(16), default=PENDIENTE_BANCO)
    mov_id: Mapped[int | None] = mapped_column(ForeignKey("movimientos.id"), unique=True, nullable=True)
    mov_propuesto_id: Mapped[int | None] = mapped_column(ForeignKey("movimientos.id"), nullable=True)
    dif_seg: Mapped[float | None] = mapped_column(Float, nullable=True)
    dif_signed: Mapped[float | None] = mapped_column(Float, nullable=True)
    confianza: Mapped[int | None] = mapped_column(Integer, nullable=True)
    candidatos: Mapped[int] = mapped_column(Integer, default=0)
    motivo: Mapped[str] = mapped_column(String(300), default="")
    origen: Mapped[str] = mapped_column(String(10), default="AUTO")
    nota: Mapped[str] = mapped_column(String(300), default="")
    decidido_por: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    decidido_en: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    mov_rechazados: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)   # movimientos que una persona dijo «no es de esta factura»
    asiento_id: Mapped[int | None] = mapped_column(ForeignKey("asientos.id"), nullable=True)
    archivo_id: Mapped[int | None] = mapped_column(ForeignKey("archivos.id"), nullable=True)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)
    actualizado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora, onupdate=ahora)

    sede: Mapped[Sede] = relationship()
    mov: Mapped[Movimiento | None] = relationship(foreign_keys=[mov_id])
    mov_propuesto: Mapped[Movimiento | None] = relationship(foreign_keys=[mov_propuesto_id])


MOTIVOS_SEGUIMIENTO = {
    "CONTACTAR_ESTUDIANTE": "Contactar al estudiante",
    "ANULAR_FACTURA": "Anular la factura en SIU",
    "OTRO_BANCO": "Verificar pago por otro banco",
    "CONFLICTO_OTRA_SEDE": "Movimiento usado por otra sede",
    "OTRO": "Otro",
}
RESOLUCIONES_SEGUIMIENTO = {
    "PAGO_ENCONTRADO": "Apareció el pago (vuelve al cruce)",
    "COBRADO_OTRO_MEDIO": "Cobrado por otro medio",
    "FACTURA_ANULADA": "Factura anulada",
    "REABIERTA": "Decisión deshecha",
    "OTRO": "Otro",
}


class Seguimiento(Base):
    """Seguimiento de una factura sacada del cruce: no se pierde de vista hasta que se resuelve."""
    __tablename__ = "seguimientos"
    id: Mapped[int] = mapped_column(primary_key=True)
    factura_id: Mapped[int] = mapped_column(ForeignKey("facturas.id"), index=True)
    sede_id: Mapped[int] = mapped_column(ForeignKey("sedes.id"), index=True)
    motivo: Mapped[str] = mapped_column(String(24), default="OTRO")
    estado: Mapped[str] = mapped_column(String(10), default="ABIERTO", index=True)   # ABIERTO | RESUELTO
    nota: Mapped[str] = mapped_column(String(300), default="")
    vence: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    creado_por: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)
    resuelto_por: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    resuelto_en: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    resolucion: Mapped[str] = mapped_column(String(24), default="")
    nota_resolucion: Mapped[str] = mapped_column(String(300), default="")
    bitacora: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)   # [{ts, usuario, texto}]
    factura: Mapped[Factura] = relationship()
    autor: Mapped[Usuario | None] = relationship(foreign_keys=[creado_por])
    sede: Mapped[Sede] = relationship()


class AtcTrx(Base):
    """Transacción del reporte ATC nacional (tarjetas)."""
    __tablename__ = "atc_trx"
    id: Mapped[int] = mapped_column(primary_key=True)
    comprobante: Mapped[str] = mapped_column(String(30))
    autorizacion: Mapped[str] = mapped_column(String(30))
    fecha_hora: Mapped[dt.datetime] = mapped_column(DateTime, index=True)
    importe_cent: Mapped[int] = mapped_column(BigInteger)
    comision_cent: Mapped[int] = mapped_column(BigInteger)
    neto_cent: Mapped[int] = mapped_column(BigInteger)
    cuotas: Mapped[str] = mapped_column(String(10), default="")
    sucursal: Mapped[str] = mapped_column(String(40), default="")
    huella: Mapped[str] = mapped_column(String(40), unique=True)
    sede_id: Mapped[int | None] = mapped_column(ForeignKey("sedes.id"), nullable=True)
    clasif: Mapped[str] = mapped_column(String(10), default="")          # AUTO | MANUAL | EXCEL | ""
    factura_id: Mapped[int | None] = mapped_column(ForeignKey("facturas.id"), nullable=True)
    confianza: Mapped[int | None] = mapped_column(Integer, nullable=True)
    nota: Mapped[str] = mapped_column(String(200), default="")
    asiento_id: Mapped[int | None] = mapped_column(ForeignKey("asientos.id"), nullable=True)
    archivo_id: Mapped[int | None] = mapped_column(ForeignKey("archivos.id"), nullable=True)
    sede: Mapped[Sede | None] = relationship()
    factura: Mapped[Factura | None] = relationship()


class Plantilla(Base):
    """Plantilla maestra SAP guardada tal cual (bytes). Nunca se modifica: se copia y se llena."""
    __tablename__ = "plantillas"
    id: Mapped[int] = mapped_column(primary_key=True)
    nombre: Mapped[str] = mapped_column(String(160))
    sha256: Mapped[str] = mapped_column(String(64))
    contenido: Mapped[bytes] = mapped_column(LargeBinary)
    activa: Mapped[bool] = mapped_column(Boolean, default=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)


class Asiento(Base):
    """Archivo SAP generado (copia llenada de la plantilla)."""
    __tablename__ = "asientos"
    id: Mapped[int] = mapped_column(primary_key=True)
    tipo: Mapped[str] = mapped_column(String(10))                        # QR | TARJETAS | ATC
    sede_id: Mapped[int | None] = mapped_column(ForeignKey("sedes.id"), nullable=True)
    periodo: Mapped[str] = mapped_column(String(7))                      # 2026-12
    parte: Mapped[int] = mapped_column(Integer, default=1)
    partes: Mapped[int] = mapped_column(Integer, default=1)
    nombre: Mapped[str] = mapped_column(String(200))
    posiciones: Mapped[int] = mapped_column(Integer, default=0)
    total_debe_cent: Mapped[int] = mapped_column(BigInteger, default=0)
    total_haber_cent: Mapped[int] = mapped_column(BigInteger, default=0)
    contenido: Mapped[bytes] = mapped_column(LargeBinary)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)
    sede: Mapped[Sede | None] = relationship()


class Evento(Base):
    """Auditoría: quién hizo qué y cuándo."""
    __tablename__ = "eventos"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora, index=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    sede_id: Mapped[int | None] = mapped_column(ForeignKey("sedes.id"), nullable=True)
    accion: Mapped[str] = mapped_column(String(30), index=True)
    entidad: Mapped[str] = mapped_column(String(20), default="")
    entidad_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detalle: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ip: Mapped[str] = mapped_column(String(64), default="")
    usuario: Mapped[Usuario | None] = relationship()


class Ajuste(Base):
    __tablename__ = "ajustes"
    clave: Mapped[str] = mapped_column(String(40), primary_key=True)
    valor: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
