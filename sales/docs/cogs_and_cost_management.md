---
type: architecture
domain: sales
apps: [sales, products, reports]
status: active
updated: 2026-12-22
summary: "Ciclo de vida del snapshot de costos (SaleItem.unit_cost), edición retroactiva auditada y runbook COGS."
tags: [obsidian/architecture, domain/sales]
---

# 💸 Gestión de Costos, Snapshot COGS y Auditoría (`sales`)

> **Mapa neuronal:** **Módulo:** [sales](../README.md) · [price_calculation](price_calculation.md) · [sync_architecture](sync_architecture.md) | **Relacionados:** [products](../../products/README.md) · [reports](../../reports/README.md)

Este documento describe cómo **BULONERA ERP** captura, protege y corrige el costo unitario histórico (`SaleItem.unit_cost`) para calcular la ganancia bruta de mostrador y el costo de mercadería vendida (COGS) en el cuadro de resultados (P&L).

---

## 🔄 Flujo del Ciclo de Costos (COGS)

```mermaid
flowchart LR
    PROD["Product.cost / current_cost<br/>(Costo de reposición)"] --> SNAP1["SaleCreateSerializer.create/update"]
    PROD --> SNAP2["convert_quote_to_sale()<br/>(prioriza quote_item.unit_cost)"]
    PROD --> SNAP3["SyncViewSet._sync_single_sale()<br/>(fallback product.current_cost)"]
    SNAP1 & SNAP2 & SNAP3 --> ITEM["SaleItem.unit_cost<br/>(Snapshot histórico inmutable)"]
    ITEM --> PROFIT["SaleItem.profit / Sale.total_cost / Sale.gross_profit"]
    ITEM -->|"Corrección gerencial"| EDIT["update_sale_item_costs()<br/>(POST /sales/ventas/pk/editar-costos/)"]
    ITEM -->|"Saneamiento masivo"| CMD["manage.py backfill_unit_cost"]
    EDIT --> AUDIT["Sale.internal_notes<br/>(timestamp, autor, diff, motivo)"]
    EDIT --> STALE["FinancialSnapshot(type='pnl_monthly')<br/>.is_stale = True"]
    STALE --> PNL["ProfitAndLossService (reports)"]
```

---

## 🎯 Regla de Negocio: Reposición vs. Histórico

- **Costo maestro de reposición (`Product.cost`):** Refleja el último costo de compra al proveedor. En artículos comprados por kilogramo y vendidos por unidad (arandelas, bulones sueltos), ese valor no coincide directamente con el costo unitario de venta.
- **Snapshot histórico (`SaleItem.unit_cost`):** Se persiste con precisión `Decimal(16, 6)` al crear o convertir la venta para que futuros aumentos de lista no distorsionen la rentabilidad pasada.
- **Propiedades calculadas en tiempo real:**
  - `SaleItem.profit`: `subtotal_with_discount - (unit_cost * quantity)` redondeado a 2 decimales (`ROUND_HALF_UP`).
  - `Sale.total_cost`: Suma de `unit_cost * quantity` sobre todos los renglones.
  - `Sale.gross_profit`: Suma de `item.profit` sobre todos los renglones.

---

## 🛠️ Edición Retroactiva Auditada (`update_sale_item_costs`)

Implementada en [sales/services.py](../services.py#L270-L389) y expuesta en la web mediante `sale_update_costs` (`POST /sales/ventas/<pk>/editar-costos/`).

### Contrato y Validaciones
1. **Autorización estricta:** Solo usuarios privilegiados (`is_superuser`, `role` en `('admin', 'manager')`, `is_admin` o `is_manager`). Ante denegación, el servicio lanza `PermissionError` y la vista responde HTTP `403` (JSON/AJAX) o redirige con mensaje de error.
2. **Entrada aceptada en `sale_update_costs`:**
   - Payload JSON: `{"items": [{"item_id": 12, "unit_cost": "150.25"}], "reason": "..."}`.
   - Formulario POST: campo `items` (JSON serializado) o campos dinámicos `item_cost_<item_id>`.
3. **Bloqueo pesimista:** Dentro de `@transaction.atomic`, toma `select_for_update()` sobre `Sale` y sobre sus renglones (`locked_sale.items.select_for_update()`).
4. **Precisión y validación de montos:** Convierte `unit_cost` a `Decimal` con `quantize(Decimal('0.000001'))`. Rechaza costos negativos o valores no numéricos; verifica que cada `item_id` pertenezca a la venta.
5. **Auditoría inmutable en `Sale.internal_notes`:** Si al menos un ítem cambió su valor, agrega un bloque con marca temporal, autor, detalle `Cód: ... $anterior → $nuevo` y `reason` sanitizado (solo caracteres imprimibles/`\n\r\t`, truncado a `255` caracteres).
6. **Invalidación contable:** Marca `FinancialSnapshot.objects.filter(type='pnl_monthly', period_year=sale_date.year, period_month=sale_date.month).update(is_stale=True)` para forzar el recálculo del P&L mensual en [reports](../../reports/README.md).

---

## 🧰 Runbook de Comandos de Gestión (Docker `web`)

Todos los comandos se ejecutan exclusivamente dentro del contenedor `web`:

| Comando | Propósito | Efecto en BD |
|---|---|---|
| `docker-compose exec web python manage.py audit_cogs` | Auditoría rápida de `SaleItem` con `unit_cost=0` en ventas `confirmed`/`delivered` (muestra 5 ejemplos). | Solo lectura |
| `docker-compose exec web python manage.py diagnose_unit_cost` | Diagnóstico detallado: listado de ventas afectadas, cantidad de ítems sin costo, revenue impactado y porcentaje sobre el total activo. | Solo lectura |
| `docker-compose exec web python manage.py backfill_unit_cost --dry-run` | Simula la propagación de `Product.cost` hacia `SaleItem` con `unit_cost=0` o `NULL` (omite productos con costo `0`). | Solo lectura |
| `docker-compose exec web python manage.py backfill_unit_cost` | Aplica el saneamiento de `unit_cost` propagando `Product.cost`. | Escritura |

> **Nota operativa:** Tras ejecutar `backfill_unit_cost` sobre meses cerrados, conviene regenerar o refrescar los snapshots P&L afectados en [reports](../../reports/README.md) (`?refresh=1` o `regenerate_financial_snapshots`), ya que el comando llama a `item.save()` sin disparar manualmente la invalidación de `FinancialSnapshot` que realiza `update_sale_item_costs`.
