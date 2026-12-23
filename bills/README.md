---
type: app
domain: bills
app: bills
status: active
updated: 2026-12-23
summary: "Facturación electrónica ARCA/AFIP, facturación directa, notas de crédito, tiques manuales, PDFs RG 2485/4291 y envío asíncrono de correo."
tags: [obsidian/app, domain/bills]
---

# 📦 Módulo Bills — Cerebro Local

> **Mapa neuronal:** **Docs internas:** [afip_integration](docs/afip_integration.md) | **Módulos relacionados:** [afip](../afip/README.md) · [sales](../sales/README.md) · [customers](../customers/README.md) · [products](../products/README.md) · [inventory](../inventory/README.md) · [payments](../payments/README.md) · [reports](../reports/README.md) · [common](../common/README.md) · [core](../core/README.md)
> **Flujos transversales (local):** `_COMMUNITY_Electronic Invoicing and Credit Notes.md` · `_COMMUNITY_ARCA WSAA Auth and SOAP Clients.md` · `_COMMUNITY_Pricing Lists and Bidirectional Calculation.md` · `_COMMUNITY_Checking Account and Payment Allocations.md` · `_COMMUNITY_Financial PnL CashFlow and Snapshots.md`

## 🎯 Propósito
El módulo `bills` gestiona la facturación legal de **Bulonera Alvear**: emisión electrónica sobre ventas confirmadas, facturación directa desde cero, notas de crédito desvinculadas, registro de tiques de controladores fiscales físicos, PDFs legales con CAE/QR/Code 128 (`bills/pdf.py`), envío de comprobantes por correo (`bills/tasks.py`) y anulaciones vía Nota de Crédito.

Delega la autorización WSFEv1 en [afip](../afip/README.md) y resguarda la inmutabilidad fiscal (RG 2485/2008) tanto en `InvoiceAdmin` como en `InvoiceViewSet` (omitiendo `PUT`, `PATCH` y `DELETE`).

## 🔗 Dependencias y Grafo
* **Consume de:**
  * [`sales`](../sales/README.md): `Sale`, `SaleItem`, `cancel_sale`.
  * [`customers`](../customers/README.md): `Customer`, `sincronizar_condicion_iva`, `CuentaCorrienteService.validar_credito_para_venta`.
  * [`products`](../products/README.md): `Product` y `PriceList` en facturación directa.
  * [`inventory`](../inventory/README.md): `InventoryService.decrease_stock_from_sale`.
  * [`payments`](../payments/README.md): `create_payment_with_allocations`, `handle_credit_note_impact`, `registrar_credito_nc_standalone`.
  * [`afip`](../afip/README.md): `Comprobante`, `ComprobRenglon`, `ConfiguracionARCA`, `fiscal_utils`, `FacturacionService`, `emitir_comprobante_async`.
  * [`common`](../common/README.md) y [`core`](../core/README.md): `BaseModel`, `format_quantity`, `get_company_info`, `ModulePermission`, `AuditMixin`, `ModulePermissionRequiredMixin`, `permission_required`.
* **Es consumido por:**
  * [`sales`](../sales/README.md): `sale_invoice`, `sale_detail` (`get_next_ticket_number`), `sale_register_ticket` / `SaleViewSet.register_ticket` y `check_failed_notifications_task`.
  * [`payments`](../payments/README.md): `PaymentAllocation.invoice` y validación de saldo/estado.
  * [`customers`](../customers/README.md): `CuentaCorrienteService` consulta facturas autorizadas pendientes vía `balance_due`.
  * [`afip`](../afip/README.md): `afip/tasks.py` y `afip/signals.py` propagan estado, CAE y numeración hacia `Invoice`.
  * [`reports`](../reports/README.md): `ProfitAndLossService`, `SalesKPIService` (`1, 6, 81, 82, 83`) y `reports/signals.py` (`pnl_monthly` y `cashflow_monthly`).

