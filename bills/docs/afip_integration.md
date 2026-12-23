---
type: architecture
domain: bills
apps: [bills, afip, sales, payments, inventory]
status: active
updated: 2026-12-23
summary: "Integración fiscal ARCA/AFIP desde bills: emisión async/sync, propagación dual tasks+signals, facturación directa, NC standalone, tiques y anulación."
tags: [obsidian/architecture, domain/bills]
---

# ⚖️ Integración Fiscal (AFIP / ARCA) y Notas de Crédito

> **Mapa neuronal:** **Módulo:** [bills](../README.md) | **Relacionados:** [afip](../../afip/README.md) · [wsaa_soap_protocol](../../afip/docs/wsaa_soap_protocol.md) · [sales](../../sales/README.md) · [payments](../../payments/README.md) · [inventory](../../inventory/README.md)

Este documento detalla la integración fiscal de **BULONERA ERP** entre `bills`, `afip`, `sales`, `inventory` y `payments`, cubriendo emisión electrónica, propagación de estados, facturación directa, notas de crédito standalone, tiques manuales y anulación automática.

---

## 🔄 Flujo de Facturación Electrónica (Celery Async / Sync)

La autorización ante ARCA puede sufrir latencias o caídas temporales; por defecto se despacha en modo **asíncrono** sobre la cola Celery `afip` (definida en `afip/tasks.py`, **no** en `bills/tasks.py`):

```mermaid
flowchart TD
    A["Venta Confirmada / Directa"] --> B["facturar_venta / crear_factura_directa"]
    B --> C["Crear Invoice (borrador) + InvoiceItems"]
    B --> D["Crear Comprobante AFIP (BORRADOR, numero=Max+1)"]
    B --> E{"async_emission?"}

    E -->|"Sí"| F["Celery cola afip: afip.tasks.emitir_comprobante_async"]
    E -->|"No"| G["FacturacionService.emitir_comprobante (sync)"]

    F --> H["AFIP / ARCA WSFEv1"]
    G --> H

    H --> I{"ARCA Autoriza?"}
    I -->|"Sí: CAE otorgado"| J["afip/tasks.py + afip/signals.py (async)<br/>o _actualizar_post_autorizacion (sync)"]
    I -->|"No: Rechazo"| K["Invoice: rechazada + observaciones_afip<br/>Sale: fiscal_status=rejected"]

    J --> L["Invoice: autorizada (CAE, numero definitivo)<br/>Sale: fiscal_status=authorized"]
    F -.->|"PENDIENTE > 10 min"| R["afip.reconciliar_comprobantes_pendientes<br/>(marca RECHAZADO cada 15 min)"]
```

### 1. Preparación y Validación Local (`bills/services.py::facturar_venta`)
Antes de crear registros o contactar a ARCA:
*   Toma lock pesimista sobre `Sale` (`select_for_update()`) dentro de `@transaction.atomic`.
*   Verifica `sale.can_be_invoiced()`, existencia de `sale.payment_method` y ausencia de factura previa (`tipo_comprobante__in=[1, 6]`).
*   Intenta sincronizar la condición fiscal del cliente vía `customers.services.sincronizar_condicion_iva` (con fallback al valor local ante errores).
*   Valida que `cliente_cuit != str(config.empresa_cuit)` (evita error ARCA `10069`).
*   Aplica `item_overrides` (o `item.display_name`) preservando `producto_codigo` inmutable.
*   *(Nota de concurrencia: en `facturar_venta`, el `.delay()` hacia Celery se invoca dentro de la transacción `@transaction.atomic` externa antes del commit, a diferencia de `crear_factura_directa` y `emitir_nota_credito_standalone` que emiten fuera de `with transaction.atomic()`.)*

### 2. Propagación de Estado y Reconciliación
*   **Modo asíncrono:** `afip/tasks.py::emitir_comprobante_async` y `afip/signals.py::sync_comprobante_estado` (`post_save` sobre `afip.Comprobante`) actualizan `Invoice` (`estado_fiscal`, `cae`, `cae_vencimiento`, `number`, `numero_secuencial`, `observaciones_afip`) y `Sale.fiscal_status`. En la web, `invoice_detail.html` incluye `partials/_invoice_polling.html` (consulta `invoice_status_api` cada `2.5s` mientras `estado_fiscal == 'borrador'`).
*   **Modo sincrónico:** `bills/services.py::_actualizar_post_autorizacion` sincroniza `Invoice` y `Sale` cuando ARCA autoriza.
*   **Reconciliación periódica:** `afip/tasks.py::reconciliar_comprobantes_pendientes` (Celery Beat cada `15` min) detecta comprobantes `PENDIENTE` por más de `10` minutos y los marca como `RECHAZADO` (junto con `Invoice.estado_fiscal='rechazada'` y `Sale.fiscal_status='rejected'`) para revisión manual; no consulta remotamente a ARCA.

