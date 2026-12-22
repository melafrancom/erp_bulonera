---
type: architecture
domain: api
apps: [api, common, core, erp_crm_bulonera]
status: active
updated: 2026-12-22
summary: "Estándares REST reales de BULONERA ERP: EnvelopeRenderer, custom_exception_handler + trace_id, ERPPageNumberPagination, throttling y APILoggingMiddleware."
tags: [obsidian/architecture, domain/api]
---

# 📡 Estándares de API y Envoltura JSON

> **Mapa neuronal:** **Módulo:** [api](../README.md) | **Relacionados:** [common](../../common/README.md) · [base_model_audit](../../common/docs/base_model_audit.md) · [core](../../core/README.md) · [sales](../../sales/README.md) · [erp_crm_bulonera](../../erp_crm_bulonera/README.md)

Este documento detalla el contrato técnico efectivo aplicado a la API REST `/api/v1/` de **BULONERA ERP** en producción y desarrollo, garantizando consistencia de payloads, correlación de errores (`trace_id`), paginación acotada y observabilidad sin exposición de PII.

---

## 🔄 Flujo de Request / Response en `api/`

```mermaid
flowchart LR
    REQ["Request /api/v1/*"] --> MW["APILoggingMiddleware<br/>(timer monotonic)"]
    MW --> THR["Throttling<br/>(anon / user / login / sync / burst)"]
    THR --> VIEW["DRF ViewSet / APIView<br/>(JWT / Session + RBAC)"]
    VIEW -->|"HTTP < 400"| REN["EnvelopeRenderer<br/>{success: true, data, meta}"]
    VIEW -->|"Excepción"| EXC["custom_exception_handler<br/>{success: false, error: {code, trace_id}}"]
    REN & EXC --> OUT["APILoggingMiddleware<br/>(_redact_pii + X-Trace-Id → logger 'api')"]
```

---

## ✉️ Envoltura de Respuesta Exitosa (`EnvelopeRenderer`)

Implementada en [api/renderers.py](../renderers.py) y configurada en `REST_FRAMEWORK['DEFAULT_RENDERER_CLASSES']` de `erp_crm_bulonera/settings/base.py`:

### 1. Respuesta Unitaria o Lista No Paginada
```json
{
  "success": true,
  "data": {
    "id": 42,
    "number": "VTA-20261222-00001",
    "total": "5400.00"
  },
  "meta": null
}
```

### 2. Respuesta Paginada (`ERPPageNumberPagination`)
Cuando DRF devuelve un diccionario con `results` y `count`, `EnvelopeRenderer` extrae los resultados hacia `data` y mueve los metadatos hacia `meta.pagination`:

```json
{
  "success": true,
  "data": [
    { "id": 1, "name": "Bulón Hexagonal 1/4 x 1" }
  ],
  "meta": {
    "pagination": {
      "count": 1450,
      "next": "https://erp.buloneraalvear.online/api/v1/sales/sales/?page=2",
      "previous": null,
      "page": 1,
      "page_size": 100,
      "total_pages": 15
    }
  }
}
```

### 3. Reglas de No-Envoltura
- **Respuestas de error (`status_code >= 400`):** No se envuelven; ya fueron formateadas por `custom_exception_handler`.
- **Guard defensivo:** Si el payload es un `dict` que ya contiene la clave `'success'`, se serializa tal cual para evitar doble envoltura.
- **Renderer navegable DRF:** En `DEBUG=True`, `settings/base.py` habilita también el renderer navegable de DRF (BrowsableAPIRenderer) para inspección local; en producción ambos slots resuelven a `EnvelopeRenderer`.

---

## 🛡️ Manejador Global de Excepciones (`custom_exception_handler`)

Implementado en [api/exceptions.py](../exceptions.py) y registrado en `REST_FRAMEWORK['EXCEPTION_HANDLER']`. Reemplaza al antiguo handler de `common.exceptions`, manteniendo activas las clases de excepción de negocio de `common`.

### Estructura Canónica de Error
```json
{
  "success": false,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "customer: Este campo es requerido.",
    "details": {
      "customer": ["Este campo es requerido."]
    },
    "trace_id": "d4e28c6a-7b31-4190-b1a7-f982142e05cb"
  }
}
```

### Flujo de Resolución en 3 Niveles
1. **Excepciones DRF (`drf_exception_handler`):**
   - Traduce el `status_code` mediante `STATUS_TO_CODE`.
   - Extrae un mensaje legible (`_extract_message`) y detalles por campo solo en HTTP `400` (`_extract_details`, excluyendo `detail` y `error_code`).
   - **Caso especial JWT:** `AuthenticationFailed` con `default_code == 'token_not_valid'` devuelve código `TOKEN_EXPIRED`.
2. **Excepciones de Dominio (`common.exceptions`):**
   - `ValidationError` → HTTP `400`, `code = exc.error_code`, `details = exc.details`.
   - `ConflictError` → HTTP `409`, `code = 'CONFLICT'`, `details = exc.conflict_data`.
   - `NotFoundError` → HTTP `404`, `code = 'NOT_FOUND'`, `details` con `resource_type` / `resource_id` si están presentes.
3. **Excepciones No Controladas → HTTP `500`:**
   - Registra el traceback completo en el logger `api.errors` (`error_file` + `mail_admins`).
   - En producción (`DEBUG=False`), responde mensaje genérico (`"Error interno del servidor. Contacte soporte."`) y `details: {}`.
   - Solo cuando `DEBUG=True` expone `exception_type` y `traceback`.

