# 🧠 BULONERA ERP — Cerebro del Proyecto

> Documento central de arquitectura, topología operativa y referencia técnica de BULONERA ERP. Cargado al inicio de cada sesión para orientación general. Para directivas normativas específicas o procedimientos detallados, seguir los enlaces a las fuentes canónicas.

---

## 1. Fuentes de Verdad y Vigencia

Este documento consolida el estado arquitectónico y operativo del sistema. Cuando surjan discrepancias con guías operativas o reglas normativas, rigen las siguientes fuentes canónicas:

| Dominio | Fuente Canónica | Propósito / Alcance |
|---|---|---|
| **Arquitectura en 4 Capas** | [.agents/skills/agent-core-rules](.agents/skills/agent-core-rules/SKILL.md) y [.agents/skills/django-canonical](.agents/skills/django-canonical/SKILL.md) | Principios de diseño, desacoplamiento, ubicación de lógica exclusiva en servicios. |
| **Entorno Containerizado** | [.agents/skills/docker-environment](.agents/skills/docker-environment/SKILL.md) | Ejecución exclusiva en contenedor `web`. Ciclo persistente de dependencias vía rebuild. |
| **Política de Pruebas** | [.agents/skills/test-standardization](.agents/skills/test-standardization/SKILL.md) y [.agents/skills/verification-before-completion](.agents/skills/verification-before-completion/SKILL.md) | Ejecución condicional a pedido expreso del usuario. Verificación proporcional sin sobre-testeo. |
| **Interfaz y Plantillas** | [.agents/skills/template-standardization](.agents/skills/template-standardization/SKILL.md), [.agents/skills/design-quality](.agents/skills/design-quality/SKILL.md) y [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md) | Sistema de diseño de interfaces operativas densas, accesibilidad, anti-slop y tipografía Inter. |
| **Contexto Fiscal y Negocio** | [.agents/skills/enterprise-context](.agents/skills/enterprise-context/SKILL.md) | Identidad fiscal, AFIP/ARCA, CUIT, regímenes de IVA e IIBB, y reglas comerciales de bulonería. |
| **Identidad de Marca y Marketing** | [.agents/skills/product-marketing-context](.agents/skills/product-marketing-context/SKILL.md) | Posicionamiento B2B/B2C, audiencias (ICPs), fichas técnicas y tono de comunicación comercial. |
| **Seguridad e Infraestructura** | [SecurityChecklist.md](SecurityChecklist.md) y [.agents/skills/cybersecurity-audit](.agents/skills/cybersecurity-audit/SKILL.md) | Hardening de VPS, SSH Ed25519, UFW Zero-Trust, backups cifrados AES-256 y auditorías estáticas. |
| **Gobernanza de Agentes** | [.agents/AGENTS.md](.agents/AGENTS.md) y [.agents/README.md](.agents/README.md) | Protocolo Graph First, rigor fáctico, convenciones de commits y catálogo operativo de herramientas. |

---

## 2. Contexto del Proyecto y Arquitectura Dual

BULONERA ERP opera en el directorio `/var/www/erp/` del servidor de producción, coexistiendo con la tienda pública de comercio electrónico preexistente alojada en `/var/www/bulonera/`. Ambas aplicaciones están estructuradas como PWA y consumen sus respectivas API REST.

### Relación entre Aplicaciones

```
Servidor Hostinger (212.85.12.132)
├── /var/www/erp/              ← BULONERA ERP (Django + DRF + Celery + uWSGI)
│   ├── Base de Datos:         erp_db (MariaDB 10.11 nativo, usuario: erp_user)
│   └── Dominio:               https://erp.buloneraalvear.online
├── /var/www/bulonera/         ← Web Comercial (Django e-commerce)
│   ├── Base de Datos:         buloneraalvearDB (MariaDB 10.11 nativo, usuario: bulonera_user)
│   └── Dominio:               https://buloneraalvear.online
└── /var/www/shared/media/     ← Directorio compartido de medios (fotos de productos, comprobantes y PDFs)
```

