---
type: app
domain: common
app: common
status: active
updated: 2026-12-22
summary: "Infraestructura transversal: BaseModel, SoftDeleteManager, AuditLog, ModulePermission, AuditMixin, CSP, empresa, utilidades, tareas Celery y running balance."
tags: [obsidian/app, domain/common]
---

# 📦 Módulo Common — Cerebro Local

> **Mapa neuronal:** **Docs internas:** [base_model_audit](docs/base_model_audit.md) | **Módulos relacionados:** [api](../api/README.md) · [core](../core/README.md) · [customers](../customers/README.md) · [payments](../payments/README.md) · [erp_crm_bulonera](../erp_crm_bulonera/README.md)
> **Flujos transversales (local):** `_COMMUNITY_BaseModel Immutable Audit and API Envelope.md` · `_COMMUNITY_Auth RBAC and Module Permissions.md` · `_COMMUNITY_Customer Tax and Padron ARCA Sync.md` · `_COMMUNITY_Checking Account and Payment Allocations.md`

## 🎯 Propósito
El módulo `common` provee la base transversal compartida por todas las aplicaciones de **BULONERA ERP**: modelos abstractos de auditoría y borrado lógico (`BaseModel`), registro append-only `AuditLog`, permisos granulares (`ModulePermission`), mixins DRF, decorador `@audit_log`, excepciones de dominio, middleware CSP, datos centralizados de la empresa, constantes fiscales, utilidades argentinas, tareas Celery reutilizables y el algoritmo de saldo corrido para estados de cuenta.

## 🔗 Dependencias y Grafo
* **Consume de:**
  * [`core`](../core/README.md) (`settings.AUTH_USER_MODEL` en `models.py`; `UserLog` y `EmailLog` en `common/tasks.py:cleanup_old_logs`)
  * [`erp_crm_bulonera`](../erp_crm_bulonera/README.md) (`settings.COMPANY_*`, `EMPRESA_PUNTO_VENTA`, `CSP_DIRECTIVES`, `CSP_REPORT_ONLY`, `LOGGING`)
* **Es consumido por:**
  * Todas las apps de dominio del ERP (herencia de `BaseModel`, `ModulePermission`, `AuditMixin`, `OwnerQuerysetMixin`, `@audit_log`, `get_company_info`, `utils.py`, `constants.py`, `compute_running_balance`)
  * [`api`](../api/README.md) (`api/exceptions.py` captura `ValidationError`, `ConflictError` y `NotFoundError` de `common/exceptions.py`)

## 🛠️ Modelos Clave (`models.py`)
* **`TimeStampedModel`** *(abstracta)*: `id`, `created_at`, `updated_at`, `created_by`, `updated_by`.
* **`SoftDeleteModel`** *(abstracta)*: `is_active`, `activated_at`, `deleted_at`, `deleted_by`, `delete(hard_delete=False, user=None)` (actualiza también `updated_by`) y `restore(user=None)`. *(Nota: no realiza mangling automático de campos únicos; ver [base_model_audit](docs/base_model_audit.md).)*
* **`BaseModel`** *(abstracta)*: Combina ambas clases abstractas con `objects = SoftDeleteManager()` (`all_with_deleted()`, `deleted_only()`) y `all_objects` (manager crudo).
* **`AuditLog`**: Bitácora inmutable append-only (`models.Model`, sin soft-delete, registrada en `common/admin.py` mediante `AuditLogAdmin` de solo lectura exclusivo para `is_superuser`) con `event_type`, `timestamp`, `user`, `GenericForeignKey`, `object_repr`, `changes` (JSON) e `ip_address`. Escrita hoy desde `customers/signals.py`.

