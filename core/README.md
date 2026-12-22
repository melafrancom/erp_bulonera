---
type: app
domain: core
app: core
status: active
updated: 2026-12-22
summary: "Autenticación JWT (/api/v1/auth/) y sesión web, User con 11 flags RBAC, RegistrationRequest web, notificaciones internas, búsqueda global y decoradores."
tags: [obsidian/app, domain/core]
---

# 📦 Módulo Core — Cerebro Local

> **Mapa neuronal:** **Docs y tests:** [user_roles](docs/user_roles.md) · [tests/README](tests/README.md) | **Módulos relacionados:** [common](../common/README.md) · [api](../api/README.md) · [workspace](../workspace/README.md) · [reports](../reports/README.md) · [SecurityChecklist](../SecurityChecklist.md)
> **Flujos transversales (local):** `_COMMUNITY_Auth RBAC and Module Permissions.md` · `_COMMUNITY_BaseModel Immutable Audit and API Envelope.md` · `_COMMUNITY_Quote to Sale Lifecycle.md` · `_COMMUNITY_PWA Offline Sync and Conflict Resolution.md`

## 🎯 Propósito
El módulo `core` concentra identidad, autenticación (sesión Django y JWT SimpleJWT bajo `/api/v1/auth/`), administración de cuentas de usuario (`User`, `RegistrationRequest`), logs de actividad/correo (`UserLog`, `EmailLog`), preferencias individuales (`UserPreference`), alertas internas (`Notification` / `NotificationService`), decoradores de autorización web (`core/decorators.py`), búsqueda global multi-módulo, páginas de error HTTP (`403`/`404`/`500`) y filtros de templates compartidos.

## 🔗 Dependencias y Grafo
* **Consume de:**
  * [`common`](../common/README.md) (`BaseModel`, `SoftDeleteManager`, `ModulePermission`)
  * [`api`](../api/README.md) (`LoginRateThrottle` en `CustomTokenObtainView`)
  * [`reports`](../reports/README.md) (`DashboardService` en `dashboard_view`)
  * [`sales`](../sales/README.md), [`customers`](../customers/README.md), [`products`](../products/README.md), [`suppliers`](../suppliers/README.md), [`bills`](../bills/README.md) (consultados por `global_search_view` y `NotificationService`)
* **Es consumido por:**
  * Todas las apps del ERP (`AUTH_USER_MODEL`, auditoría `created_by`/`updated_by`, `core/decorators.py`, `NotificationService`, `core_tags`)
  * [`erp_crm_bulonera`](../erp_crm_bulonera/README.md) (handlers globales `handler403`/`404`/`500`, montaje `/api/v1/auth/` y rutas raíz `core_web`)

## 🛠️ Modelos Clave (`models.py`)
Todos los modelos heredan de `BaseModel` (`common.models`, con `SoftDeleteManager`):
* **`CoreUserManager`**: Combina `SoftDeleteManager` con el manager estándar de usuarios de Django.
* **`User`** (`db_table='core_users'`): Extiende `BaseModel` y `AbstractUser`. 5 roles (`admin`, `manager`, `operator`, `viewer`, `user`), **11** flags `can_manage_*` / `can_view_reports`, `password_change_required`, `last_access`, propiedades `is_admin`/`is_manager`/`is_operator`/`is_viewer`/`preferences`. `save()` invoca `sync_permissions_from_role()` al crear o cambiar rol; `clean()` valida unicidad de `email` entre activos; `delete()` aplica *mangling* `__deleted_<pk>_` en `username` y `email`; `restore()` valida colisiones contra `User.all_objects`.
* **`UserLog`**: Registro auditable de acciones de usuario (`BaseModel`).
* **`RegistrationRequest`**: Solicitud pública web de alta (`pending` / `approved` / `rejected`). Métodos `approve(approved_by)` (genera clave con `secrets.token_urlsafe(12)` y `password_change_required=True`) y `reject(rejected_by, reason)`.
* **`EmailLog`**: Auditoría de correos (`subject`, `recipient`, `status`: `sent`/`failed`, `error_message`; hereda de `BaseModel`).
* **`UserPreference`** (`db_table='core_user_preferences'`): Preferencias de alertas (`notify_afip_errors`, `notify_quote_converted`, `notify_cc_payments`, `email_notifications`), tema (`system`/`light`/`dark`), tamaño de fuente (`sm`/`md`/`lg`) y privacidad (`show_email`).
* **`Notification`** (`db_table='core_notifications'`): Alertas internas (`afip_error`, `quote_converted`, `payment_received`, `stock_alert`, `system`), severidad (`info`, `success`, `warning`, `error`), `link`, `metadata` JSON y `mark_as_read()`.

