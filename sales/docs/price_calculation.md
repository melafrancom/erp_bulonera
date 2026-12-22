---
type: architecture
domain: sales
apps: [sales, products, bills]
status: active
updated: 2026-12-22
summary: "Algoritmo bidireccional neto ↔ IVA en QuoteItem, deducción inversa desde total objetivo y descuento automático de segmento."
tags: [obsidian/architecture, domain/sales]
---

# 📐 Cálculo Bidireccional de Precios (Modo Mostrador)

> **Mapa neuronal:** **Módulo:** [sales](../README.md) · [sync_architecture](sync_architecture.md) · `cogs_and_cost_management.md` *(local)* | **Relacionados:** [products](../../products/README.md) · [bills](../../bills/README.md)

Este documento detalla el mecanismo matemático que permite a los vendedores de salón de **Bulonera Alvear** cotizar productos de forma flexible en presupuestos (`QuoteItem`). Soporta el ingreso del precio unitario para obtener el total, o el ingreso de un total objetivo para deducir automáticamente el precio unitario neto antes de impuestos y descuentos.

---

## 🎯 Caso de Uso en Negocio

1. **Venta por Unidad de Medida (UOM):** Tornillos o tuercas que se venden en volumen o peso (ej. kilos). El vendedor indica la cantidad y el precio por unidad, calculando el total automáticamente.
2. **Ajuste por Presupuesto del Cliente:** El cliente indica que tiene un presupuesto exacto (ej. `$5000` finales). El vendedor ingresa `$5000` como "Total Objetivo" y el sistema deduce el precio unitario del artículo para que el total (incluyendo IVA y descuentos) dé exactamente `$5000`.

---

## 🧩 Alcance Real en Modelos (`QuoteItem` vs. `SaleItem`)

- **`QuoteItem` (implementa cálculo bidireccional):** Define los campos `calculation_mode` (`price_to_total`, `total_to_price`, `manual`) y `target_total`, y los métodos `smart_recalculate()`, `recalculate_from_price()`, `recalculate_from_total()`, `_calculate_unit_price_from_total()` y `clean()`.
- **`SaleItem` (sin `calculation_mode` ni `target_total`):** Al convertir o registrar una venta, persiste los valores finales del renglón (`unit_price`, `discount_type`, `discount_value`, `tax_percentage`) junto con el snapshot histórico de costo (`unit_cost`) y la ganancia (`profit`). Ver `cogs_and_cost_management.md` *(local)*.

---

## 🧮 Modelos Matemáticos de Cálculo (`QuoteItem`)

Cada ítem de presupuesto (`QuoteItem`) ejecuta `smart_recalculate()` desde su `save()` cuando `calculation_mode` es `price_to_total` o `total_to_price`:

### Modo 1: `price_to_total` (Precio → Total)
El total final se calcula progresivamente desde el precio unitario y sincroniza `target_total`:
$$\text{Subtotal Base} = \text{precio\_unitario} \times \text{cantidad}$$
$$\text{Subtotal con Descuento} = \text{Subtotal Base} - \text{monto\_descuento}$$
$$\text{Total} = \text{Subtotal con Descuento} \times \left(1 + \frac{\text{alicuota\_iva}}{100}\right)$$

### Modo 2: `total_to_price` (Total Objetivo → Precio)
El sistema ejecuta el cálculo inverso para deducir `unit_price` a partir de `target_total`.
El flujo implementado en [QuoteItem._calculate_unit_price_from_total](../models.py#L297-L318) sigue estos pasos:

1. **Reversión del Impuesto (IVA):**
   $$\text{Subtotal antes de IVA} = \frac{\text{target\_total}}{1 + \frac{\text{alicuota\_iva}}{100}}$$
2. **Reversión del Descuento:**
   * Si el descuento es porcentual (`discount_type='percentage'`):
     $$\text{Subtotal antes de Descuento} = \frac{\text{Subtotal antes de IVA}}{1 - \frac{\text{valor\_descuento}}{100}}$$
   * Si el descuento es de monto fijo (`discount_type='fixed'`):
     $$\text{Subtotal antes de Descuento} = \text{Subtotal antes de IVA} + \text{valor\_descuento}$$
3. **Deducción del Precio Unitario:**
   $$\text{precio\_unitario} = \frac{\text{Subtotal antes de Descuento}}{\text{cantidad}}$$

### Modo 3: `manual`
Preserva los valores ingresados sin ejecutar recálculos automáticos en `save()`.

---

## 🏷️ Descuento Global Automático por Cliente/Segmento

Cuando una cotización o venta no define explícitamente un descuento global (`global_discount_type == 'none'`) y tiene un `customer` registrado cuyo `customer.get_effective_discount()` es mayor a `0`, el sistema aplica automáticamente un descuento global porcentual (`customer_segment_discount`) en:
- `QuoteCreateSerializer._apply_default_customer_discount()`
- `SaleCreateSerializer._apply_default_customer_discount()`
- `convert_quote_to_sale()` (al convertir presupuestos que no tenían descuento global propio)

Las señales `update_quote_totals` y `update_sale_totals` en [sales/signals.py](../signals.py) aplican este descuento global sobre `_cached_subtotal` / `items_total` y persisten `_cached_discount` y `_cached_total` con `ROUND_HALF_UP`.

---

## 🛑 Validaciones Críticas (`QuoteItem.clean()` y `save()`)

Para evitar inconsistencias en MariaDB y errores en ARCA/AFIP:
* **Cantidad Positiva:** `quantity > 0` (validador `MinValueValidator(Decimal('0.001'))` y chequeo en `save()`).
* **Precio Unitario No Negativo:** En `clean()`, el precio simulado en modo `total_to_price` debe ser `> 0`; en `save()`, se rechaza `unit_price < 0`.
* **Límite de Descuento Porcentual:** Un descuento porcentual `>= 100%` lanza `ValueError` porque produciría división por cero o multiplicador negativo en la reversión.
* **Límite de Descuento Fijo:** En `clean()`, `discount_value` no puede superar `line_subtotal`.
* **Trazabilidad de Totales:** En el modo `total_to_price`, `target_total` es obligatorio.