- **Aislamiento de Datos:** Las aplicaciones **NO** comparten base de datos MariaDB, instancias de Redis ni configuraciones de Django.
- **Directorio de Medios Compartido:** Ambas aplicaciones leen y escriben en `/var/www/shared/media/` para unificar imágenes de catálogo y comprobantes descargables.
- **Acceso Web:** Ambos dominios cuentan con certificados SSL gestionados por OpenLiteSpeed (reverse proxy).
- **Consola OpenLiteSpeed:** Puerto 7080 cerrado por defecto en el firewall WAN. Se habilita bajo demanda mediante `sudo ols-open` (auto-cierre a 60 min) o túnel SSH local (`ssh -L 7080:127.0.0.1:7080 adminbuloneraalvear@erp.buloneraalvear.online`).
- **Acceso SSH:** Restringido exclusivamente a llaves públicas Ed25519 (`adminbuloneraalvear@erp.buloneraalvear.online`). Autenticación por contraseña deshabilitada a nivel de daemon.

---

## 3. Stack Tecnológico

| Componente | Tecnología | Notas de Implementación |
|---|---|---|
| **Backend** | Python 3.11 + Django 5.0 + Django REST Framework | Arquitectura en 4 capas; lógica concentrada en `services.py`. |
| **Base de Datos** | MariaDB 10.11 (`utf8mb4_spanish_ci`) | Motor InnoDB, locking determinístico por `product_id` en inventario. |
| **Caché / Broker** | Redis (`django-redis`) | Instancia aislada para caché transaccional y broker de Celery. |
| **Cola de Tareas** | Celery + Celery Beat | Tareas asíncronas (comprobantes, facturación diferida, sincronización). |
| **Monitoreo de Tareas** | Flower (`http://localhost:5555`) | Inspección en tiempo real de colas y workers. |
| **Frontend ERP** | TailwindCSS v3 + Alpine.js + Lucide Icons | Interfaz de gestión interna, tablas densas y navegación ágil por teclado. |
| **Autenticación** | Sesión Django (Web HTML) + `JWT Bearer` / `SessionAuthentication` (API DRF) | Cookies seguras (`sessionid`, `csrftoken` con `HttpOnly`, `SameSite=Lax`) y tokens SimpleJWT (`Bearer`). |
| **Contenedores** | Docker Compose (v2) | Topología containerizada de 5 servicios (web, db local, redis, worker, beat, flower). |
| **Servidor Web (Prod)** | OpenLiteSpeed (Reverse Proxy) + uWSGI | uWSGI dentro de contenedor Docker `web`; OLS gestiona SSL y estáticos. |

---

## 4. Entorno de Desarrollo (Docker Local)

### Topología de Servicios

| Contenedor | Imagen / Servicio | Puerto Host | Propósito |
|---|---|---|---|
| `web` | `bulonera_web` | `8000` | Servidor de desarrollo Django (`runserver`) |
| `db` | `bulonera_mariadb` | `3307` | Base de datos MariaDB local |
| `redis` | `bulonera_redis` | `6379` | Broker de Celery y almacenamiento en caché |
| `celery_worker` | `bulonera_celery_worker` | — | Procesamiento asíncrono de tareas |
| `celery_beat` | `bulonera_celery_beat` | — | Programador periódico de tareas |
| `flower` | `bulonera_flower` | `5555` | Dashboard visual de monitoreo de Celery |

### Comandos de Operación Diaria (Local)

```powershell
# Levantar el entorno completo en segundo plano
docker-compose up -d

# Validar integridad del proyecto Django
docker-compose exec web python manage.py check

# Verificar conexión a base de datos
docker-compose exec web python manage.py check --database=default

# Aplicar migraciones pendientes
docker-compose exec web python manage.py migrate

# Estado de migraciones por app
docker-compose exec web python manage.py showmigrations

# Abrir shell interactiva de Django
docker-compose exec web python manage.py shell

# Inspeccionar logs de servicios
docker-compose logs -f web
docker-compose logs -f celery_worker
docker-compose logs --tail=50 redis

# Reiniciar servicios tras cambios de configuración
docker-compose restart web celery_worker celery_beat

# Estado de contenedores
docker-compose ps
```

### Ejecución Condicional de Pruebas

> ⚠️ **Política de Pruebas:** Los tests **NO** se ejecutan de forma automática en cada tarea. Solo se invocan cuando el usuario lo solicita expresamente o una directiva superior lo establece, siguiendo [.agents/skills/test-standardization](.agents/skills/test-standardization/SKILL.md).

```powershell
# Ejecución focalizada de una suite solicitada por el usuario (SIEMPRE con settings de test)
docker-compose exec -e DJANGO_SETTINGS_MODULE=erp_crm_bulonera.settings.test web pytest sales/tests/ -v

# Ejecución de un test unitario específico
docker-compose exec -e DJANGO_SETTINGS_MODULE=erp_crm_bulonera.settings.test web pytest products/tests/test_services.py::test_calculate_cost -v

# Cobertura bajo demanda expreso
docker-compose exec -e DJANGO_SETTINGS_MODULE=erp_crm_bulonera.settings.test web pytest --cov=. --cov-report=term-missing
```

