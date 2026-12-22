---
type: architecture
domain: common
apps: [common, core, api, customers]
status: active
updated: 2026-12-22
summary: "Jerarquía BaseModel, soft-delete, convención de mangling por subclase, permisos/mixins y doble canal de auditoría (AuditLog vs @audit_log)."
tags: [obsidian/architecture, domain/common]
---

# 🧱 Modelo Base y Auditoría Inmutable

> **Mapa neuronal:** **Módulo:** [common](../README.md) | **Relacionados:** [core](../../core/README.md) · [api](../../api/README.md) · [api_standards](../../api/docs/api_standards.md) · [customers](../../customers/README.md)

Este documento detalla las clases fundacionales de persistencia, autorización y auditoría de **BULONERA ERP**, que garantizan trazabilidad de mutaciones y borrado lógico uniforme entre aplicaciones.

---

## 🧬 Jerarquía y Doble Canal de Auditoría

```mermaid
flowchart TD
    TS["TimeStampedModel (abstracta)<br/>id, created_at, updated_at, created_by, updated_by"] --> BM["BaseModel (abstracta)<br/>objects = SoftDeleteManager<br/>all_objects = Manager crudo"]
    SD["SoftDeleteModel (abstracta)<br/>is_active, activated_at, deleted_at, deleted_by<br/>delete() / restore()"] --> BM
    BM --> DOM["Modelos de negocio<br/>(override delete() para mangling si unique=True)"]
    SIG["customers/signals.py<br/>(AuditEvent)"] --> DB_AUD[("AuditLog (MariaDB)<br/>Append-only, GenericForeignKey")]
    DEC["@audit_log (common/decorators.py)<br/>ViewSets / Acciones"] --> LOG_AUD["Logger 'audit'<br/>logs/audit.log (JSON)"]
```

Definida en [common/models.py](../models.py#L92).

---

## 🗑️ Funcionamiento del Borrado Lógico (Soft-Delete)

Para evitar la pérdida accidental o no auditada de datos históricos, `SoftDeleteModel` intercepta la eliminación por defecto:

### 1. El Método `delete(hard_delete=False, user=None)`
- **Por defecto (`hard_delete=False`):** Marca `is_active=False`, `deleted_at=timezone.now()`, `deleted_by=user` y, si el modelo tiene `updated_by`, también actualiza `updated_by=user`. El registro permanece en MariaDB.
- **Físico (`hard_delete=True`):** Ejecuta `super().delete(...)` para remoción física definitiva (reservado para limpieza controlada o tests).

### 2. El Método `restore(user=None)`
- Restablece `is_active=True`, limpia `deleted_at=None` y `deleted_by=None`, y actualiza `updated_by=user` si se provee.

### 3. Convención de Mangling de Campos Únicos
> **Precisión importante:** `BaseModel` / `SoftDeleteModel` **NO** ejecutan *mangling* automático de campos `unique=True`. El *mangling* es una convención implementada mediante override de `delete()` en cada modelo concreto que necesita liberar restricciones únicas para re-altas:

| Modelo | Archivo | Campos modificados al hacer soft-delete |
|---|---|---|
| `User` | `core/models.py` | `username`, `email` → prefijo `__deleted_<pk>_` |
| `Customer` | `customers/models.py` | `cuit_cuil` → identificador de 11 chars `D<pk>` |
| `Product` | `products/models.py` | `code`, `slug`, `sku` → prefijo `__deleted_<id>_` |
| `PriceList` | `products/models.py` | `name` → prefijo `__deleted_<id>_` |
| `SupplierTag` | `suppliers/models.py` | `name`, `slug` → prefijo `__deleted_<id>_` |
| `Supplier` | `suppliers/models.py` | `cuit` → prefijo `__deleted_<id>_` |

Cualquier nuevo modelo heredero de `BaseModel` con columnas `unique=True` que deba permitir recreación tras borrado lógico debe implementar su propio override de `delete()`.

---

## 🔍 Managers de Consulta

1. **`MyModel.objects` (`SoftDeleteManager`):** Filtra por defecto `deleted_at__isnull=True, is_active=True`.
   - `all_with_deleted()`: Incluye registros activos y eliminados lógicamente.
   - `deleted_only()`: Filtra únicamente `deleted_at__isnull=False, is_active=False`.
2. **`MyModel.all_objects` (Manager estándar de Django):** Acceso crudo sin filtros automáticos (útil para deduplicación idempotente y generación de correlativos `generate_document_number`).

---

## 🔐 Autorización y Mixins Reutilizables

### `ModulePermission` ([common/permissions.py](../permissions.py))
- **`has_permission(request, view)`:**
  1. Rechaza usuarios no autenticados.
  2. `is_superuser` o `role in ('admin', 'manager')`: acceso total.
  3. `role == 'viewer'`: solo métodos seguros (`GET`, `HEAD`, `OPTIONS`).
  4. Otros roles: evalúa `getattr(user, view.required_permission, False)`.
- **`has_object_permission(request, view, obj)`:**
  - Misma jerarquía para admins/managers y viewers.
  - Si `obj.created_by` está definido, exige `obj.created_by == user`.
  - Si `obj.counted_by` está definido (ej. `StockCount`), exige `obj.counted_by == user`.
  - Si no hay creador explícito, permite a quien posea `view.required_permission`.

### `AuditMixin` y `OwnerQuerysetMixin` ([common/mixins.py](../mixins.py))
- **`AuditMixin`:** Inyecta `created_by=self.request.user` en `perform_create` y `updated_by=self.request.user` en `perform_update`.
- **`OwnerQuerysetMixin`:** Retorna el queryset completo para `is_superuser`, `admin` y `manager`; para otros roles filtra por `created_by=user` si el modelo posee ese campo.

---

## 📝 Dos Mecanismos Complementarios de Auditoría

| Canal | Implementación | Destino | Estado actual de uso |
|---|---|---|---|
| **Tabla ORM `AuditLog`** | [common/models.py](../models.py#L107) (`models.Model` append-only, `GenericForeignKey`, `changes` JSON, `ip_address`) | Tabla en MariaDB (inmutable, sin soft-delete; expuesta en Admin vía `AuditLogAdmin` de solo lectura para `is_superuser`) | Escrita hoy desde `customers/signals.py` usando constantes de `AuditEvent` |
| **Decorador `@audit_log`** | [common/decorators.py](../decorators.py) (`get_client_ip` vía `HTTP_X_FORWARDED_FOR` o `REMOTE_ADDR`) | Logger `audit` → `logs/audit.log` (JSON con eventos `api_request`, `api_response`, `api_error`) | Aplicado en múltiples ViewSets y acciones API (`@audit_log`, `@audit_log('accion')`, `@audit_log(action='accion')`) |

Formato de `changes` en `AuditLog`:
```json
{
  "campo_modificado": {
    "old": "valor_anterior",
    "new": "valor_nuevo"
  }
}
```
