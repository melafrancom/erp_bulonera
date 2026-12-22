---
type: architecture
domain: pwa
apps: [sales, static, api]
status: active
updated: 2026-12-22
summary: "Arquitectura de sincronización offline-first PWA, idempotencia UUID, respuesta HTTP 200 por lote, 8 validaciones y resolución de conflictos."
tags: [obsidian/architecture, domain/pwa]
---

# 🔄 Arquitectura de Sincronización Offline (PWA)

> **Mapa neuronal:** **Módulo:** [sales](../README.md) · [price_calculation](price_calculation.md) · `cogs_and_cost_management.md` *(local)* | **Relacionados:** [static](../../static/README.md) · [api](../../api/README.md) · [api_standards](../../api/docs/api_standards.md)

Este documento detalla el diseño y el flujo de control del sistema de sincronización offline-first de **BULONERA ERP**, que permite a los vendedores de salón registrar operaciones sin conectividad a internet.

---

## 🏗️ Resumen del Flujo

```mermaid
sequenceDiagram
    participant PWA as Cliente PWA (Salón)
    participant API as Django REST API (SyncViewSet)
    participant DB as MariaDB (erp_db)

    Note over PWA: Modo Offline
    PWA->>PWA: Crear Venta con local_id (UUID v4)
    Note over PWA: Volver Online
    PWA->>API: POST /api/v1/sales/sync/upload/ ({sales: [...]})
    
    rect rgb(240, 248, 255)
        Note over API: Validación por venta (@transaction.atomic)
        API->>DB: Sale.all_objects.filter(local_id=local_id)
        alt No existe (Nueva, precio dentro de ±5%)
            API->>DB: Crear Sale + SaleItem (sync_status='synced', unit_cost=product.current_cost)
            API-->>PWA: HTTP 200 OK ({results: [{status: "success", sale_id}], summary})
        else Ya existe y sync_status='synced'
            API-->>PWA: HTTP 200 OK ({results: [{status: "success", message: "Sale already synced"}]})
        else Desvío de precio > 5% (sin bloquear venta)
            API->>DB: Crear Sale + SaleItem (sync_status='conflict' + internal_notes)
            API-->>PWA: HTTP 200 OK ({results: [{status: "conflict", warnings: [...]}], summary})
        else Existe con versión distinta o error de validación
            API-->>PWA: HTTP 200 OK ({results: [{status: "conflict"|"error", ...}], summary})
        end
    end
```

---

## 🔑 Componentes y Reglas de Negocio

### 1. Identificación Local (`local_id`) e Idempotencia
* **UUID v4:** Cada venta iniciada en el cliente PWA se identifica de forma única en el navegador mediante un UUID v4 en `local_id` (`CharField(max_length=36)`).
* **Restricción condicional:** `Sale.Meta.constraints` aplica `UniqueConstraint(fields=['local_id'], condition=Q(local_id__isnull=False), name='unique_local_id')`.
* **Deduplicación incluyendo soft-deleted:** `_sync_single_sale` consulta `Sale.all_objects.filter(local_id=local_id).first()` para evitar duplicados aunque el registro previo haya sido dado de baja lógicamente.

### 2. Estados de Sincronización
La sincronización se rastrea en `Sale` mediante los siguientes campos:
* `sync_status`:
  * `synced`: Subida exitosa y consolidada en el servidor.
  * `pending`: Transacción local en cola esperando conectividad.
  * `conflict`: Datos en el servidor difieren de los locales (versión) o desvío de precio `> 5%` respecto del catálogo vigente.
  * `error`: Rechazado por reglas de validación (ej. falta `customer_id`, UUID inválido, producto inexistente).
* `sync_succeeded_at`, `sync_last_attempt`, `sync_attempt_count` y `sync_error`.

