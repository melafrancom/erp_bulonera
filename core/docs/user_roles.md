---
type: architecture
domain: core
apps: [core, workspace, common]
status: active
updated: 2026-12-22
summary: "Jerarquía RBAC real (11 flags), ModulePermission vs decoradores web, mangling/restore de User y flujo web de RegistrationRequest."
tags: [obsidian/architecture, domain/core]
---

# 🔑 Matriz de Roles y Liberación de Identificadores

> **Mapa neuronal:** **Módulo:** [core](../README.md) · [tests/README](../tests/README.md) | **Relacionados:** [common](../../common/README.md) · [base_model_audit](../../common/docs/base_model_audit.md) · [workspace](../../workspace/README.md) · [SecurityChecklist](../../SecurityChecklist.md)

Este documento detalla el control de acceso en **BULONERA ERP**, explicando la jerarquía de roles, los 11 flags granulares de `User`, el soft-delete/restore con *mangling* y el flujo real de solicitud y aprobación de cuentas.

---

## 👥 Jerarquía de Roles de Usuario

El sistema define cinco roles en `User.role`. En API REST la autorización reside en `common.permissions.ModulePermission` (`core/permissions.py` está **deprecado**: `HasPermission`, `IsSalesManager` e `IsOwnerOrManager` son solo aliases). En vistas web HTML se utilizan los decoradores y mixin de `core/decorators.py` (`manager_required`, `permission_required`, `ModulePermissionRequiredMixin`).

```
  ┌────────────────────────────────────────────────────────┐
  │                        admin                           │ (Superuser o rol admin: acceso total, 11 flags activos)
  └──────────────────────────┬─────────────────────────────┘
                             ▼
  ┌────────────────────────────────────────────────────────┐
  │                       manager                          │ (Gerente: acceso comercial total, can_manage_users=False)
  └──────────────────────────┬─────────────────────────────┘
                             ▼
  ┌────────────────────────────────────────────────────────┐
  │                      operator                          │ (Operador de salón: se evalúan sus flags can_manage_*)
  └──────────────────────────┬─────────────────────────────┘
                             ▼
  ┌────────────────────────────────────────────────────────┐
  │                       viewer                           │ (Visualizador: solo métodos seguros GET, HEAD, OPTIONS)
  └──────────────────────────┬─────────────────────────────┘
                             ▼
  ┌────────────────────────────────────────────────────────┐
  │                        user                            │ (Usuario base: sin permisos comerciales)
  └────────────────────────────────────────────────────────┘
```

### Los 11 Flags de Permisos en `User` (`core/models.py`)
* `can_manage_users`
* `can_manage_products`
* `can_manage_customers`
* `can_manage_sales`
* `can_manage_quotes`
* `can_manage_inventory`
* `can_manage_payments`
* `can_manage_bills`
* `can_manage_suppliers`
* `can_manage_expenses`
* `can_view_reports`

### Sincronización Automática (`sync_permissions_from_role()`)
Ejecutada en `User.save()` al crear un usuario o cuando cambia su `role`:
* **`admin`:** activa los **11** flags (`can_manage_users = True` incluido).
* **`manager`:** activa **10** flags y fuerza `can_manage_users = False`.
* Otros roles (`operator`, `viewer`, `user`): preservan la configuración explícita de flags.

---

## 🔄 Liberación de Identificadores (Soft-Delete y Restore de `User`)

### Reglas de Unicidad (`User.clean()`)
* **`username`:** `unique=True` en MariaDB (requerido por Django Auth).
* **`email`:** sin `unique=True` a nivel de BD; su unicidad entre usuarios no eliminados (`deleted_at__isnull=True`) se valida a nivel de aplicación en `User.clean()`, formularios y `RegistrationRequest.approve()`.

### "Mangling" en `User.delete()`
Al borrar lógicamente un usuario:
1. Se calcula el prefijo: `__deleted_<pk>_` (`f"__deleted_{self.pk}_"`).
2. Si no comienzan ya con `__deleted_`, se reescriben `username` y `email` anteponiendo ese prefijo (ej. `vendedor1` → `__deleted_42_vendedor1`), liberando ambos valores para nuevas altas sin perder historial.
3. Invoca `super().delete(hard_delete=False, user=user, ...)`.

### Validación de Colisiones en `User.restore()`
Antes de reactivar la cuenta:
1. Reconstruye `target_username` y `target_email` quitando el prefijo `__deleted_<pk>_`.
2. Consulta `User.all_objects.filter(..., deleted_at__isnull=True).exclude(pk=self.pk)`.
3. Si existe un usuario activo usando el mismo `username` o `email`, lanza `ValidationError` impidiendo la restauración.

---

## 📝 Flujo Web de Registro y Aprobación de Cuentas

> **Nota arquitectónica:** El registro y la aprobación de `RegistrationRequest` se ejecutan **exclusivamente mediante vistas web HTML** (`core/web/urls/auth_urls.py` y `managers_urls.py`). La API REST de `core` está montada en `/api/v1/auth/` y provee únicamente autenticación JWT y perfil `/me/`.

```mermaid
sequenceDiagram
    participant Web as Navegador Público
    participant Mgmt as Panel /management/requests/
    participant DB as MariaDB

    Web->>DB: POST /register/ (register_request_view → RegistrationRequest)
    Note over DB: status = 'pending'
    Mgmt->>DB: POST /management/requests/<id>/approve/ (approve_request_view)
    
    rect rgb(240, 248, 255)
        Note over DB: RegistrationRequest.approve(approved_by)
        DB->>DB: Validar unicidad de username/email activos (all_objects)
        DB->>DB: Generar clave temporal con secrets.token_urlsafe(12)
        DB->>DB: Crear User con password_change_required=True
        DB->>DB: Actualizar status='approved', reviewed_by, reviewed_at
    end
    
    DB-->>Mgmt: Retorna (user, temp_password) y notifica por email
    Web->>DB: Primer login → cambio obligatorio en /password/change/
```

* **Contraseña Temporal:** generada con `secrets.token_urlsafe(12)`.
* **Cambio Obligatorio:** `password_change_required=True`; `password_change_view` (`/password/change/`) desmarca el flag y actualiza el hash de sesión (`update_session_auth_hash`).
* **Recuperación de contraseña (`/password/reset/`):** las vistas `password_reset_request_view` y `password_reset_confirm_view` son stubs temporales sin envío real de correo; se mantienen porque `templates/core/auth/login.html` y `templates/core/auth/password_change.html` enlazan a `core_web:password_reset_request`.
* **Paridad API / Admin:** `CustomTokenObtainSerializer` (claves cortas en JWT y body), `UserMeSerializer` (`/api/v1/auth/me/`) y `UserAdmin` (`fieldsets` y `add_fieldsets`) exponen los 11 flags RBAC de `User`.