### Catálogo `STATUS_TO_CODE`
| HTTP Status | Código Canónico |
|---|---|
| `400` | `VALIDATION_ERROR` |
| `401` | `AUTHENTICATION_REQUIRED` (`TOKEN_EXPIRED` si `token_not_valid`) |
| `403` | `PERMISSION_DENIED` |
| `404` | `NOT_FOUND` |
| `405` | `METHOD_NOT_ALLOWED` |
| `409` | `CONFLICT` |
| `422` | `BUSINESS_RULE_VIOLATION` |
| `429` | `RATE_LIMITED` |
| `500` | `INTERNAL_ERROR` |

> **Nota sobre errores ARCA/AFIP:** `api/exceptions.py` no define un código especial `afip_error`; las excepciones de dominio capturadas en vistas de `bills`/`afip` se devuelven como `VALIDATION_ERROR`, `BUSINESS_RULE_VIOLATION` o `INTERNAL_ERROR` según el HTTP status.

---

## 📊 Estándar de Paginación (`ERPPageNumberPagination`)

Definida en [api/pagination.py](../pagination.py) y configurada globalmente en `DEFAULT_PAGINATION_CLASS`:
- **`page_size` por defecto:** `100` registros (documentado en `ERPPageNumberPagination`).
- **Parámetros de query:** `?page=1` (1-indexado) y `?page_size=N` (`page_size_query_param = 'page_size'`).
- **Límite máximo:** `max_page_size = 200` (protección de memoria/CPU en VPS).
- **Metadatos inyectados:** `page`, `page_size` y `total_pages` (`math.ceil(count / page_size)` si `count > 0`, o `0`).

---

## 🚦 Control de Frecuencia (Throttling)

Configurado en `erp_crm_bulonera/settings/base.py` (`DEFAULT_THROTTLE_RATES`) e implementado en [api/throttling.py](../throttling.py):

| Scope | Clase | Límite | Uso Actual |
|---|---|---|---|
| `anon` | `AnonRateThrottle` | `10/hour` | Global por IP (anónimos) |
| `user` | `UserRateThrottle` | `1000/hour` | Global por usuario autenticado |
| `login` | `LoginRateThrottle` | `5/min` | Por IP en `CustomTokenObtainView` (`core/api/views/auth_views.py`); `_SafeRateThrottleMixin.get_rate()` captura `(ImproperlyConfigured, KeyError)` |
| `sync` | `SyncThrottle` | `50/hour` | Por usuario en `SyncViewSet` (`/api/v1/sales/sync/`); `_SafeRateThrottleMixin.get_rate()` |
| `burst` | `BurstThrottle` | `10/hour` | Por usuario, apilado con `UserRateThrottle` en 7 endpoints pesados: `QuoteViewSet.{pdf,stats}`, `SaleViewSet.stats`, `ProductViewSet.{export_excel,export_for_web}`, `reports.api.views.export_views.{pnl_export_view,cashflow_export_view}` |

Ante exceso de tasa, DRF genera HTTP `429` y `custom_exception_handler` retorna:
```json
{
  "success": false,
  "error": {
    "code": "RATE_LIMITED",
    "message": "Request was throttled. Expected available in 72 seconds.",
    "details": {},
    "trace_id": "a1b2c3d4-..."
  }
}
```

---

## 🔍 Observabilidad, Redacción PII y Loggers (`APILoggingMiddleware`)

Implementado en [api/middleware.py](../middleware.py) y registrado en `MIDDLEWARE` (`settings/base.py`):
- **Alcance:** Procesa únicamente rutas que inician con `/api/`.
- **Métrica:** Mide latencia con `time.monotonic()` en milisegundos.
- **Redacción PII (`_redact_pii`):** Enmascara CUITs en el path con `/***REDACTED***/` usando `/(?:\d{11}|\d{2}-\d{8}-\d)/` (11 dígitos continuos o con guiones).
- **Correlación `X-Trace-Id`:** Si `response.data['error']['trace_id']` existe, inyecta la cabecera HTTP `X-Trace-Id`.
- **Niveles y separación de loggers (`settings/base.py`):**
  - Logger `api` (`APILoggingMiddleware`): `INFO` (2xx/3xx), `WARNING` (4xx), `ERROR` (5xx) → `logs/api.log` (10 MB, 5 backups) + consola.
  - Logger `api.errors` (`custom_exception_handler`): nivel `WARNING` → `handlers: ['api_file', 'error_file', 'mail_admins']`. Los `4xx` (`WARNING` en `_log_handled`) se escriben en `logs/api.log` con `trace_id`, `user_id` y clase de excepción, mientras `error_file` (`level='ERROR'`) y `mail_admins` (`level='ERROR'` + `require_debug_false`) solo reciben `5xx`.

---

## 🧪 Comportamiento en Testing (`erp_crm_bulonera/settings/test.py`)

En el entorno de pruebas (`DJANGO_SETTINGS_MODULE=erp_crm_bulonera.settings.test`):
- `DEFAULT_THROTTLE_CLASSES` se vacía y todos los rates (`anon`, `user`, `sync`, `burst`, `login`) se fijan en `None`.
- `DEFAULT_RENDERER_CLASSES` se reemplaza por el renderer estándar de DRF (JSONRenderer, sin envoltura `{success, data, meta}`) para compatibilidad con tests heredados.
- La suite unitaria propia en `api/tests/` (`test_exceptions.py`, `test_middleware.py`, `test_pagination.py`, `test_renderers.py`, `test_throttling.py`) prueba cada clase de forma directa.
