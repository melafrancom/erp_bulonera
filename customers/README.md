---
type: app
domain: customers
app: customers
status: active
updated: 2026-12-03
summary: "CRM de clientes, segmentos, límites de crédito en cuenta corriente y sincronización impositiva contra Padrón ARCA."
tags: [obsidian/app, domain/customers]
---

# 📦 Módulo Customers — Cerebro Local

> **Mapa neuronal:** **Docs y tests:** [tax_sync_rules](docs/tax_sync_rules.md) · [tests/README](tests/README.md) | **Módulos relacionados:** [afip](../afip/README.md) · [sales](../sales/README.md) · [payments](../payments/README.md) · [bills](../bills/README.md) · [common](../common/README.md)
> **Flujos transversales (local):** `_COMMUNITY_Customer Tax and Padron ARCA Sync.md` · `_COMMUNITY_Checking Account and Payment Allocations.md` · `_COMMUNITY_Quote to Sale Lifecycle.md` · `_COMMUNITY_Pricing Lists and Bidirectional Calculation.md`

## 🎯 Propósito
El módulo `customers` centraliza el CRM (Customer Relationship Management) del ERP. Permite la administración integral de clientes (tanto personas físicas como jurídicas), su segmentación comercial, el control de límites de crédito para cuentas corrientes, plazos de pago y la integración directa con los padrones de la AFIP para la sincronización automática de la condición tributaria a partir del CUIT.

## 🔗 Dependencias y Grafo
*   **Consume de:**
    *   [`common`](../common/README.md) (para heredar de `BaseModel` y utilizar auditorías)
    *   [`afip`](../afip/README.md) (para invocar la consulta de constancia de inscripción en el padrón)
*   **Es consumido por:**
    *   [`sales`](../sales/README.md) (para asociar clientes a presupuestos y ventas de salón)
    *   [`bills`](../bills/README.md) (para discriminar el IVA y emitir comprobantes autorizados con CUIT válidos)
    *   [`payments`](../payments/README.md) (para registrar ingresos a la cuenta corriente del cliente)

## 🛠️ Modelos Clave
*   **`CustomerSegment`**: Clasificación del cliente (ej. "Mayorista", "Minorista", "VIP"). Define un color identificativo y un porcentaje de descuento base que se aplica automáticamente en presupuestos y ventas. Hereda de `BaseModel` (Soft-delete: Sí).
*   **`Customer`**: Datos del cliente, domicilio, contacto, límite de crédito (`credit_limit`), habilitación de cuenta corriente (`allow_credit`), modalidad de cuenta corriente (`account_modality`: `informal` o `formal`), condición tributaria ante el IVA y lista de precios asignada (`price_list` → `products.PriceList`). Posee el método `get_effective_discount()` que retorna la tasa de descuento mayor entre cliente y segmento. Hereda de `BaseModel` (Soft-delete: Sí, con liberación de CUIT mediante prefijo único garantizado `D<id:010d>`).
*   **`CustomerNote`**: Notas y comentarios importantes para el seguimiento de la relación comercial con el cliente. Hereda de `BaseModel` (Soft-delete: Sí).

## ⚡ Servicios Críticos (`services.py`)
*   `sincronizar_condicion_iva(customer)`: Delega en `afip.services.padron_service.consultar_padron_afip` para consultar el Padrón ARCA. Actualiza `tax_condition` local preservando la protección contra degradación accidental a Consumidor Final (`RI`, `MONO`, `EX`), registra logs solo con `customer_id` (sin PII) y atribuye el `AuditLog` resultante al sistema (`user=None`) sin alterar `customer.updated_by` en BD ni en memoria.
*   `CuentaCorrienteService`: Orquestador central de la cuenta corriente (optimizado con consultas SQL agregadas `annotate(Sum(Case(When(...))))` para evitar N+1 queries):
    *   `calcular_deuda_total(customer)`: Suma de saldos pendientes de ventas a crédito no canceladas.
    *   `calcular_credito_disponible(customer)`: Límite de crédito menos la deuda actual.
    *   `validar_credito_para_venta(customer, monto)`: Pre-check de factibilidad de crédito.
    *   `refacturar_venta_a_precio_actual(sale, user)`: Modalidad informal — actualiza renglones de ventas entregadas a precios vigentes de catálogo antes de emitir la factura.
    *   `get_estado_cuenta(customer)`: Métricas consolidadas y reporte de antigüedad/aging (0-30d, 31-60d, 61-90d, +90d).
    *   `get_account_statement(customer, date_from, date_to)`: Construye el cronograma del Mayor de Movimientos utilizando resolución canónica `reverse()` de URLs (`sales_web:sale_detail` y `payments_web:payment_detail`), garantizando trazabilidad sin 404 al navegar hacia las operaciones.

