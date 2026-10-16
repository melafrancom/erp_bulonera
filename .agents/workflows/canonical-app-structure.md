---
description: Checklist de referencia rápida para estructura canónica de apps en BULONERA ERP
---

# Checklist de Estructura Canónica de Apps — BULONERA ERP

> **Fuentes Canónicas:**
> - Reglas y patrones de arquitectura en 4 capas: [`django-canonical`](../skills/django-canonical/SKILL.md)
> - Protocolo de descubrimiento y diseño de planes: [`architecture-design.md`](architecture-design.md)
> - Estándar de pruebas por capa y condicionalidad: [`test-standardization`](../skills/test-standardization/SKILL.md)
> - Entorno de ejecución en Docker: [`docker-environment`](../skills/docker-environment/SKILL.md)
> - Principios globales y gobernanza: [`agent-core-rules`](../skills/agent-core-rules/SKILL.md)

Este documento sirve como checklist de verificación rápida para agentes al planificar, crear o auditar aplicaciones en BULONERA ERP:

---

## 1. Árbol de Estructura Canónica (Modular y Proporcional)

```text
{app}/
├── models.py                   ← Modelos Django (heredando de BaseModel si altera esquema)
├── admin.py                    ← Configuración del Django Admin
├── apps.py                     ← AppConfig (con ready() para signals si aplica)
├── signals.py                  ← Django signals locales (opcional)
├── services.py                 ← Lógica de negocio y transacciones (o paquete services/)
├── tasks.py                    ← Tareas asíncronas Celery (solo si la app las implementa)
├── migrations/                 ← Migraciones Django
│
├── api/                        ← Capa de API REST (solo si la app expone endpoints REST)
│   ├── __init__.py             ← Opcional: exporta símbolos de la API
│   ├── serializers.py          ← Serializadores DRF (o paquete serializers/)
│   ├── views/                  ← ViewSets con AuditMixin + ModulePermission + IsAuthenticated
│   │   ├── __init__.py
│   │   └── views.py
│   └── urls/                   ← Router y URLs de la API
│       ├── __init__.py         ← Exporta urlpatterns y app_name
│       └── urls.py
│
├── web/                        ← Capa Web tradicional (solo si la app expone vistas HTML)
│   ├── __init__.py
│   ├── forms.py                ← Django Forms (si aplica)
│   ├── views/                  ← Vistas tradicionales Django
│   │   ├── __init__.py
│   │   └── views.py
│   └── urls/                   ← URLs web del módulo
│       ├── __init__.py
│       └── urls.py
│
└── tests/                      ← Tests automatizados por capa (condicional)
    ├── __init__.py
    ├── conftest.py             ← Fixtures específicas de dominio de la app
    ├── test_models.py          ← Guards, validadores clean(), properties y signals
    ├── test_services.py        ← Lógica de negocio, invariantes y transacciones
    ├── test_api.py             ← Endpoints REST DRF (solo si expone API)
    ├── test_web.py             ← Vistas HTML, templates y contexto (solo si expone web)
    └── test_tasks.py           ← Tareas Celery (solo si implementa tasks.py)
```

---

## 2. Checklist de Verificación de Capas y Reglas Operativas

- [ ] **Preservación de Apps Existentes:** Se respeta la estructura y convenciones vigentes de cualquier app preexistente en el repositorio (ej. `urls_web.py`, nombres de endpoints o carpetas existentes), salvo pedido o autorización explícita de migración por parte del usuario. Queda prohibido normalizar o refactorizar masivamente apps funcionales heredadas.
- [ ] **Capas y Archivos Condicionales (Sin Vistas/URLs en Raíz):**
  - Para módulos nuevos, nunca ubicar `views.py` ni `urls.py` en la raíz de la app.
  - La capa de transporte se organiza en `api/` (JSON) y/o `web/` (HTML) según lo que la app requiera.
  - Si la app es exclusivamente API o exclusivamente Web, implementa solo la capa requerida y omite la otra. **Queda prohibido crear directorios vacíos o placeholders como `web/` vacío**.
  - Omitir `tasks.py` si la app no tiene tareas asíncronas de Celery.
- [ ] **Lógica de Negocio en Servicios:** Cálculos de dominio, validaciones complejas, consultas ORM coordinadas y mutaciones de estado residen exclusivamente en `services.py` (o paquete `services/`), nunca en vistas, serializers ni forms. Mutaciones multi-tabla usan `@transaction.atomic`.
- [ ] **Seguridad y Permisos en API (Contexto ERP):**
  - ViewSets y endpoints en `api/views/` deben aplicar la combinación canónica del ERP: `AuditMixin` + `ModulePermission` + `IsAuthenticated` (agregando permisos adicionales de DRF cuando el endpoint lo requiera, sin reemplazar esta tríada base).
  - Serializers van siempre en `api/serializers.py` (o paquete `serializers/`), nunca declarados de forma inline en vistas o ViewSets.
- [ ] **Exportaciones `__all__` Acotadas:**
  - Limitar la exportación de `__all__` a los paquetes que definen una interfaz pública contractual (ej. `api/urls/__init__.py` exportando `urlpatterns` y `app_name`).
  - No forzar reexportaciones generales en `api/__init__.py` que puedan generar dependencias circulares; la reexportación en `api/__init__.py` es opcional.
- [ ] **Routing en `erp_crm_bulonera/urls.py` (Apps Nuevas o Migradas):**
  - Registrar exclusivamente la ruta de cada capa que la app implemente:
    - *Si expone API REST:* `path('api/v1/{app}/', include('{app}.api.urls', namespace='{app}_api')),`
    - *Si expone vistas Web:* `path('{app}/', include('{app}.web.urls', namespace='{app}_web')),`
  - Preservar las rutas y namespaces existentes de las apps heredadas sin alterarlas unilateralmente.
- [ ] **Tests Proporcionales y Condicionales (`tests/`):**
  - La creación y ejecución de tests está estrictamente condicionada a la solicitud del usuario o directiva de mayor prioridad, según [`test-standardization`](../skills/test-standardization/SKILL.md).
  - Cuando se soliciten, nombrar archivos por capa (`test_models.py`, `test_services.py`, `test_api.py`, `test_web.py`, `test_tasks.py`), creando únicamente los archivos correspondientes a capas reales de la app.
  - **Prohibido commitear archivos de test vacíos, con `pass` o sin aserciones reales.**
  - Ejecutar exclusivamente en Docker mediante:
    `docker-compose exec -e DJANGO_SETTINGS_MODULE=erp_crm_bulonera.settings.test web pytest {app}/tests/ -v`