### Settings por Ambiente

| Ambiente | Archivo | `DJANGO_SETTINGS_MODULE` |
|---|---|---|
| **Desarrollo** | `local.py` | `erp_crm_bulonera.settings.local` |
| **Pruebas** | `test.py` | `erp_crm_bulonera.settings.test` |
| **Producción** | `production.py` | `erp_crm_bulonera.settings.production` |

> 🚫 **REGLA CRÍTICA:** Queda terminantemente prohibido ejecutar `python manage.py`, `pytest` o `pip` en el host. Toda interacción corre en el contenedor `web`. Las dependencias nuevas deben incluirse con versión exacta en `requirements.txt` y aplicarse reconstruyendo las imágenes: `docker-compose up -d --build`.

---

## 5. Producción (VPS Hostinger) y Despliegue Controlado

**Servidor:** `212.85.12.132` | **Usuario Operativo:** `adminbuloneraalvear` | **Ruta:** `/var/www/erp/src`

### Protocolo de Despliegue con Autorización Explícita

Toda acción sobre repositorios remotos o servidores productivos requiere **autorización expresa previa del usuario**:

1. **Revisión y Commit Local:** Sugerir y confirmar con el usuario los cambios atómicos en Git (`docs(brain): ...`, `feat(...)`, etc.).
2. **Push a Rama Principal:** Solo tras autorización explícita: `git push origin main`.
3. **Despliegue en Servidor:** Conectarse vía SSH y ejecutar el script canónico:
   ```bash
   sudo ~/deploy_erp.sh
   ```
   *El script orquesta: pull de código, reconstrucción condicional, `migrate --no-input`, `collectstatic --no-input` y reinicio ordenado de contenedores.*
4. **Verificación Post-Despliegue:**
   ```bash
   sudo ~/erp_status.sh
   ```

### Comandos de Operación y Diagnóstico en Producción

```bash
# Estado de servicios en producción
docker compose -f /var/www/erp/src/docker-compose.production.yml ps

# Reiniciar servicios sin recompilación
docker compose -f /var/www/erp/src/docker-compose.production.yml restart

# Logs en tiempo real (persistidos en host; stdout de Docker minimizado)
tail -f /var/www/erp/logs/uwsgi_erp.log       # Solicitudes HTTP y errores uWSGI
tail -f /var/www/erp/logs/django_prod.log     # Excepciones y advertencias Django
tail -f /var/www/erp/logs/celery_worker.log   # Tareas asíncronas en segundo plano
tail -f /var/www/erp/logs/celery_beat.log     # Planificador de tareas periódicas

# Migraciones manuales de emergencia
docker compose -f /var/www/erp/src/docker-compose.production.yml run --rm web python manage.py migrate --no-input

# Diagnóstico de salud interna y conectividad de Celery/Redis (sin exponer credenciales)
docker exec erp_web python manage.py check
docker exec erp_celery_worker celery -A erp_crm_bulonera inspect ping
docker exec erp_web curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8000/api/health/
```

### Backups Cifrados y Respaldo Remoto (Regla 3-2-1)

- **Script Canónico:** `sudo ~/backup_databases.sh`
- **Algoritmo:** Cifrado simétrico AES-256-CBC con derivación PBKDF2 (100.000 iteraciones) y checksum SHA-256 para detectar cambios respecto de una suma confiable. `shred` intenta sobrescribir temporales sin cifrar, sin garantía de borrado físico en SSD, copy-on-write o snapshots.
- **Clave Maestra:** `/root/.backup_vault_key` (permisos estrictos `0400`).
- **Sincronización Offsite:** Subida cifrada automatizada a almacenamiento secundario con `rclone` (retención móvil de 7 días).
- **Procedimientos de Recuperación:** Consultar [SecurityChecklist.md](SecurityChecklist.md).

---

## 6. Estrategia y Estándar de Pruebas

El desarrollo en BULONERA ERP se rige por el principio de **verificación proporcional antes de completar** ([.agents/skills/verification-before-completion](.agents/skills/verification-before-completion/SKILL.md)) y la **política de pruebas condicionales** ([.agents/skills/test-standardization](.agents/skills/test-standardization/SKILL.md)).

### Principios Rectores

