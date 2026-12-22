---
type: app
domain: sales
app: sales
status: active
updated: 2026-12-22
summary: "Ciclo comercial Quote → Sale, mostrador offline-first PWA, cálculo bidireccional en QuoteItem, snapshot COGS, tickets fiscales, PDF/Excel y monitoreo de emails."
tags: [obsidian/app, domain/sales]
---

# 📦 Módulo Sales — Cerebro Local

> **Mapa neuronal:** **Docs internas:** [price_calculation](docs/price_calculation.md) · [sync_architecture](docs/sync_architecture.md) · [cogs_and_cost_management](docs/cogs_and_cost_management.md) | **Módulos relacionados:** [common](../common/README.md) · [core](../core/README.md) · [products](../products/README.md) · [customers](../customers/README.md) · [inventory](../inventory/README.md) · [payments](../payments/README.md) · [bills](../bills/README.md) · [reports](../reports/README.md) · [static](../static/README.md)
> **Flujos transversales (local):** `_COMMUNITY_Quote to Sale Lifecycle.md` · `_COMMUNITY_PWA Offline Sync and Conflict Resolution.md` · `_COMMUNITY_Pricing Lists and Bidirectional Calculation.md` · `_COMMUNITY_Electronic Invoicing and Credit Notes.md` · `_COMMUNITY_Checking Account and Payment Allocations.md` · `_COMMUNITY_Inventory Stock and Physical Count.md` · `_COMMUNITY_Financial PnL CashFlow and Snapshots.md`

## 🎯 Propósito
El módulo `sales` gestiona el ciclo comercial completo de **Bulonera Alvear**: creación y seguimiento de presupuestos (`Quote` / `QuoteItem`), conversión transaccional a ventas (`Sale` / `SaleItem` / `QuoteConversion`), despacho y control de estados logísticos, emisión de tickets/facturas delegada a `bills`, exportación de reportes (PDF Clase 'X' y Excel), notificaciones asíncronas por email y sincronización offline-first para mostrador PWA.

## 🔗 Dependencias y Grafo
* **Consume de:**
  * [`common`](../common/README.md) (`BaseModel`, `ModulePermission`, `AuditMixin`, `OwnerQuerysetMixin`, `audit_log`, `generate_document_number`, `format_quantity`, `get_company_info`)
  * [`core`](../core/README.md) (`User`, `NotificationService.notify_quote_converted`)
  * [`customers`](../customers/README.md) (`Customer`, `CustomerSegment`, `CuentaCorrienteService.validar_credito_para_venta`)
  * [`products`](../products/README.md) (`Product`, `cost`/`current_cost`, `price`)
  * [`inventory`](../inventory/README.md) (`InventoryService.decrease_stock_from_sale`, `revert_stock_from_cancelled_sale`)
  * [`payments`](../payments/README.md) (`PaymentAllocation`, `PaymentService.recalculate_sale_payment_status`)
  * [`bills`](../bills/README.md) (`facturar_venta`, `register_manual_ticket`, `bills.pdf._fmt`)
  * [`reports`](../reports/README.md) (`FinancialSnapshot` invalidation desde `update_sale_item_costs`)
* **Es consumido por:**
  * [`inventory`](../inventory/README.md) (descuento y reversión de stock vinculados a `Sale`)
  * [`payments`](../payments/README.md) (imputación de cobros en `PaymentAllocation` y recálculo de `payment_status`)
  * [`bills`](../bills/README.md) (emisión de `Invoice`, Notas de Crédito y tickets fiscales tipos 81/82/83)
  * [`reports`](../reports/README.md) (`ProfitAndLossService`, `SalesKPIService`, `QuoteKPIService`)