### 3. Mapeo Impositivo y Tipo de Comprobante
Definido en `bills/services.py::MAPA_CONDICION_IVA_AFIP` ([bills/services.py](../services.py#L26-L32)) y `afip/utils/fiscal_utils.py`:
*   **Condición del IVA Receptor (`CondicionIVAReceptorId`):**
    *   `RI` (Responsable Inscripto) → Código `1`
    *   `EX` (Exento) → Código `4`
    *   `CF` (Consumidor Final) → Código `5`
    *   `MONO` (Monotributista) → Código `6`
    *   `NR` (No Responsable) → Código `7`
*   **Tipo de Comprobante (emisor Responsable Inscripto):**
    *   Cliente `RI` → Tipo `1` (Factura A)
    *   Cliente `MONO`, `CF`, `EX`, `NR` → Tipo `6` (Factura B)

---

## 🧾 Facturación Directa, NC Standalone y Tiques Manuales

*   **Facturación Directa ([`bills/services.py::crear_factura_directa`](../services.py#L695-L1042)):** crea una `Sale` en estado `delivered` (`SaleItem` con `producto_nombre_override` y `unit_cost`), redondea renglones con `ROUND_HALF_UP` y sincroniza `Sale._cached_*` para paridad exacta al centavo con `Invoice`. Descuenta stock vía `InventoryService().decrease_stock_from_sale`, valida crédito con `Customer.select_for_update()` si `payment_method == 'account'`, registra cobro automático vía `PaymentService.create_payment_with_allocations` si `is_paid and not is_credit` (sin `invoice_id` aún porque `invoice` está en `borrador`) y finalmente emite a ARCA.
*   **Nota de Crédito Standalone ([`bills/services.py::emitir_nota_credito_standalone`](../services.py#L1045-L1314)):** destinada a descuentos o bonificaciones sin devolución de stock ni cancelación de ventas. Emite NC A (`3`) para clientes `RI` (exigiendo `factura_referencia_id` autorizada del mismo cliente en `CbtesAsoc`) o NC B (`8`) para el resto (`CbtesAsoc` opcional). Acredita saldo a favor mediante `PaymentService.registrar_credito_nc_standalone()` dentro de la transacción, antes del llamado a ARCA.
*   **Tiques de Controlador Fiscal ([`bills/services.py::register_manual_ticket`](../services.py#L573-L692) y [`bills/services.py::get_next_ticket_number`](../services.py#L547-L570)):** registra comprobantes físicos (`81`, `82`, `83`) directo en `autorizada`, con `comprobante_arca=None` y sin generar `InvoiceItem`, validando duplicados en `[1, 6, 81, 82, 83]` y actualizando `Sale.fiscal_status='authorized'`.

---

## 🚫 Flujo de Anulación Automática (Nota de Crédito)

Cuando un operador anula una factura mediante [`bills/services.py::anular_factura_y_venta`](../services.py#L408-L545) (bloqueo pesimista sobre `Invoice` vía `select_for_update()`):

1.  **Mapeo de Contra-comprobante (`MAPA_NC`):**
    *   Factura A (`1`) → Nota de Crédito A (`3`)
    *   Factura B (`6`) → Nota de Crédito B (`8`)
    *   Tique Factura A (`81`) → Nota de Crédito Tique A (`85`)
    *   Tique Factura B (`82`) → Nota de Crédito Tique B (`86`)
    *   Tique a Consumidor Final (`83`) → Nota de Crédito Tique C (`87`)
2.  **Vinculación del Comprobante Asociado (`CbtesAsoc`):**
    Si `estado_fiscal == 'autorizada'`, genera un `Comprobante` de NC en estado `BORRADOR` copiando los `ComprobRenglon` originales y completando `cbte_asoc_tipo`, `cbte_asoc_pto_vta` y `cbte_asoc_numero`.
3.  **Emisión Sincrónica a ARCA:**
    La NC se emite de forma sincrónica vía `afip/services/facturacion_service.py::FacturacionService.emitir_comprobante`. Si ARCA la rechaza, se lanza excepción provocando rollback antes de alterar el estado local.
4.  **Reversión Local:**
    Si ARCA aprueba la NC:
    *   Se crea un `Invoice` de NC con montos negativos (`subtotal`, `descuento_total`, `neto_gravado`, `monto_iva`, `total`).
    *   La factura original pasa a `estado_fiscal='anulada'`.
    *   Se intenta cancelar la venta asociada (`cancel_sale`, devolviendo stock) y liberar alocaciones mediante `PaymentService.handle_credit_note_impact` (ambas llamadas envueltas en `try/except` con logging).