### 3. Resolución de Conflictos (`/sync/resolve/`)
Cuando una venta queda en `sync_status='conflict'`, `/api/v1/sales/sync/resolve/` permite resolverla (solo sobre ventas propias `created_by=request.user`) mediante tres estrategias:
1. `server_wins`: Mantiene la versión del servidor y actualiza `sync_status='synced'`, `conflict_resolution='server_wins'`.
2. `client_wins`: Exige `client_data` y aplica únicamente la **whitelist editable** `['notes', 'delivery_address', 'delivery_date']` (**excluyendo `status`** para impedir bypass de la máquina de estados), incrementa `version` y marca `sync_status='synced'`.
3. `manual`: Marca la venta como `sync_status='synced'` y `conflict_resolution='manual'` tras revisión humana.

* **Control de versión en `Sale.save()`:** El contador optimista `version` solo se incrementa ante cambios en campos de negocio; ignora recálculos cacheados (`_cached_*`) y metadatos `sync_*`.

---

## 📡 Contrato de Endpoints (`SyncViewSet` — `/api/v1/sales/sync/`) y 8 Validaciones

Implementado en [sales/api/views/sync_views.py](../api/views/sync_views.py):

| Endpoint | Propósito | Detalle de contrato |
|---|---|---|
| `POST /api/v1/sales/sync/upload/` | Subida masiva idempotente | Retorna **HTTP 200** con `{results, summary}` (HTTP 400 solo si `sales` está vacío) |
| `GET /api/v1/sales/sync/pending/?limit=50` | Ventas propias en `pending` o `error` | `limit` acotado entre `1` y `200` (default `50`) |
| `POST /api/v1/sales/sync/retry/` | Reencola `sale_ids` propios fallidos | Pasa a `pending`, limpia `sync_error` e incrementa `sync_attempt_count` |
| `POST /api/v1/sales/sync/resolve/` | Resuelve conflictos propios | `resolution` en `server_wins`, `client_wins` (con `client_data`), `manual` |
| `GET /api/v1/sales/sync/status/{sale_id}/` | Consulta estado de una venta | **`sale_id` es PK entero** (no `local_id` UUID); exige propiedad `created_by=request.user` |

Las **8 validaciones** de `_sync_single_sale`:
1. `local_id` presente y no vacío.
2. `local_id` con formato UUID v4 válido (RFC 4122).
3. `customer_id` presente y existente en base de datos.
4. Deduplicación idempotente por `local_id` vía `Sale.all_objects` (si ya sincronizó, omite retornando `status: "success"`; si existe con distinta `version`, retorna `status: "conflict"`).
5. Lista `items` no vacía.
6. `product_id` entero y existente por renglón (persiste `unit_cost=product.current_cost`).
7. `quantity > 0` y `unit_price >= 0` como `Decimal` válidos.
8. Cruce de precio contra `product.price` con `PRICE_TOLERANCE = Decimal('0.05')` (`5%`): si difiere más de `5%`, **no rechaza la venta de mostrador**, sino que la persiste con `sync_status='conflict'`, registra el detalle en `internal_notes` (`[PRICE MISMATCH]`) y retorna `warnings`.

---

## 🔒 Throttling y Seguridad
* **`SyncThrottle`:** Configurado en `erp_crm_bulonera/settings/base.py` (`scope='sync'`, **`50/hour`** por usuario) para evitar saturación del VPS ante bucles de reintento del Service Worker.
* **Autenticación y Permisos:** `SyncViewSet` opera bajo `JWTAuthentication` (`Bearer`) + `SessionAuthentication`, exigiendo `IsAuthenticated` + `ModulePermission` (`required_permission='can_manage_sales'`) y aislamiento estricto anti-IDOR (`created_by=request.user`).

---

## 📝 Registro y Monitoreo
Los eventos de sincronización se registran con contexto estructurado (`user_id`, `local_id`, `sale_id`) en el logger de `sales.api.views.sync_views` (rotación de logs gestionada por la configuración de logging del proyecto):
* `INFO ... Sale synced successfully` / `Sale synced with price conflict`
* `WARNING ... Sync validation failed` / `Sync price mismatch detected` / `Sync conflict detected`
* `ERROR ... Sync upload: Item validation error` / `Unexpected error during database transaction`
