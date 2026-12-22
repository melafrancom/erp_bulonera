---
type: guide
domain: core
apps: [core]
status: active
updated: 2026-12-22
summary: "Guía de ejecución condicional en Docker de las pruebas del módulo core."
tags: [obsidian/ops, domain/core]
---

# Tests — Módulo Core

> **Mapa neuronal:** **Módulo:** [core](../README.md) · [user_roles](../docs/user_roles.md) | **Relacionados:** [customers/tests](../../customers/tests/README.md) · [products/tests](../../products/tests/README.md)

> **Política de ejecución:** En **BULONERA ERP**, todo comando Django y `pytest` se ejecuta exclusivamente dentro del contenedor Docker `web` y **únicamente bajo solicitud expresa del usuario**.

## Ejecutar todas las pruebas de `core`
```powershell
docker-compose exec -e DJANGO_SETTINGS_MODULE=erp_crm_bulonera.settings.test web pytest core/tests/ -v
```

## Suites disponibles (`core/tests/`)
| Archivo | Alcance |
|---|---|
| `core/tests/test_models.py` | `User`, soft-delete/restore, `RegistrationRequest`, `UserPreference`, `Notification` |
| `core/tests/test_forms.py` | `LoginForm`, `RegistrationRequestForm`, `UserEditForm`, `UserPreferenceForm` |
| `core/tests/test_views.py` | Vistas de autenticación y panel de managers |
| `core/tests/test_api.py` | Paridad de los 11 flags RBAC en JWT, `/api/v1/auth/me/` y `UserAdmin` |
| `core/tests/test_notifications.py` | `NotificationService` y endpoints JSON de notificaciones |
| `core/tests/test_tags.py` | Filtros de `core_tags.py` (`get_item`, `replace`, `price_display`) |
| `core/tests/test_integration.py` | Flujos integrados de extremo a extremo en `core` |

## Ejecutar una suite puntual
```powershell
docker-compose exec -e DJANGO_SETTINGS_MODULE=erp_crm_bulonera.settings.test web pytest core/tests/test_models.py -v
docker-compose exec -e DJANGO_SETTINGS_MODULE=erp_crm_bulonera.settings.test web pytest core/tests/test_notifications.py -v
```

## Convenciones para nuevas pruebas
1. Ubicar los archivos en `core/tests/test_*.py` respetando `test-standardization`.
2. Usar `DJANGO_SETTINGS_MODULE=erp_crm_bulonera.settings.test` (SQLite/locmem, throttles desactivados, sin envelope DRF).
3. No ejecutar comandos de testing o instalación de paquetes (`pip`) en el host.