## 🛡️ Seguridad, Permisos, Mixins, Excepciones y Middleware
* **`ModulePermission` (`permissions.py`):** Control por `role` (`admin`/`manager`/`superuser` total; `viewer` solo `SAFE_METHODS`; otros roles vía `view.required_permission`). En `has_object_permission`, valida `created_by == user` o `counted_by == user` (ej. `StockCount`).
* **`AuditMixin` / `OwnerQuerysetMixin` (`mixins.py`):** Asignan `created_by`/`updated_by` en DRF y filtran querysets por propietario para roles no privilegiados.
* **`@audit_log` / `get_client_ip` (`decorators.py`):** Registra eventos JSON (`api_request`, `api_response`, `api_error`) en el logger `audit` (`logs/audit.log`). Resuelve IP vía `HTTP_X_FORWARDED_FOR` o `REMOTE_ADDR`.
* **`exceptions.py`:** Clases activas `ValidationError`, `ConflictError` y `NotFoundError` consumidas por `api.exceptions.custom_exception_handler`. *(El antiguo handler local fue removido.)*
* **`middleware.py`:**
  * `ContentSecurityPolicyMiddleware`: Activo en `settings/production.py` (índice `0`), inyecta `Content-Security-Policy-Report-Only` o `Content-Security-Policy` desde `CSP_DIRECTIVES`.
  * `RequestLoggingMiddleware`: Definido para logging de debug, **no** registrado en `MIDDLEWARE` de `settings/base.py`.

## 🧰 Empresa, Constantes, Utilidades y Servicios Compartidos
* **`company.py` (`get_company_info`) + `context_processors.py` (`company_info`):** SSOT de 12 claves corporativas desde `settings.COMPANY_*` (`EMPRESA_PUNTO_VENTA` default `5`), inyectado como `{{ company }}` en todos los templates (`TEMPLATES` en `settings/base.py`).
* **`constants.py`:** `AuditEvent`, `EntityStatus`, `PaymentStatus`, `DocumentType`, `IVACondition`.
* **`utils.py`:** `format_currency`, `format_quantity` (convención argentina), `validate_cuit` (dígito verificador módulo 11), `format_cuit`, `normalize_phone` (`+54`), `slugify_spanish`, `truncate_text` y `generate_document_number` (`PREFIX-YYYYMMDD-XXXXX` con `all_objects.select_for_update()`).
* **`services/account_statement.py` (`compute_running_balance`):** Función pura que ordena movimientos por `(date, sort_key, id)` y calcula `saldo`, `total_debe`, `total_haber` y `saldo_final`.

## ⚙️ Tareas Celery (`tasks.py`), Comando CLI y Tests
* **`send_email_task`:** Envío asíncrono de texto/HTML con backoff exponencial (`max_retries=3`).
* **`send_template_email_task`:** Renderiza template `.html`/`.txt` y delega en `send_email_task.delay(...)` (`max_retries=2`).
* **`cleanup_old_logs(days=90)`:** Borrado físico (`all_objects`) de `core.models.UserLog` y `EmailLog` antiguos, incluyendo filas previamente soft-deleted. Agendada en `CELERY_BEAT_SCHEDULE` como `cleanup-old-db-logs` (`crontab(hour=3, minute=30)`).
* **Comando CLI (`management/commands/cleanup_logs.py`):** `docker-compose exec web python manage.py cleanup_logs [--days 30]` elimina archivos `*.log*` antiguos en `logs/`.
* **Tests unitarios (`common/tests/`):** `test_account_statement.py`, `test_admin.py`, `test_middleware.py`, `test_module_permissions.py`, `test_tasks.py`, `test_utils.py` (ejecución condicional en Docker `web`).

## 🔎 Mapa Rápido de Símbolos (`codebase-memory-mcp`)
En `search_graph`, usar `file_pattern` con **glob** (ej. `"common/*"`):
* Modelos y permisos: `BaseModel`, `SoftDeleteModel`, `TimeStampedModel`, `SoftDeleteManager`, `AuditLog`, `ModulePermission`, `AuditMixin`, `OwnerQuerysetMixin` (`file_pattern="common/*"`, `label="Class"`)
* Utilidades y servicios: `get_company_info`, `company_info`, `compute_running_balance`, `audit_log`, `get_client_ip`, `generate_document_number`, `validate_cuit`, `format_quantity`, `format_currency` (`file_pattern="common/*"`, `label="Function"`)

## 📝 Documentación de Detalle (`docs/`)
* [Modelo Base y Auditoría Inmutable](docs/base_model_audit.md): Jerarquía `BaseModel`, soft-delete, convención de mangling por subclase, `ModulePermission`, mixins y doble canal de auditoría (`AuditLog` vs `@audit_log`).