## 🛠️ Modelos Clave (`models.py`) y Admin (`admin.py`)
* **`Invoice`** (`BaseModel` soft-delete; migraciones `0001_initial`..`0006_invoice_motivo`): FKs `sale` (`PROTECT`, `related_name='facturas'`), `comprobante_arca` (1:1 `SET_NULL`, `related_name='factura'`), `customer` (`PROTECT`), `emitida_por` (`SET_NULL`). Tipos `1/2/3` (A), `6/7/8` (B), `81/82/83` (Tiques), `85/86/87` (NC Tique); restricción `unique_invoice_number`. Estados: `borrador`, `pendiente` *(no asignado en `services.py`)*, `autorizada`, `rechazada`, `anulada`. Campos clave: `uuid`, `cae`, `cae_vencimiento`, `observaciones_afip`, `motivo`, `observaciones`, `fecha_emision`, `fecha_vto_pago`. Propiedades: `numero_completo`, `letra` (`1/2/3→'A'`, `6/7/8→'B'`, `11/12/13→'C'`, `'?'` en `81..87`), `discrimina_iva` (`letra == 'A'`), `total_paid`, `balance_due` (`abs(total)`), `payment_status`.
* **`InvoiceItem`** (`BaseModel` soft-delete): `producto_codigo` (inmutable), `producto_nombre` (editable), `cantidad` (4 dec.), `precio_unitario` (16,6 dec., migración `0004`), `descuento`, `subtotal`, `alicuota_iva`, `monto_iva`, `total`, `numero_linea`. Propiedades: `cantidad_display`, `precio_unitario_con_iva`, `subtotal_con_iva`.
* **`InvoiceAdmin`** (`admin.py`): `InvoiceItemInline` solo lectura; `has_delete_permission` bloquea `autorizada` (RG 2485/2008) y exige `is_superuser` en el resto.
* **Normativa A vs B/C (Art. 39 Ley de IVA, RG 1415/5003, contexto Ley 27.743):** Factura A discrimina IVA (9 col. PDF; `27/21/10.5/5/2.5/0%`). Factura B/C omite discriminación (7 col. PDF c/IVA) e imprime *"RÉGIMEN DE TRANSPARENCIA FISCAL AL CONSUMIDOR"* con el texto del Art. 39 e *"I.V.A. Contenido Estimado (Informativo)"* (replicado en `invoice_detail.html`).

## ⚡ Servicios Críticos (`services.py`), Tareas (`tasks.py`) y PDF (`pdf.py`)
`MAPA_CONDICION_IVA_AFIP = {'RI': 1, 'EX': 4, 'CF': 5, 'MONO': 6, 'NR': 7}`.

* `facturar_venta(sale, user, tipo_comprobante=None, async_emission=True, item_overrides=None)`: `@transaction.atomic` + `Sale.select_for_update()`; valida `can_be_invoiced()`, `payment_method`, factura previa `[1, 6]` y emisor != receptor (10069), sincroniza IVA, aplica `item_overrides`/`display_name`, crea `Invoice`/`Comprobante` (`borrador`/`BORRADOR`) y despacha `emitir_comprobante_async.delay` (antes del commit externo) o sync. Ver [afip_integration](docs/afip_integration.md).
* `crear_factura_directa(data, user, emitir_arca=True, async_emission=True)`: `with transaction.atomic()`; crea `Sale(status='delivered')` con `ROUND_HALF_UP` y paridad `Sale._cached_*`, descuenta stock (`InventoryService.decrease_stock_from_sale`), valida crédito con `Customer.select_for_update()` (o crea `Payment` inmediato sin `invoice_id` en `borrador`) y emite fuera de la transacción. Ver [afip_integration](docs/afip_integration.md).
* `emitir_nota_credito_standalone(data, user, emitir_arca=True, async_emission=True)`: `with transaction.atomic()`; emite NC A (`3`, `CbtesAsoc` obligatorio) o NC B (`8`, opcional) sin tocar stock, acredita `Payment(method='credit_note')` vía `PaymentService.registrar_credito_nc_standalone` antes de ARCA y despacha emisión. Ver [afip_integration](docs/afip_integration.md).
* `reintentar_factura(invoice_id)`: reintenta sincrónicamente en ARCA facturas `borrador`/`rechazada` con `comprobante_arca`.
* `anular_factura_y_venta(invoice_id, user)`: `@transaction.atomic` + `Invoice.select_for_update()`; emite NC sincrónica (`MAPA_NC`: `1→3`, `6→8`, `81→85`, `82→86`, `83→87`) con `Invoice` negativo, marca `anulada`, invoca `cancel_sale` y `PaymentService.handle_credit_note_impact` (excepciones logueadas). Ver [afip_integration](docs/afip_integration.md).
* `register_manual_ticket(sale, user, punto_venta, numero_ticket, tipo_comprobante)`: `with transaction.atomic()`; registra tiques físicos `81/82/83` directo en `autorizada` (`comprobante_arca=None`, sin `InvoiceItem`), valida duplicados `[1, 6, 81, 82, 83]` y marca `Sale.fiscal_status='authorized'`.
* `get_next_ticket_number(punto_venta, tipo_comprobante)`: sugiere `Max('numero_secuencial') + 1` para tiques manuales (`81/82/83`, `comprobante_arca__isnull=True`).
* `_actualizar_post_autorizacion(invoice, comprobante, resultado_arca)`: helper de propagación sync a `Invoice` y `Sale` (en async propagan `afip/tasks.py` y `afip/signals.py`).
* `send_invoice_email_task(self, invoice_id, recipient_email)` (`bills/tasks.py`): `@shared_task(max_retries=3)` en **cola Celery default** (no `afip`), adjunta `generate_invoice_pdf` y es monitoreada cada 6 h por `sales.tasks.check_failed_notifications_task`.
* `generate_invoice_pdf(invoice)` (`bills/pdf.py`): genera A4 triplicado ReportLab (RG 2485, logo SVG `svglib`, QR RG 4291 `qrcode`, Code 128 CAE).

