# QuickValle · Conciliación bancaria multisede

Cruza lo que facturó cada sede (reporte **SIU**) contra lo que entró al banco (**BCP** por QR, **BNB/ATC** por tarjeta) y deja
listos los **asientos SAP** copiando la plantilla maestra, sin tocar su estructura.

Reemplaza al notebook de Colab + macros VBA. Misma lógica de negocio, ahora con base de datos, usuarios por sede y revisión en pantalla.

## Qué hace diferente al notebook

| Antes (Colab + Excel) | Ahora |
|---|---|
| Cada corrida empieza de cero; hay que subir el QUICKVALLE anterior para "congelar" | Todo vive en Postgres: lo ya conciliado, lo confirmado a mano y lo enviado a SAP **no se vuelve a tocar** |
| Facturas del día que el BCP aún no cubre salían como *SIN_MATCH* | Quedan **PENDIENTE_BANCO** y se concilian solas al cargar el extracto que las cubre |
| Cada sede cruza contra todo el extracto nacional | **Un solo pool BCP** para las 5 sedes: un movimiento jamás se asigna dos veces |
| Requería misma fecha (se perdían pagos cerca de medianoche) | Ventana de tiempo pura sobre el monto |
| Revisión con desplegables y fórmulas ocultas | Pantalla *Revisar*: factura, candidatos, línea de tiempo, confianza 0-100 y atajos de teclado |
| Reparto ATC por sede con Excel clasificado a mano | Se asigna solo cruzando el SIU de cada sede (monto + fecha); lo que no cuadre se asigna en pantalla |
| Macros VBA en un `.xlsm` | Se genera directo la copia de la **plantilla maestra SAP** (ver abajo) |

## Arquitectura

```
Navegador ──HTTPS──> FastAPI (Jinja + JS mínimo, sin frameworks)
                        │  routes/  auth · ops (panel, carga, revisar, tarjetas, SAP) · admin
                        │  services/ ingest · reconcile · atc · asientos · panel
                        ▼
              quickvalle_core/   (puro, sin BD ni web, probado)
                 engine.py   conciliación 1 a 1 (algoritmo húngaro) + confianza
                 parsers.py  detecta SIU / BCP / BNB / ATC por estructura, no por nombre
                 sap.py      llena la plantilla maestra SAP parchando solo 3 partes del .xlsx
                        ▼
                    PostgreSQL (Railway)  ← migraciones Alembic
```

* **Montos en centavos enteros**, nunca floats.
* **Idempotente**: re-subir un SIU o un extracto no duplica nada (huella por movimiento, `unique(sede, factura)`).
* **Auditoría**: cada carga, decisión y generación de asiento queda en `eventos`.
* **Roles**: `ADMIN` (nacional: bancos, ATC, sedes, plantilla), `CONTADOR` (su sede), `LECTOR`.

## Estados de una factura QR

`PENDIENTE_BANCO` → (llega el extracto) → `SEGURO` ≤5 s · `PROBABLE` ≤30 s · `REVISAR` ≤120 s · `SIN_MATCH`
y por decisión humana `MANUAL` o `EXCLUIDO` (con justificación). Umbrales editables en *Administración → Parámetros*.
`SEGURO`, `PROBABLE` y `MANUAL` van a SAP. Una factura ya enviada a SAP queda bloqueada.

## Plantilla maestra SAP

La plantilla se guarda **tal cual** en la tabla `plantillas` (bytes + sello SHA-256) y **nunca se modifica**.
Cada asiento es una copia en la que solo se escriben la fila 10 (cabecera) y las filas 16+ (detalle).
Las librerías que "reescriben" el libro (openpyxl, pandas) pierden el complemento de SAP y los metadatos, y la plantilla
deja de funcionar. Por eso `quickvalle_core/sap.py` abre el `.xlsx` como zip y cambia únicamente:
`xl/worksheets/sheet1.xml`, `xl/sharedStrings.xml` (cadenas agregadas al final) y `xl/styles.xml` (un formato de fecha al final).
Las otras 13 partes (complemento SAP, metadatos, tema, impresión…) se copian byte a byte. `tests/test_sap.py` lo verifica.

## Desarrollo local

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # (opcional) exporta las variables
ENTORNO=dev ADMIN_PASSWORD=una-clave-larga uvicorn app.main:app --reload
pytest                          # 28 pruebas; TEST_DATABASE_URL=postgresql://… para correrlas contra Postgres
```
En dev, sin `ADMIN_PASSWORD`, el administrador es `admin@quickvalle.local / admin1234`.
Si existe `plantillas/Plantilla_SAP_maestra.xlsx` se guarda en la base al arrancar; si no, súbela en *Administración → Plantilla SAP*.

## Despliegue en Railway

1. Proyecto nuevo → **Postgres** (plugin) + servicio desde este repositorio (usa el `Dockerfile` y `railway.json`).
2. Variables del servicio: `DATABASE_URL` (referencia al Postgres), `SECRET_KEY` (aleatoria larga), `ADMIN_EMAIL`,
   `ADMIN_PASSWORD`, `ENTORNO=prod`, `COOKIE_SEGURO=1`.
3. El arranque aplica `alembic upgrade head` solo. Healthcheck: `/salud`.
4. Entrar, subir la plantilla maestra, completar los datos SAP de cada sede, crear usuarios.

## Datos de cada sede (Administración → Sedes)

Sociedad, tipo de documento, moneda, centro de beneficio, cuentas (QR, tarjeta, caja), glosa y asignación de la contrapartida,
textos de cabecera, asignaciones de tarjeta y de abono ATC, y los nombres de ciudad con que el BCP marca esa sede en «Cd. Confirmación».
Solo Cochabamba viene precargada (tomada de las macros). Las otras sedes se crean desde la pantalla.

## Pendiente de confirmar con contabilidad

* **Asignación de tarjeta vs. abono ATC.** Las macros usan `UNID-CBBA` en el asiento de tarjetas y `UNI-CBBA` en el del abono ATC.
  Si SAP compensa partidas por asignación, deberían ser iguales. Hoy son campos separados por sede.
* **Cuenta transitoria de tarjetas.** Con el BNB cargado se puede evitar (asiento directo a banco/comisión/sede). No está activado.
* **Comisión ATC por sede.** Se registra la comisión total del día, como en el proceso actual; no se reparte por sede.

## Límites conocidos

* Probado con Excel/LibreOffice y OpenXML; falta validar una vez la apertura con el complemento SAP real en el equipo del usuario.
* El freno de intentos de login vive en memoria (una sola instancia). Con varias réplicas, moverlo a Redis.
* Los archivos originales cargados no se guardan (solo huella y metadatos); los asientos generados sí.