1. **Activación Condicional:** No se generan ni ejecutan suites de pruebas de forma arbitraria; se requiere instrucción expresa del usuario o requerimiento formal de la tarea.
2. **Aislamiento en Contenedor:** Los tests se corren estrictamente dentro del contenedor `web` con el archivo de configuración `erp_crm_bulonera.settings.test`.
3. **Estructura Modular por Capas:** Cada aplicación organiza sus pruebas en subcarpetas dedicadas, evitando archivos monolíticos:

```
{app}/tests/
├── __init__.py
├── conftest.py         ← Fixtures locales de la app
├── factories.py        ← Fábricas FactoryBoy para modelos
├── test_models.py      ← Validación de restricciones y BaseModel
├── test_services.py    ← Lógica de negocio crítica (Patrón AAA: Arrange-Act-Assert)
├── test_api.py         ← Endpoints DRF: códigos de estado, serialización y permisos
└── test_web.py         ← Renderizado de vistas HTML y contextos de plantilla
```

### Patrón AAA en Servicios

```python
class TestQuoteService:
    def test_create_quote_success(self, db):
        # 1. Arrange: Preparar datos y precondiciones
        customer = CustomerFactory(name='Acme SRL')
        data = {'customer': customer, 'items': []}
        
        # 2. Act: Ejecutar la lógica de negocio del servicio
        quote = QuoteService.create(data)
        
        # 3. Assert: Verificar invariantes y resultado
        assert quote.id is not None
        assert quote.status == Quote.Status.DRAFT
```

---

## 7. Sistema de Diseño (The Bulonera Pattern)

El frontend del ERP está diseñado para entornos de trabajo internos (mostrador, administración y depósito), priorizando densidad informativa, velocidad operativa, navegación por teclado y legibilidad prolongada.

> **📖 Referencia Canónica:** Consultar [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md), [.agents/skills/template-standardization](.agents/skills/template-standardization/SKILL.md) y [.agents/skills/design-quality](.agents/skills/design-quality/SKILL.md).

### Reglas Esenciales de Interfaz

- **Tipografía Unificada:** Inter (`font-sans`) como tipografía única para títulos y cuerpo. Títulos con `font-semibold tracking-wide` y cifras numéricas, precios o códigos con `tabular-nums`.
- **Paleta Neutra Operativa:** Fondo principal `bg-white` / `dark:bg-slate-950`; contenedor de tabla `bg-slate-50` / `dark:bg-slate-900`; bordes suaves `border-slate-200` / `dark:border-slate-700/50`.
- **Soporte Simétrico Light / Dark:** Toda vista debe declarar explícitamente clases para ambos modos (`bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100`).
- **Accesibilidad y Movimiento:** Transiciones decorativas respetan `motion-reduce:transition-none` o `motion-reduce:duration-0`. Foco visible accesible con `focus-visible:ring-2 focus-visible:ring-blue-500`.

---

## 8. Catálogo de Apps y Módulos Activos

| App / Directorio | Propósito y Responsabilidad |
|---|---|
| [`core`](core/README.md) | Usuarios, autenticación, RBAC, notificaciones internas (`Notification`) y preferencias (`UserPreference`). |
| [`common`](common/README.md) | Modelos base (`BaseModel`), middleware, excepciones globales y utilidades de formato. |
| [`products`](products/README.md) | Catálogo de artículos, listas de precios, costeo de reposición y permisos (`can_manage_products`). |
| [`sales`](sales/README.md) | Presupuestos y ventas de mostrador, sincronización offline PWA y comprobantes internos. |
| [`customers`](customers/README.md) | Clientes, cuentas corrientes, líneas de crédito comercial, refacturación y análisis de aging. |
| [`suppliers`](suppliers/README.md) | Catálogo maestro de proveedores, condiciones de compra y trazabilidad comercial. |
| [`inventory`](inventory/README.md) | Stock físico, depósitos, movimientos y trazabilidad de costo de reposición (`unit_cost`). |
| [`payments`](payments/README.md) | Registro de cobranzas, medios de pago e imputaciones a ventas y comprobantes. |
| [`bills`](bills/README.md) | Facturación legal, integración fiscal ARCA/AFIP, generación de PDF con CAE y notas de crédito. |
| [`expenses`](expenses/README.md) | Gastos operativos (OPEX), clasificación presupuestaria y cuentas contables. |
| [`afip`](afip/README.md) | Integración con Web Services de AFIP/ARCA (WSFE), certificados X.509 y tokens WSAA. |
| [`reports`](reports/README.md) | Reportes gerenciales, cuadro de resultados (P&L), flujo de caja y evolución financiera. |
| [`workspace`](workspace/README.md) | Escritorio personal de trabajo: notas rápidas, tareas pendientes y calendario operativo. |
| [`api`](api/README.md) | Configuración global de la API REST, autenticación unificada y enrutamiento `/api/v1/`. |
| [`erp_crm_bulonera`](erp_crm_bulonera/README.md) | Configuración central del proyecto Django, settings de entorno y orquestación Celery. |
| [`templates`](templates/README.md) | Biblioteca de plantillas HTML base, componentes reutilizables Tailwind y modales Alpine.js. |
| [`deployment`](deployment/README.md) | Manifiestos de Docker, configuración uWSGI, OpenLiteSpeed y scripts de puesta en producción. |
| [`scripts`](scripts/README.md) | Scripts de mantenimiento, auditoría de base de datos y tareas operativas puntuales. |
| [`tmp`](tmp/README.md) | Directorio transitorio para scratch scripts y pruebas locales (excluido de Git). |
| [`.agents`](.agents/README.md) | Catálogo de skills, workflows y directivas rectoras para agentes de inteligencia artificial. |