## 🌐 Vistas y APIs
### REST API (`api/urls/bill_urls.py`, `app_name='bills_api'`) — `can_manage_bills`
Base URL: `/api/v1/bills/` (`InvoiceViewSet`, `AuditMixin`, `ModulePermission`, `InvoiceFilter`; omite `PUT`/`PATCH`/`DELETE`):
* `GET /api/v1/bills/` - listado paginado (`InvoiceListSerializer`).
* `GET /api/v1/bills/{id}/` - detalle (`InvoiceDetailSerializer`; omite `motivo` y `observaciones_afip`).
* `POST /api/v1/bills/facturar/` - factura venta existente (`FacturarVentaSerializer`, `item_overrides`).
* `POST /api/v1/bills/directa/` - factura directa desde cero (`DirectInvoiceCreateSerializer`).
* `POST /api/v1/bills/nota-credito/` - Nota de Crédito standalone (`CreditNoteCreateSerializer`).
* `POST /api/v1/bills/{id}/send_email/` - encola `send_invoice_email_task`.

### Vistas Web (`web/urls/urls_web.py`, `app_name='bills_web'`)
Base URL: `/bills/` (`can_manage_bills`, salvo excepciones):
* `GET /bills/facturas/` - listado paginado `25` (`InvoiceListView`).
* `GET/POST /bills/facturas/nueva/` - factura directa Alpine.js (`InvoiceCreateView`; `pricelists` activas; `POST` fuerza `emitir_arca=True, async_emission=True`).
* `GET/POST /bills/nota-credito/nueva/` - NC standalone Alpine.js (`CreditNoteCreateView`).
* `GET /bills/facturas/<int:pk>/` - detalle A vs B (`InvoiceDetailView`; polling si `borrador`).
* `GET /bills/facturas/<int:pk>/pdf/` - descarga privada `attachment` (`autorizada`/`anulada`).
* `GET /bills/facturas/publico/<uuid:uuid>/pdf/` - descarga **pública** `inline` por UUID (`autorizada`/`anulada`).
* `POST /bills/facturas/<int:pk>/enviar-email/` - encola email (`invoice_send_email`).
* `POST /bills/facturas/<int:pk>/reintentar/` - reintento síncrono (`invoice_retry`).
* `POST /bills/facturas/<int:pk>/anular/` - anulación con NC (`invoice_cancel`).
* `GET /bills/facturas/<int:pk>/status-api/` - JSON polling cada `2.5s`, máx. `120` intentos (`_invoice_polling.html`).
* `GET /bills/clientes/<int:customer_id>/facturas/` - últimas 50 autorizadas `1/6/81/82/83` (`CbtesAsoc`).
* `GET /bills/productos/buscar/` - búsqueda multi-término (`only()`, máx. `25`, incluye `price` y `cost`); compartida con `can_manage_sales`.

*(UX: `invoice_retry`, `invoice_cancel`, `invoice_send_email` e `invoice_public_pdf` se invocan hoy desde `templates/sales/partials/_factura_panel.html` y `templates/sales/sale_detail.html`, no desde `templates/bills/invoice_detail.html`.)*

## 📝 Documentación de Detalle (`docs/`) y Tests
* [Integración Fiscal y Notas de Crédito](docs/afip_integration.md): flujo async/sync, propagación dual, facturación directa, NC standalone, tiques manuales y anulación.
* **Tests (`bills/tests/`, `49` `def test_`, solo bajo pedido en Docker `web`):** `test_api.py` (`3`), `test_e2e_billing_flow.py` (`4`), `test_services.py` (`25`, incl. stub `test_facturar_venta_ya_facturada_lanza_error`), `test_web.py` (`17`).