## 🛠️ Modelos Clave (`models.py`)
Todos los modelos heredan de `BaseModel` (`common.models`, con `SoftDeleteManager`):
* **`Quote`**: Presupuesto pre-venta con `uuid` (enlace público), `number` (`PRES-YYYYMMDD-XXXXX`), `valid_until`, datos walk-in, flags de distribución (`is_printed`, `sent_via_wa`, `sent_via_email`), descuentos globales (`global_discount_type/value/reason`, `customer_segment_discount`) y totales cacheados (`_cached_*`). Expone `customer_display`, `customer_cuit_display`, `customer_iva_condition_display`, `customer_address_display`, `customer_phone_display`, `customer_email_display`, `seller_display`, `total_discounts`, `is_editable()` (`draft`, `sent`) y `can_be_converted()` (`accepted` y `valid_until >= hoy`).
* **`QuoteItem`**: Renglón de presupuesto con `producto_nombre_override` (`display_name`), `quantity_display` y **cálculo bidireccional exclusivo** (`calculation_mode`: `price_to_total` / `total_to_price` / `manual`, `target_total`, `smart_recalculate()`, `_calculate_unit_price_from_total()`, `clean()`). Detalle matemático en [price_calculation](docs/price_calculation.md).
* **`Sale`**: Venta comercial con `number` (`VTA-YYYYMMDD-XXXXX`), 3 máquinas de estado independientes (`status`, `payment_status`, `fiscal_status`), `payment_method` (`cash`, `debit_card`, `credit_card`, `transfer`, `check`, `account`, `other`), `is_credit_sale`, `stock_reserved_at` / `stock_reserved_by`, campos de sincronización PWA (`sync_status`, `local_id` con `UniqueConstraint` condicional `unique_local_id`, `version`, `sync_*`, `conflict_resolution`, `conflict_data`) y propiedades `total_paid`, `balance_due`, `total_cost`, `gross_profit`, `is_editable()` (`draft`), `can_be_invoiced()` (`confirmed`/`delivered` y `fiscal_status` en `not_required`/`pending`).
* **`SaleItem`**: Renglón de venta (sin `calculation_mode` ni `target_total`) con `producto_nombre_override` (`display_name`), `quantity_display`, snapshot histórico `unit_cost` (`Decimal(16, 6)`) y ganancia `profit`. Detalle en [cogs_and_cost_management](docs/cogs_and_cost_management.md).
* **`QuoteConversion`**: Trazabilidad 1:1 (`quote`, `sale`, `converted_at`, `converted_by`, `original_quote_data`, `modifications`).

## ⚡ Servicios Críticos (`services.py`)
Toda la lógica transaccional vive en funciones atómicas con bloqueos pesimistas (`select_for_update()`):
* `convert_quote_to_sale(quote, user, modifications=None)`: Bloquea `Quote`, valida `can_be_converted()`, hereda datos walk-in y `producto_nombre_override`, aplica descuento automático `customer.get_effective_discount()` si el presupuesto no tenía descuento global explícito, prioriza `quote_item.unit_cost` (fallback a `product.cost`/`current_cost`), crea `QuoteConversion`, marca `quote.status='converted'` y dispara `NotificationService.notify_quote_converted`.
* `confirm_sale(sale, user)`: Bloquea `Sale`, valida `status == 'draft'`, ítems y `balance_due >= 0`. Si `payment_method == 'account'`, bloquea `Customer` y valida cupo con `CuentaCorrienteService.validar_credito_para_venta`. Marca `status='confirmed'`, `confirmed_at` e `is_credit_sale`.
* `move_sale_status(sale, user, new_status, delivery_notes=None)`: Avanza estrictamente `confirmed → in_preparation → ready → delivered` con lock en `Sale`. Al pasar a `ready`, llama a `InventoryService().decrease_stock_from_sale(locked_sale)`; al pasar a `delivered`, registra timestamp, autor y notas en `internal_notes`.
* `cancel_sale(sale, user, reason)`: Anula ventas no `delivered`/`cancelled` con lock en `Sale`. Si estaba en `ready`, revierte stock vía `InventoryService().revert_stock_from_cancelled_sale`; luego realiza soft-delete de `PaymentAllocation` activas y ejecuta `PaymentService.recalculate_sale_payment_status`.
* `update_sale_item_costs(sale, items_cost_data, user, reason="")`: Exclusivo para `admin`, `manager` o `superuser`. Bloquea `Sale` y `SaleItem`, cuantiza a 6 decimales, audita el diff en `Sale.internal_notes` (motivo sanitizado máx. 255 chars) e invalida `FinancialSnapshot(type='pnl_monthly')`. Ver [cogs_and_cost_management](docs/cogs_and_cost_management.md).

## 📐 Signals (`signals.py`)
* `assign_quote_number` / `assign_sale_number` (`pre_save`): Generan `PRES-YYYYMMDD-XXXXX` y `VTA-YYYYMMDD-XXXXX` vía `common.utils.generate_document_number` cuando `number` está vacío.
* `update_quote_totals` / `update_sale_totals` (`post_save`, `post_delete` en ítems): Recalculan `_cached_subtotal`, `_cached_discount`, `_cached_tax` y `_cached_total` incluyendo descuentos globales porcentuales o fijos (`ROUND_HALF_UP`).