---

## 9. Arquitectura de URLs

### Vistas Web (Plantillas HTML con Tailwind + Alpine.js)

```
GET /                 → Redirección a /workspace/ si autenticado; pantalla de login si anónimo
GET /workspace/       → workspace/web/views/ (Escritorio personal y accesos rápidos)
GET /settings/        → core/web/views/ (Preferencias de usuario y configuración)
GET /notifications/   → core/web/views/ (Centro de notificaciones internas)
GET /sales/           → sales/web/views/ (Presupuestos, ventas y mostrador)
GET /products/        → products/web/views/ (Catálogo, precios y stock)
GET /bills/           → bills/web/views/ (Facturación fiscal y notas de crédito)
GET /inventory/       → inventory/web/views/ (Movimientos de depósito y ajustes)
GET /payments/        → payments/web/views/ (Gestión de cobranzas)
GET /reports/         → reports/web/views/ (Métricas financieras, P&L y balances)
GET /expenses/        → expenses/web/views/ (Carga y clasificación de gastos)
GET /customers/       → customers/web/views/ (Gestión de clientes y cuentas corrientes)
GET /suppliers/       → suppliers/web/views/ (Proveedores y órdenes de compra)
GET /afip/            → afip/web/views/ (Monitoreo de certificados y estado WSFE)
```

### API REST (`/api/v1/`)

```
/api/v1/workspace/notes/       → NoteViewSet
/api/v1/workspace/tasks/       → TaskViewSet
/api/v1/workspace/events/      → EventViewSet
/api/v1/sales/quotes/          → QuoteViewSet
/api/v1/sales/sales/           → SaleViewSet
/api/v1/sales/sync/            → SaleSyncViewSet (sincronización PWA offline)
/api/v1/products/products/     → ProductViewSet
/api/v1/bills/bills/           → BillViewSet
/api/v1/inventory/stocks/      → StockViewSet
/api/v1/payments/payments/     → PaymentViewSet
/api/v1/expenses/expenses/     → ExpenseViewSet
/api/v1/expenses/categories/   → ExpenseCategoryViewSet
/api/v1/customers/             → CustomerViewSet
/api/v1/suppliers/             → SupplierViewSet
```

---

## 10. Convenciones de Arquitectura en 4 Capas

### Estructura Canónica de Apps

```
{app}/
├── models.py          ← Entidades ORM puras (sin lógica transaccional compleja)
├── services.py        ← Lógica de negocio obligatoria (transacciones, cálculos, side-effects)
├── admin.py           ← Configuración administrativa de Django
├── signals.py         ← Señales desacopladas (invalidación de caché, eventos reactivos)
├── tasks.py           ← Tareas asíncronas para Celery
├── migrations/        ← Migraciones esquemáticas versionadas
├── api/
│   ├── serializers.py ← Serializadores DRF estrictos
│   ├── views/         ← ViewSets con permisos y throttling explícito
│   └── urls/          ← Enrutadores de API REST
├── web/
│   ├── views/         ← Vistas basadas en clases/funciones para templates
│   └── urls/          ← Enrutamiento web tradicional
└── tests/             ← Pruebas unitarias y de integración por capa
```

### Reglas Inmutables del Dominio BULONERA