## ⚡ Servicios, Decoradores, Tags, Forms y Admin
* **`NotificationService` (`services/notification_service.py`):** `_safe_reverse` (captura `NoReverseMatch` para no abortar transacciones/señales), `notify_user`, `notify_role`, `notify_afip_error` (links `sales_web:sale_detail` / `afip_web:log_list`), `notify_quote_converted` (`sales_web:sale_detail`) y `notify_payment_received` (`customer.business_name`, `extra_users=[]`, links `customers:customer_detail` / `payments_web:payment_list`). Respeta `User.preferences`.
* **`core/decorators.py`:** `manager_required`, `permission_required(perm_name)` y `ModulePermissionRequiredMixin` para vistas web y CBVs.
* **`core/permissions.py` (Deprecado):** Solo mantiene aliases de compatibilidad (`HasPermission`, `IsSalesManager`, `IsOwnerOrManager`) apuntando a `common.permissions.ModulePermission`.
* **`core/templatetags/core_tags.py`:** Filtros `get_item`, `replace` y `price_display` (modos `compact` y `hero` en formato monetario argentino).
* **`core/forms.py`:** `LoginForm`, `RegistrationRequestForm`, `UserEditForm`, `UserPreferenceForm`.
* **`core/admin.py`:** `UserAdmin` (expone los 11 flags `can_manage_*` / `can_view_reports` en `fieldsets` y `add_fieldsets`), `RegistrationRequestAdmin` y `UserLogAdmin` (acceso restringido a `is_superuser`).
* **`core/web/views/errors.py`:** `custom_403`, `custom_404`, `custom_500` (enlazados desde `erp_crm_bulonera/urls.py`).

## 🌐 Vistas y APIs

### REST API (`core/api/urls/urls_core.py`)
Base URL: `/api/v1/auth/` (namespace `core_api`) — *No existen endpoints `/api/v1/core/`.*
* `POST /api/v1/auth/token/` — `CustomTokenObtainView` + `CustomTokenObtainSerializer` (`_build_permissions_dict` con los 11 flags en claves cortas) + `LoginRateThrottle` (`5/min`). Actualiza `last_access` e inyecta `role`, `username` y `permissions` en JWT y body.
* `POST /api/v1/auth/token/refresh/` — Rotación de refresh token con blacklist.
* `POST /api/v1/auth/token/verify/` — Verificación de token JWT.
* `POST /api/v1/auth/token/blacklist/` — Revocación de refresh token (logout API).
* `GET /api/v1/auth/me/` — `MeView` + `UserMeSerializer` (`IsAuthenticated`; incluye los 11 flags `can_manage_*` / `can_view_reports`).

### Vistas Web (`core/web/urls/`, namespace `core_web`)
Templates ubicados en `templates/core/{auth,managers,notifications,public}/`, `templates/core/search_results.html` y `templates/errors/`.

* **Públicas / Generales (`public_urls.py`):**
  * `GET /` (`home`: redirige a `workspace:home` si autenticado) · `GET /dashboard/` (`dashboard_view` con `DashboardService`)
  * `GET|POST /settings/` (`settings_view`: `UserEditForm` + `UserPreferenceForm`) · `GET /search/` (`global_search_view` con RBAC)
  * `GET /notifications/` · `GET /notifications/unread-count/` · `GET /notifications/recent/` · `POST /notifications/<pk>/mark-read/` · `POST /notifications/mark-all-read/`
  * `GET /offline/` (`offline_view`) — *El Service Worker se sirve únicamente desde `/service-worker.js` en `erp_crm_bulonera/urls.py`.*
* **Autenticación (`auth_urls.py`):**
  * `GET|POST /login/` · `GET|POST /logout/` · `GET|POST /register/` · `GET /register/status/`
  * `GET /profile/` · `GET|POST /profile/edit/` · `GET|POST /password/change/` (desmarca `password_change_required`)
  * `GET /password/reset/` y `GET /password/reset/<uidb64>/<token>/` *(stubs sin envío de email, enlazados desde `login.html` y `password_change.html`)*
* **Gestión de Managers (`managers_urls.py`, prefijo `/management/`):**
  * `GET /management/dashboard/` (`managers_dashboard_view`)
  * `GET /management/requests/` · `/management/requests/<request_id>/approve/` · `/management/requests/<request_id>/reject/`
  * `GET /management/users/` · `/management/users/<user_id>/` · `/management/users/<user_id>/toggle/`

## 🔎 Mapa Rápido de Símbolos (`codebase-memory-mcp`)
En `search_graph`, usar `file_pattern` con **glob** (ej. `"core/*"`):
* Modelos, auth y servicio: `User`, `CoreUserManager`, `UserLog`, `RegistrationRequest`, `EmailLog`, `UserPreference`, `Notification`, `NotificationService`, `CustomTokenObtainView`, `CustomTokenObtainSerializer`, `MeView`, `UserMeSerializer`, `ModulePermissionRequiredMixin` (`file_pattern="core/*"`, `label="Class"`)
* Decoradores, views y tags: `manager_required`, `permission_required`, `global_search_view`, `dashboard_view`, `settings_view`, `price_display` (`file_pattern="core/*"`, `label="Function"`)

## 📝 Documentación de Detalle
* [Matriz de Roles de Usuario y Liberación de Identificadores](docs/user_roles.md): Jerarquía RBAC, los 11 flags, `sync_permissions_from_role`, *mangling*/`restore` y flujo web de `RegistrationRequest`.
* [Guía de Pruebas del Módulo Core](tests/README.md): Ejecución condicional en Docker (`web`) y listado de las 6 suites de `core/tests/`.