## 🛡️ Reglas de Seguridad y Control de Acceso
*   **Permisos de Gestión Canónicos (`@permission_required('can_manage_customers')`)**: Las vistas web mutantes (`customer_create`, `customer_edit`, `customer_delete`, `customer_import`, `customer_export`, `customer_refacturar_sale`) retornan HTTP 403 `PermissionDenied` ante usuarios sin permisos asignados (ej: rol `viewer`).
*   **Ciclo Seguro Soft-Delete & Restore**: El soft-delete libera el CUIT mediante mangling con prefijo determinista único `D<id:010d>_` para no bloquear re-creaciones. Al restaurar un cliente archivado, se valida previamente la unicidad del CUIT original contra registros activos, impidiendo duplicaciones o `DataError` por colisión de clave única.
*   **Bloqueo Concurrente en Refacturación**: `refacturar_venta_a_precio_actual` aplica `select_for_update()` a nivel de fila y valida que la venta sea informal y no haya sido previamente autorizada en ARCA.

## 🌐 Vistas y APIs

### REST API (`api/urls/`)
Base URL: `/api/v1/customers/`
*   `GET /api/v1/customers/` - Listado y filtrado de clientes (protegido con `OwnerQuerysetMixin` para aislamiento por usuario).
*   `POST /api/v1/customers/` - Registrar nuevo cliente (ejecuta validaciones de CUIT, `full_clean` y registra `created_by=request.user` mediante `AuditMixin`).
*   `POST /api/v1/customers/{id}/sync_tax/` - Forzar la sincronización impositiva contra la AFIP.
*   `GET /api/v1/customers/{id}/credit/` - Dashboard REST de estado de cuenta corriente, deuda y aging report.
*   `POST /api/v1/customers/{id}/refacturar_sale/` - Refacturar venta informal a precios vigentes de catálogo (requiere permiso `can_manage_sales` o rol admin/manager).

### Vistas Web (`web/urls/`)
*   `GET /customers/` - Panel principal de administración y ABM de clientes.
*   `GET /customers/{id}/` - Detalle completo del cliente (Ficha General), con notas, historial y barra de solapas de navegación directa.
*   `GET /customers/{id}/credit/` - Dashboard visual de estado de cuenta corriente, deuda y aging report, con enlaces clicables a ventas pendientes (`sales_web:sale_detail`) y botón de acceso directo "Ver".
*   `GET /customers/{id}/statement/` - Mayor de Cuentas Corrientes con cronograma interactivo de Debe/Haber, enlaces directos a comprobantes con tooltips (`title`), saldo acumulado y exportación en Excel/PDF.
*   `GET/POST /customers/{id}/credit/refacturar/{sale_id}/` - Vista de confirmación y ejecución para refacturar venta informal a precios actualizados (`customer_refacturar_confirm.html`).
*   `POST /customers/import/` - Importación masiva desde plantilla Excel (requiere permiso `can_manage_customers` y ejecuta validaciones del modelo por fila).
*   `GET /customers/export/` - Exportación de padrón a Excel (requiere permiso `can_manage_customers`; rol `viewer` restringido).

## 🛠️ Comandos de Gestión (`management/commands/`)
*   `python manage.py backfill_cuenta_corriente [--dry-run]`: Comando de reparación en caliente de datos históricos de cuenta corriente. Auto-asigna `Payment.customer` desde las alocaciones activas y marca `is_credit_sale=True` en ventas a cuenta corriente que carecían del flag.

## 📝 Documentación de Detalle
*   [Sincronización Fiscal de Clientes y Protección del IVA](docs/tax_sync_rules.md): Detalla la lógica de sincronización con la AFIP, validaciones de CUIT (checksum) y la regla de protección de IVA local.