- **Lógica Concentrada en `services.py`:** Las vistas y viewsets se limitan a validar el request, invocar el servicio pertinente y retornar la respuesta formateada.
- **Política de Costeo por Reposición:** El costo activo del producto se rige por el *Último Precio de Compra / Costo de Reposición* (`Product.cost`). El costo histórico se captura en el momento de la transacción únicamente con fines informativos en `StockMovement.unit_cost` y `SaleItem.unit_cost`.
- **Apareamiento Contable (P&L):** El Costo de Mercadería Vendida (COGS) en `reports` se reconoce en el mismo período fiscal de la factura autorizada (`Invoice.fecha_emision`). Para ventas no facturadas, se emplean rangos `datetime` conscientes de zona horaria sobre `Sale.date` sin invocar funciones de conversión timezone (`CONVERT_TZ`) de MariaDB.
- **Continuidad Operativa en Mostrador:** La venta en mostrador no se bloquea por inventario insuficiente; el sistema admite stock cero o negativo de forma ininterrumpida. El flag `Product.stock_control_enabled` se utiliza para tracking y generación de alertas de reposición (`get_low_stock_products`), no como bloqueo de ventas.
- **Concurrencia en Inventario:** Toda reducción de stock en ventas ordena los ítems por `product_id` previo a la reserva para garantizar locking determinístico libre de deadlocks en MariaDB/InnoDB.
- **Serializadores Aislados:** Los serializadores se definen exclusivamente en `{app}/api/serializers.py`, nunca inline en vistas.

---

## 11. Descubrimiento Semántico y Grafos de Conocimiento

BULONERA ERP cuenta con herramientas estructuradas para explorar el código y su contexto conceptual antes de realizar modificaciones:

```mermaid
flowchart TD
    Req["Requerimiento o Tarea"] --> Step1{"¿Es exploración de código?"}
    Step1 -- Sí --> MCP["codebase-memory-mcp<br>(search_graph, trace_path, get_code_snippet)"]
    Step1 -- No --> Graphify["Graphify MCP / Docs<br>(graphify-out/graph.json, docs/communities/)"]
    MCP -- "Éxito" --> Plan["Planificación de Cambios"]
    MCP -- "Falla o No disponible" --> Fallback["Fallback transparente:<br>Grep / Glob focalizado"]
    Fallback --> Plan
    Graphify --> Plan
```

### 1. Codebase Memory Graph (`codebase-memory-mcp`)
Analiza la estructura física y sintáctica del código Python/Django (AST).
- **Herramientas prioritarias:** `search_graph`, `trace_path`, `get_code_snippet`.
- **Uso:** Rastrear jerarquías de clases, firmas de métodos, orígenes de llamadas y dependencias antes de proponer cambios.
- **Transparencia ante fallas:** Si el servidor MCP no responde o no está configurado, informar explícitamente la limitación al usuario y recurrir a búsquedas textuales focalizadas (`grep`, `glob`), sin declarar falsamente que se consultó el grafo.

### 2. Semantic Context Graph (`Graphify MCP`)
Conecta semánticamente el código con la documentación técnica y de negocio en Obsidian.
- **Archivo de Grafo:** [graphify-out/graph.json](graphify-out/graph.json) (indexa comunidades semánticas del repositorio).
- **Herramientas:** `query_graph`, `find_path`, `get_neighbors`.
- **Mantenimiento en Host:** Para regenerar el grafo tras actualizaciones profundas de documentación o modelos, asegurar que la variable `GEMINI_API_KEY` esté configurada en las variables de entorno del host y ejecutar:
  ```powershell
  graphify .
  ```
  *(Nunca incluir valores de clave ni credenciales de ejemplo en terminales compartidas o scripts).*

### 3. Segundo Cerebro de Negocio y Comunidades
- Cada aplicación cuenta con su `README.md` modular.
- Las notas arquitectónicas de interdependencia entre módulos se documentan en `docs/communities/` bajo el estándar de [.agents/skills/brain-sync](.agents/skills/brain-sync/SKILL.md).

---

## 12. Ecosistema de Agentes de IA: Skills y Workflows

### Catálogo de Skills (15 Especialidades)