## ⚙️ Tareas Asíncronas (`tasks.py`), PDF/Excel y Admin
* **`send_quote_email_task(quote_id, recipient_email=None)`**: Tarea Celery (`max_retries=3`, `default_retry_delay=60`, `soft_time_limit=90`, `time_limit=120`) que genera el PDF en memoria con `generate_quote_pdf` y envía el adjunto por correo.
* **`check_failed_notifications_task()`**: Tarea registrada como `sales.check_failed_notifications` en `CELERY_BEAT_SCHEDULE` (`crontab(hour='*/6')`). Consulta `django_celery_results.models.TaskResult` (`FAILURE` en últimas 24h) para `sales.tasks.send_quote_email_task` y `bills.tasks.send_invoice_email_task`, y alerta a `ADMINS` vía `mail_admins`.
* **PDF (`utils.py`):** `generate_quote_pdf(quote)` renderiza comprobante Clase 'X' en A4 con ReportLab (`"DOCUMENTO NO VÁLIDO COMO FACTURA"`), usando `item.display_name` (con escape XML y orden en memoria para preservar `prefetch_related`).
* **Excel (`web/views/export_views.py`):** `sale_list_export` y `quote_list_export` exportan los listados filtrados a `.xlsx` con `openpyxl` (soportan `?detail=1` para desglose por ítem y restringen a registros propios si no es privilegiado).
* **Django Admin (`admin.py`):** `QuoteAdmin` (`QuoteItemInline`), `SaleAdmin` (`SaleItemInline` con `unit_cost` y `profit` read-only) y `QuoteConversionAdmin` (solo lectura).

## 🧰 Comandos de Gestión COGS (`management/commands/`)
Runbook detallado en [cogs_and_cost_management](docs/cogs_and_cost_management.md):
* `audit_cogs`: Verifica `SaleItem` con `unit_cost=0` en ventas `confirmed`/`delivered`.
* `diagnose_unit_cost`: Cuantifica ventas, ítems y revenue afectados por `unit_cost=0` o `NULL`.
* `backfill_unit_cost [--dry-run]`: Propaga `Product.cost` hacia ítems sin costo.

## 🛡️ Seguridad, Serializers y Filtros
* **Permisos API:** `QuoteViewSet` exige `can_manage_quotes`; `SaleViewSet` y `SyncViewSet` exigen `can_manage_sales`. `OwnerQuerysetMixin` limita visibilidad a registros propios salvo roles privilegiados.
* **Mass Assignment (`api/serializers.py`):** `QuoteCreateSerializer` y `SaleCreateSerializer` validan `is_editable()`, exigen cliente o nombre, bloquean listas de ítems vacías en `update()` y aplican `_handle_new_customer` + `_apply_default_customer_discount`. `SaleItemSerializer` expone `margin_percentage` calculado.
* **Filtros API (`api/filters.py`):**
  * `SaleFilter`: `date_from`, `date_to`, `customer`, `customer_name`, `total_min`, `total_max`, `status`, `origin` (`direct`|`converted`), `has_invoice`. (`SaleViewSet` también soporta `?unsynced_only=true`.)
  * `QuoteFilter`: `date_from`, `date_to`, `customer`, `customer_name`, `status`, `channel` (`printed`|`wa`|`email`).
* **Sincronización PWA (`api/views/sync_views.py`):** Reutiliza `api.throttling.SyncThrottle` (`50/hour`, `scope='sync'`), aislamiento anti-IDOR (`created_by=request.user`), tolerancia de precios `PRICE_TOLERANCE = Decimal('0.05')` y exclusión de `status` en `client_wins`. Detalle en [sync_architecture](docs/sync_architecture.md).
* **Control de Versiones (`Sale.save`):** `version` solo incrementa al modificar campos de negocio (ignora `_cached_*` y `sync_*`).
* **Caché de Estadísticas:** `SaleViewSet.stats` cachea respuestas en Redis por 5 minutos (`sales_stats_{user_id}_{date_from}_{date_to}`).

## 🌐 Vistas y APIs

### REST API (`api/urls/sales_urls.py`)
Base URL: `/api/v1/sales/` (namespace `sales_api`)

* **Presupuestos (`QuoteViewSet` — `/quotes/`):**
  * `GET / POST /quotes/` · `GET / PUT / PATCH / DELETE /quotes/{id}/` (`DELETE` solo `draft`)
  * `POST /quotes/{id}/send/` · `POST /quotes/{id}/send_email/` (encola `send_quote_email_task`)
  * `POST /quotes/{id}/mark_as_printed/` · `POST /quotes/{id}/mark_as_wa_sent/`
  * `POST /quotes/{id}/accept/` · `POST /quotes/{id}/reject/` · `POST /quotes/{id}/convert/`
  * `GET /quotes/{id}/pdf/` *(PDF real descargable `attachment` vía `generate_quote_pdf` + `PassthroughPDFRenderer`; `UserRateThrottle` + `BurstThrottle`)*
  * `GET /quotes/by_customer/?customer_id=...` · `GET /quotes/stats/` *(`UserRateThrottle` + `BurstThrottle`)*
