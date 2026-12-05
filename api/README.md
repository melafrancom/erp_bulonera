---
type: app
domain: api
app: api
status: active
updated: 2026-12-04
summary: "Infraestructura global DRF /api/v1/: EnvelopeRenderer, custom_exception_handler + trace_id, ERPPageNumberPagination y throttling."
tags: [obsidian/app, domain/api]
---

# 📦 Módulo API — Cerebro Local

> **Mapa neuronal:** **Docs internas:** [api_standards](docs/api_standards.md) | **Módulos relacionados:** [common](../common/README.md) · [core](../core/README.md) · [sales](../sales/README.md) · [erp_crm_bulonera](../erp_crm_bulonera/README.md)
> **Flujos transversales (local):** `_COMMUNITY_BaseModel Immutable Audit and API Envelope.md` · `_COMMUNITY_Auth RBAC and Module Permissions.md` · `_COMMUNITY_PWA Offline Sync and Conflict Resolution.md`

## 🎯 Propósito
El módulo `api` encapsula la infraestructura técnica global de la API REST expuesta mediante **Django REST Framework (DRF)**. No contiene modelos comerciales de base de datos; en su lugar, centraliza las políticas del sistema respecto al formato unificado de respuestas (JSON enveloping), el manejo global de excepciones y códigos de error impositivos/comerciales, la paginación estándar de registros, los middlewares de monitoreo de peticiones HTTP, y las restricciones de frecuencia de tráfico (throttling).

## 🔗 Dependencias y Grafo
*   **Consume de:**
    *   Ninguno (es infraestructura del framework).
*   **Es consumido por:**
    *   Todas las APIs de negocio expuestas en el ERP (`sales/api/`, `inventory/api/`, `bills/api/`, `payments/api/`, etc.) para dar formato consistente a sus respuestas y aplicar políticas globales de control.

## 🛠️ Componentes Clave (No-Modelos)
Al ser un módulo puramente de infraestructura, consta de los siguientes archivos de configuración global:
*   **`exceptions.py`**: Intercepta todos los errores no controlados (errores de validación, fallos de permisos, excepciones de base de datos) y los traduce a una respuesta estructurada JSON limpia y con códigos legibles.
*   **`renderers.py`**: Formatea automáticamente todas las respuestas exitosas y con error en una envoltura única (Envelope JSON).
*   **`pagination.py`**: Implementa la clase `ERPPageNumberPagination`, definiendo el tamaño de página por defecto (100 registros) y la estructura de metadatos de paginación (`count`, `next`, `previous`).
*   **`throttling.py`**: Define el control de tasa de peticiones, implementando límites específicos de PWA Offline (`SyncThrottle`) para proteger la base de datos de picos de carga.
*   **`middleware.py`**: Middleware de logging de peticiones REST para diagnóstico de endpoints.

## ⚡ Servicios y Middleware
*   `custom_exception_handler(exc, context)`: Transforma excepciones del sistema (ej. Django ValidationError o fallos de conexión) en estructuras estandarizadas de API REST, logueando en `logs/api.log` con nivel `ERROR`.
*   `EnvelopeRenderer`: Renderer que asegura que toda respuesta de DRF se devuelva con el formato de envoltura común (envelope `{success, data, meta}`).

## 📝 Documentación de Detalle
*   [Estándares de API y Envoltura JSON](docs/api_standards.md): Estructura del payload JSON, manejo centralizado de excepciones y especificaciones técnicas de paginación.