| Skill | Activación | Propósito Principal |
|---|---|---|
| [`agent-core-rules`](.agents/skills/agent-core-rules/SKILL.md) | **Siempre activa** | Reglas fundacionales: descubrimiento estructurado, arquitectura en 4 capas y autonomía. |
| [`docker-environment`](.agents/skills/docker-environment/SKILL.md) | **Siempre activa** | Normativa estricta: ejecución exclusiva en contenedor `web` y rebuild de dependencias. |
| [`verification-before-completion`](.agents/skills/verification-before-completion/SKILL.md) | **Siempre activa** | Verificación técnica proporcional y evidencia empírica antes de finalizar tareas. |
| [`django-canonical`](.agents/skills/django-canonical/SKILL.md) | **Por tarea** | Diseño, auditoría y refactorización de aplicaciones bajo el patrón canónico en 4 capas. |
| [`test-standardization`](.agents/skills/test-standardization/SKILL.md) | **Por tarea** | Estándares de tests unitarios y de integración; rige la activación condicional de pruebas. |
| [`template-standardization`](.agents/skills/template-standardization/SKILL.md) | **Por tarea** | Creación y mantenimiento de plantillas HTML, componentes Tailwind v3 y Alpine.js. |
| [`design-quality`](.agents/skills/design-quality/SKILL.md) | **Por tarea** | Estándares visuales, accesibilidad, anti-slop y tipografía Inter en la interfaz operativa. |
| [`enterprise-context`](.agents/skills/enterprise-context/SKILL.md) | **Por tarea** | Consulta de contexto comercial, identidad fiscal, CUIT, regímenes de IVA e IIBB. |
| [`product-marketing-context`](.agents/skills/product-marketing-context/SKILL.md) | **Por tarea** | Redacción técnica de catálogo, público objetivo B2B/B2C e identidad de marca. |
| [`brain-sync`](.agents/skills/brain-sync/SKILL.md) | **Por tarea** | Creación y estructuración de notas de comunidad arquitectónica en `docs/communities/`. |
| [`prompt-engineering`](.agents/skills/prompt-engineering/SKILL.md) | **Por tarea** | Diseño, revisión, adaptación y auditoría de prompts y roles canónicos bajo framework XML. |
| [`skill-creator`](.agents/skills/skill-creator/SKILL.md) | **Por tarea** | Creación, conversión, revisión y mantenimiento de skills en `.agents/skills/`. |
| [`tech-lead-advisor`](.agents/skills/tech-lead-advisor/SKILL.md) | **Bajo demanda** | Consultoría arquitectónica, análisis de alternativas y evaluación de deuda técnica. |
| [`cybersecurity-audit`](.agents/skills/cybersecurity-audit/SKILL.md) | **Bajo demanda** | Auditoría estática (SAST) de código, infraestructura Docker, certificados AFIP y permisos. |
| [`market-intelligence`](.agents/skills/market-intelligence/SKILL.md) | **Bajo demanda** | Investigación de prospectos comerciales, análisis de competidores y cruce de catálogos. |

### Catálogo de Workflows (6 Procedimientos)

| Workflow | Invocación | Propósito Operativo |
|---|---|---|
| [`architecture-design`](.agents/workflows/architecture-design.md) | `/architecture-design` | Diseño formal previo a la programación de módulos complejos o de alto riesgo. |
| [`canonical-app-structure`](.agents/workflows/canonical-app-structure.md) | `/canonical-app-structure` | Estructuración ordenada de nuevas aplicaciones Django respetando las 4 capas. |
| [`document-community`](.agents/workflows/document-community.md) | `/document-community` | Flujo guiado para documentar clusters y comunidades semánticas en `docs/communities/`. |
| [`feature-rollout`](.agents/workflows/feature-rollout.md) | `/feature-rollout` | Verificación integral, preparación de despliegue y validación posterior al desarrollo. |
| [`run-tests`](.agents/workflows/run-tests.md) | `/run-tests` | Ejecución controlada y estandarizada de suites de pruebas dentro del contenedor `web`. |
| [`update-documentation`](.agents/workflows/update-documentation.md) | `/update-documentation` | Sincronización general de `PROJECT_BRAIN.md`, manuales y documentación de soporte. |

---

## 13. Documentación Detallada (Índice de Referencias)

