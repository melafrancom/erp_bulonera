---
type: app
domain: api
app: api
status: active
updated: 2026-12-22
summary: "Infraestructura global DRF /api/v1/: EnvelopeRenderer, custom_exception_handler + trace_id, ERPPageNumberPagination, throttling y APILoggingMiddleware."
tags: [obsidian/app, domain/api]
---

# 📦 Módulo API — Cerebro Local

> **Mapa neuronal:** **Docs internas:** [api_standards](docs/api_standards.md) | **Módulos relacionados:** [common](../common/README.md) · [core](../core/README.md) · [sales](../sales/README.md) · [erp_crm_bulonera](../erp_crm_bulonera/README.md)
> **Flujos transversales (local):** `_COMMUNITY_BaseModel Immutable Audit and API Envelope.md` · `_COMMUNITY_Auth RBAC and Module Permissions.md` · `_COMMUNITY_PWA Offline Sync and Conflict Resolution.md`

## 🎯 Propósito
El módulo `api` encapsula la infraestructura técnica transversal de la API REST expuesta mediante **Django REST Framework (DRF)** bajo `/api/v1/`. No define modelos ORM; centraliza la envoltura JSON estándar (`EnvelopeRenderer`), el manejo estructurado de excepciones con `trace_id`, la paginación acotada, las clases de rate limiting (`LoginRateThrottle`, `SyncThrottle`, `BurstThrottle`) y el middleware de observabilidad con redacción de PII.

## 🔗 Dependencias y Grafo
* **Consume de:**
  * [`common`](../common/README.md) (`common.exceptions`: `ValidationError`, `ConflictError`, `NotFoundError`, manejadas de forma transparente en `api/exceptions.py`)
  * [`erp_crm_bulonera`](../erp_crm_bulonera/README.md) (wiring en `settings/base.py`: `REST_FRAMEWORK`, `MIDDLEWARE`, `LOGGING`; overrides en `settings/test.py`)
* **Es consumido por:**
  * Todas las APIs de dominio del ERP (`/api/v1/*`) de forma global vía `REST_FRAMEWORK` y `MIDDLEWARE` (`sales/api/`, `products/api/`, `customers/api/`, `inventory/api/`, `bills/api/`, `payments/api/`, `suppliers/api/`, `expenses/api/`, `afip/api/`, `reports/api/`, `workspace/api/`)
  * [`core`](../core/README.md) (importación directa de `LoginRateThrottle` en `core/api/views/auth_views.py:CustomTokenObtainView`)

## 🛠️ Componentes Clave (5 Módulos Python)
* **`renderers.py` (`EnvelopeRenderer`)**: Envuelve respuestas JSON exitosas en `{success: true, data, meta}` (`meta: null` en unitarias o `{pagination: {...}}` en paginadas). Omite errores (`status >= 400`) y evita doble envoltura si `'success' in data`.
* **`exceptions.py` (`custom_exception_handler`)**: Manejador global en 3 niveles (DRF + `TOKEN_EXPIRED` → `common.exceptions` → HTTP `500` con traceback solo si `DEBUG=True`). Incluye `STATUS_TO_CODE`, `_build_error_response`, `_extract_message`, `_extract_details` y `_log_handled` (logger `api.errors`).
* **`pagination.py` (`ERPPageNumberPagination`)**: Extiende `PageNumberPagination` con `page_size = 100`, `page_size_query_param = 'page_size'`, `max_page_size = 200`, inyectando `page`, `page_size` y `total_pages`.
* **`throttling.py` (`LoginRateThrottle`, `SyncThrottle`, `BurstThrottle`)**: Rate limiters especializados con `_SafeRateThrottleMixin` (`get_rate()` captura `ImproperlyConfigured`/`KeyError` para tests aislados): login JWT (`5/min` por IP), sincronización PWA (`50/hour` por usuario) y endpoints pesados (`10/hour` por usuario, apilado con `UserRateThrottle` en 7 endpoints).
* **`middleware.py` (`APILoggingMiddleware`)**: Registra métricas de latencia (`time.monotonic()`) únicamente para `/api/*` en el logger `api` (`logs/api.log`), enmascara CUITs en path (`_redact_pii`) e inyecta cabecera HTTP `X-Trace-Id` cuando el payload de error contiene `trace_id`.

## ⚙️ Wiring Global y Tests
* **`erp_crm_bulonera/settings/base.py`:** Registra `api.middleware.APILoggingMiddleware`, `DEFAULT_PAGINATION_CLASS`, `DEFAULT_RENDERER_CLASSES`, `EXCEPTION_HANDLER`, `DEFAULT_THROTTLE_RATES`, `URLPathVersioning` (`v1`), `JWTAuthentication` + `SessionAuthentication`, `IsAuthenticated`, filtros (`DjangoFilterBackend`), ISO-8601, `COERCE_DECIMAL_TO_STRING`, `drf-spectacular` (`/api/schema/`, `/api/docs/`, `/api/redoc/`) y los loggers `api` (`logs/api.log`) y `api.errors` (`level='WARNING'`, `handlers=['api_file', 'error_file', 'mail_admins']`: 4xx van solo a `api_file`; 5xx alcanzan `error_file` y `mail_admins`).
* **`erp_crm_bulonera/settings/test.py`:** Desactiva throttles (`DEFAULT_THROTTLE_CLASSES=[]`, rates `None`) y reemplaza `EnvelopeRenderer` por el renderer JSON estándar de DRF para tests heredados.
* **Tests unitarios (`api/tests/`):** `test_exceptions.py`, `test_middleware.py`, `test_pagination.py`, `test_renderers.py`, `test_throttling.py` (ejecución condicional únicamente bajo pedido expreso en Docker `web`).

## 🔎 Mapa Rápido de Símbolos (`codebase-memory-mcp`)
En `search_graph`, usar `file_pattern` con **glob** (ej. `"api/*"`):
* Clases: `EnvelopeRenderer`, `ERPPageNumberPagination`, `APILoggingMiddleware`, `LoginRateThrottle`, `SyncThrottle`, `BurstThrottle` (`file_pattern="api/*"`, `label="Class"`)
* Funciones: `custom_exception_handler`, `_build_error_response`, `_extract_message`, `_extract_details`, `_log_handled` (`file_pattern="api/exceptions.py"`, `label="Function"`)

## 📝 Documentación de Detalle (`docs/`)
* [Estándares de API y Envoltura JSON](docs/api_standards.md): Contrato exacto de payloads, catálogo `STATUS_TO_CODE`, paginación, throttling, loggers y redacción PII.