* **Ventas (`SaleViewSet` — `/sales/`):**
  * `GET / POST /sales/` · `GET / PUT / PATCH / DELETE /sales/{id}/` (`PUT/PATCH/DELETE` solo `draft`)
  * `POST /sales/{id}/confirm/` · `POST /sales/{id}/cancel/` · `POST /sales/{id}/move_status/`
  * `POST /sales/{id}/register_ticket/` (delega a `bills.services.register_manual_ticket`, tipos `81`/`82`/`83`)
  * `GET /sales/pending_payment/` · `GET /sales/stats/` *(caché 5 min; `UserRateThrottle` + `BurstThrottle`)*
* **Sincronización PWA (`SyncViewSet` — `/sync/`):**
  * `POST /sync/upload/` · `GET /sync/pending/?limit=50` · `POST /sync/retry/` · `POST /sync/resolve/` · `GET /sync/status/{sale_id}/` (PK entero)

### Vistas Web (`web/urls/urls_web.py`)
Base URL: `/sales/` (namespace `sales_web`). Templates en `templates/sales/` (`dashboard.html`, `quote_list.html`, `quote_form.html`, `quote_detail.html`, `quote_print.html`, `quote_public.html`, `sale_list.html`, `sale_form.html`, `sale_detail.html`, `partials/_factura_panel.html`, `partials/_share_document_modal.html`).

* **Dashboard:** `GET /sales/` (`sales_dashboard`)
* **Presupuestos:** `GET /sales/presupuestos/` · `GET /sales/presupuestos/export/` (`?detail=1`) · `GET /sales/presupuestos/nuevo/` · `GET /sales/presupuestos/<pk>/` · `GET /sales/presupuestos/<pk>/editar/` · `GET /sales/presupuestos/<pk>/imprimir/` · `GET /sales/presupuestos/publico/<uuid>/` · `GET /sales/presupuestos/publico/<uuid>/pdf/`
* **Acciones Presupuesto (POST):** `/sales/presupuestos/<quote_pk>/convertir/` · `/sales/presupuestos/<pk>/enviar/` · `/sales/presupuestos/<pk>/enviar-email/` · `/sales/presupuestos/<pk>/aceptar/` · `/sales/presupuestos/<pk>/rechazar/`
* **Ventas:** `GET /sales/ventas/` · `GET /sales/ventas/export/` (`?detail=1`) · `GET /sales/ventas/nueva/` · `GET /sales/ventas/<pk>/`
* **Acciones Venta (POST):** `/sales/ventas/<pk>/confirmar/` · `/sales/ventas/<pk>/cancelar/` · `/sales/ventas/<pk>/mover-estado/` · `/sales/ventas/<pk>/editar-costos/` · `/sales/ventas/<pk>/facturar/` (`item_overrides`) · `/sales/ventas/<pk>/registrar-ticket/`

## 🔎 Mapa Rápido de Símbolos (`codebase-memory-mcp`)
En `search_graph`, usar `file_pattern` con **glob** (ej. `"sales/services.py"`, `"sales/*"`):
* Modelos: `Quote`, `QuoteItem`, `Sale`, `SaleItem`, `QuoteConversion` (`file_pattern="sales/models.py"`)
* Servicios: `convert_quote_to_sale`, `confirm_sale`, `move_sale_status`, `cancel_sale`, `update_sale_item_costs` (`file_pattern="sales/services.py"`)
* API & Filtros: `QuoteViewSet`, `PassthroughPDFRenderer`, `SaleViewSet`, `SyncViewSet`, `SaleFilter`, `QuoteFilter`, `QuoteCreateSerializer`, `SaleCreateSerializer` (`file_pattern="sales/api/*"`)
* Async & Exports: `send_quote_email_task`, `check_failed_notifications_task`, `generate_quote_pdf`, `sale_list_export`, `quote_list_export` (`file_pattern="sales/*"`)

## 📝 Documentación de Detalle (`docs/`)
* [Cálculo Bidireccional de Precios](docs/price_calculation.md): Fórmulas en `QuoteItem` y descuento automático por cliente/segmento.
* [Arquitectura de Sincronización Offline](docs/sync_architecture.md): Protocolo de colas, HTTP 200 por lote, 8 validaciones y resolución de conflictos.
* [Gestión de Costos y COGS](docs/cogs_and_cost_management.md): `SaleItem.unit_cost`, `update_sale_item_costs`, invalidación `FinancialSnapshot` y comandos COGS.