| Documento | Enfoque Principal |
|---|---|
| [SecurityChecklist.md](SecurityChecklist.md) | Manual integral de operaciones del VPS, SSH, UFW, Fail2ban, backups cifrados y restauración. |
| [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md) | Arquitectura visual, layout elástico, variables de color y convenciones de UI interna. |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Arquitectura técnica del módulo Sales (modelos, servicios, API y PWA offline). |
| [DATABASE_ARCHITECTURE.md](DATABASE_ARCHITECTURE.md) | Persistencia, convenciones de dominio, transaccionalidad e integridad relacional. |
| [FULL_DATABASE_ER_DIAGRAM.md](FULL_DATABASE_ER_DIAGRAM.md) | Diagrama Entidad-Relación exhaustivo de modelos Django en formato Mermaid. |
| [API_STRUCTURE.md](API_STRUCTURE.md) | Catálogo de endpoints REST, serializadores y convenciones de códigos de estado HTTP. |
| [REQUEST_FLOW.md](REQUEST_FLOW.md) | Trazabilidad del flujo de una petición HTTP desde la entrada web hasta la persistencia. |
| [ARCHITECTURE_VIEWS.md](ARCHITECTURE_VIEWS.md) | Criterios de desacoplamiento entre vistas web tradicionales y endpoints DRF. |
| [ROLES_Y_PROMPTS.md](ROLES_Y_PROMPTS.md) | Catálogo de perfiles y prompts reutilizables, subordinado a las skills y workflows canónicos. |
| [PWA-IMPLEMENTATION.md](PWA-IMPLEMENTATION.md) | Arquitectura offline-first, service workers y sincronización transaccional de ventas. |
| [PRODUCTION_DEPLOY_STEPS.md](PRODUCTION_DEPLOY_STEPS.md) | Procedimiento paso a paso para el despliegue manual o automatizado en producción. |
| [docs/infra/script_creados.md](docs/infra/script_creados.md) | Registro de scripts utilitarios y de infraestructura instalados en el host y VPS. |

---

## 14. Registro Histórico de Fases y Logros (Auditoría Técnica)

> *Esta sección documenta hitos completados y decisiones de arquitectura tomadas en ciclos anteriores de desarrollo. Se preserva con fines de trazabilidad y auditoría técnica.*

### Fase 5 y Hardening Integral V1 / V2 (Agosto – Octubre 2026)

- **Corrección Integral del Motor de Reportes y Flujos de Caja (`reports`):**
  - Invalidador de snapshots mediante señales en `reports/signals.py` ante mutaciones de ventas y costos.
  - Recálculo en tiempo real en `financial_views.py` para períodos en curso (`?refresh=1`).
  - Adaptabilidad de períodos mensuales y evolución anual de 12 meses continua.
- **Edición Retroactiva de Costos en Ventas Confirmadas (`sales`):**
  - Servicio transaccional `update_sale_item_costs` con bloqueo pesimista `select_for_update()`.
  - Auditoría automática de justificación y timestamp en `sale.internal_notes`.
  - Recálculo dinámico de márgenes y reactivación de snapshots contables obsoletos.
- **Hardening Transaccional y Protección contra Condiciones de Carrera:**
  - Envoltura atómica de `facturar_venta` y `anular_factura_y_venta` para evitar facturaciones duplicadas en ARCA/AFIP.
  - Bloqueo de mass-assignment en serializadores de presupuestos y ventas (`is_editable()`).
  - Validación pesimista de crédito en `CuentaCorrienteService.validar_credito_para_venta`.
- **Selector de Listas de Precios y Diferenciación Legal Factura A vs Factura B (`bills`):**
  - Factura B (Consumidor Final): supresión de discriminación de IVA según Ley de IVA Art. 39 y RG AFIP 1415/5003, con desglose de Régimen de Transparencia Fiscal al Consumidor.
  - Factura A (Responsable Inscripto): discriminación completa de alícuotas y bases imponibles.
  - Facturación directa sin comprobante previo y notas de crédito standalone para bonificaciones mensuales.
- **Hardening Perimetral del VPS (InfraSec V1):**
  - Restricción SSH exclusiva a Ed25519; política UFW Zero-Trust (WAN solo puertos 22/LIMIT, 80 y 443).
  - Jails activas en Fail2ban (`sshd`, `recidive` con baneo de 7 días, `django-erp`).
  - Script de backup cifrado AES-256-CBC con derivación PBKDF2 y checksum SHA-256 (`backup_databases.sh`); el checksum no es una firma ni un MAC.
- **Hardening Aplicativo y Arquitectura (AppSec & InfraSec V2):**
  - Control de acceso estricto IDOR (`WorkspaceOwnerPermission`) en endpoints de usuario y métricas.
  - Cabeceras de seguridad CSP restrictivas; cookies de sesión con flags `HttpOnly` y `SameSite=Lax`.
  - Deep Health Check en `/api/health/` integrado a la política de monitoreo de Docker.
  - Automatización de respaldos offsite cifrados hacia almacenamiento secundario con `rclone` (retención de 7 días).
