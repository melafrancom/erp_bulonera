# 📱 PWA: Arquitectura y Sincronización Offline — BULONERA ERP

> Guía técnica canónica sobre la arquitectura Progressive Web App (PWA), estrategias de Service Worker, persistencia transaccional en IndexedDB y protocolo de sincronización de ventas en **BULONERA ERP**.
>
> Para la visión global del sistema y topología de servicios, consultar [PROJECT_BRAIN.md](PROJECT_BRAIN.md).  
> Para las reglas de negocio de venta, tolerancia de precios y resolución de conflictos, consultar [sales/README.md](sales/README.md).  
> Para el inventario de endpoints REST del ERP, consultar [API_STRUCTURE.md](API_STRUCTURE.md).  
> Para la separación de capas Web y API, consultar [ARCHITECTURE.md](ARCHITECTURE.md).

---

## 1. Alcance y Fuentes de Verdad

La arquitectura offline de BULONERA ERP está distribuida en los siguientes componentes del frontend y backend:

- **Manifiesto y Registro:** `static/pwa/manifest.json` y `static/pwa/js/sw-register.js`.
- **Motor de Caché y Service Worker:** `static/service-worker.js` (Versión declarada: `v2.0.3`).
- **Persistencia Local (IndexedDB):** `static/js/offline-db.js` (Base de datos `bulonera-erp-offline`).
- **Detección de Red y Telemetría:** `static/js/connection-status.js`.
- **Protocolo de Sincronización Backend:** `sales/api/views/sync_views.py` (`POST /api/v1/sales/sync/upload/`).
- **Inyección en Plantillas Base:** `templates/base/base.html` y confirmación de salida en `templates/core/auth/logout_confirm.html`.

---

## 2. Componentes de la Arquitectura

| Componente | Archivo / Ubicación | Responsabilidad Canónica |
|---|---|---|
| **PWA Manifest** | `static/pwa/manifest.json` | Identificador único (`id: "/"`), nombre institucional, color de tema (`theme_color: "#2563eb"`, `background_color: "#ffffff"`), modo `standalone`, iconos multiplataforma y shortcuts rápidos. |
| **SW Register** | `static/pwa/js/sw-register.js` | Registra `/service-worker.js` con alcance raíz (`scope: '/'`), maneja actualización de versiones con banner interactivo y canaliza `beforeinstallprompt`. |
| **Service Worker** | `static/service-worker.js` | Gobierna las cachés versionadas (`v2.0.3`), aplica estrategias de red diferenciadas, intercepta navegación offline y provee infraestructura para Background Sync y Push Notifications. |
| **OfflineDB Engine** | `static/js/offline-db.js` | Clase singleton `OfflineDB` (`window.offlineDB`) que gobierna IndexedDB, precarga catálogo/clientes y almacena transacciones pendientes con UUID v4 (`local_id`). |
| **Connection Monitor** | `static/js/connection-status.js` | Escucha eventos `online`/`offline` del navegador, muestra la barra visual reactiva y orquesta la sincronización automática secuencial al restablecerse el enlace. |
| **Sync Endpoint** | `sales/api/views/sync_views.py` | `SaleSyncViewSet` que procesa ventas offline, valida pertenencia de vendedor, existencia de cliente y productos, cantidades y precios, y evalúa discrepancias por versión o tolerancia de precios. |

---

## 3. Estrategias de Caché del Service Worker (`v2.0.3`)

El Service Worker implementa tres almacenes de caché independientes (`KNOWN_CACHES`):
1. **`bulonera-static-v2.0.3`**: Assets estáticos y dependencias inmutables.
2. **`bulonera-dynamic-v2.0.3`**: Páginas HTML y recursos de navegación interactiva.
3. **`bulonera-api-v2.0.3`**: Respuestas de APIs operativas no sensibles.

En el ciclo de vida `activate`, cualquier caché cuyo nombre no figure en `KNOWN_CACHES` es purgada automáticamente.

### Matriz de Enrutamiento de Solicitudes (GET)

```mermaid
flowchart TD
    Req["Solicitud HTTP GET"] --> IsStatic{"¿Es /static/ o /media/?"}
    IsStatic -- Sí --> CacheFirst["Cache First<br>(Rápido, fallback a red)"]
    IsStatic -- No --> IsSensitive{"¿Ruta en SENSITIVE_API_PATTERNS?"}
    IsSensitive -- Sí --> BypassSW["Bypass Service Worker<br>(No se intercepta en Cache API)"]
    IsSensitive -- No --> IsAPI{"¿Es ruta /api/?"}
    IsAPI -- Sí --> SWR["Stale While Revalidate<br>(Retorna caché + refresca en fondo)"]
    IsAPI -- No --> IsNav{"¿Es navegación HTML?"}
    IsNav -- Sí --> NetFirstNav["Network First (Timeout 4s)<br>(Fallback a /offline/)"]
    IsNav -- No --> NetFirstGen["Network First estándar"]
```

| Tipo de Solicitud | Patrón de URL | Estrategia SW | Comportamiento y Fallback |
|---|---|---|---|
| **Assets Estáticos** | `/static/` | **Cache First** | Sirve desde caché local; si no existe, busca en red y actualiza caché estática. |
| **Media / Imágenes** | `/media/` | **Cache First** | Fotos de productos e imágenes del catálogo servidas desde caché persistente. |
| **APIs Críticas/Fiscales** | `/api/v1/(bills\|afip\|payments\|reports\|expenses\|auth)/` | **Bypass SW** | **Exclusión explícita (`SENSITIVE_API_PATTERNS`):** El Service Worker no intercepta estas rutas; viajan directamente a la red sin interactuar con la Cache Storage API del SW. |
| **APIs de Consulta** | Otras rutas `/api/` (ej. `/products/`, `/customers/`) | **Stale-While-Revalidate** | Retorna inmediatamente la versión local en caché y envía solicitud de red en background para actualizar. |
| **Navegación HTML** | `request.mode === 'navigate'` | **Network First** | Intenta red con timeout estricto de **4 segundos**; ante desconexión o fallo, sirve la página `/offline/`. |
| **Otras Peticiones** | Resto de rutas GET del mismo origen | **Network First** | Prioriza conexión en vivo con fallback dinámico. |

> [!NOTE]
> Las solicitudes de mutación (`POST`, `PUT`, `PATCH`, `DELETE`) y todas las peticiones con origen cruzado (*cross-origin*) nunca son interceptadas por el Service Worker y viajan directamente a la red.

---

## 4. Persistencia en IndexedDB (`bulonera-erp-offline`)

El motor de almacenamiento local en el cliente opera bajo IndexedDB (Base de datos: `bulonera-erp-offline`, versión 1) estructurado en 5 almacenes de objetos (*object stores*):

| Object Store | Clave Primaria (`keyPath`) | Propósito y Contenido |
|---|---|---|
| **`products`** | `id` | Catálogo de artículos para venta offline (código, nombre, precios, stock disponible). |
| **`customers`** | `id` | Padrón de clientes habilitados para emisión rápida en mostrador. |
| **`price_lists`** | `id` | Listas de precios comerciales con recargos y bonificaciones calculadas. |
| **`pending_sales`** | `tempId` (autoincrement) | Cola transaccional de ventas generadas sin conexión con UUID v4 (`local_id`). |
| **`sync_meta`** | *(clave explícita)* | Metadatos y marcas temporales de última sincronización (`products_cached_at`, etc.). |

---

## 5. Ciclo de Vida de una Venta Offline y Sincronización

Cuando el operador pierde conectividad en el salón de ventas, el ERP conmuta de forma transparente al modo desconectado:

```mermaid
sequenceDiagram
    autonumber
    actor Operador
    participant UI as Interfaz POS
    participant IDB as IndexedDB (OfflineDB)
    participant Net as ConnectionStatus
    participant API as SaleSyncViewSet (/sync/upload/)
    participant DB as MariaDB

    Operador->>UI: Carga carrito y confirma venta
    UI->>IDB: savePendingSale(saleData + UUID v4)
    IDB-->>UI: Confirmación local (tempId)
    UI-->>Operador: Comprobante provisorio offline

    Note over Operador,Net: Se restablece la conectividad a Internet
    Net->>Net: Evento window 'online' detectado
    Net->>IDB: syncPendingSales()
    loop Por cada venta individual en pending_sales
        IDB->>API: POST /api/v1/sales/sync/upload/ ({ sales: [sale] })
        API->>DB: Valida cliente, productos, cantidades y tolerancia de precio
        DB-->>API: Venta consolidada (Sale.id oficial)
        API-->>IDB: HTTP 200 OK (Status SUCCESS o CONFLICT)
        IDB->>IDB: deletePendingSale(tempId) [Se purga en éxito y en conflicto]
    end
    IDB-->>Net: Sincronización finalizada (total synced)
    Net->>UI: Notificación visual "Ventas sincronizadas"
```

### Mecanismo de Sincronización Efectivo vs Background Sync
1. **Canal Principal Comprobado:** La sincronización observable se ejecuta secuencialmente mediante `connection-status.js` al capturar el evento `window.addEventListener('online')`, invocando `window.offlineDB.syncPendingSales()`. Aunque el endpoint backend acepta una lista bajo la clave `sales`, el cliente frontend procesa la cola emitiendo **una solicitud HTTP POST individual por cada venta** (`{ sales: [sale] }`), la cual retorna **HTTP 200 OK**. En la lógica del cliente, si la respuesta tiene `status: 'success'` o `status: 'conflict'` (desvío de precio registrado o versión advertida), la venta se contabiliza y **se elimina de `pending_sales`**. Únicamente si el backend retorna `status: 'error'` (o si se produce un fallo de transporte de red) la venta permanece en IndexedDB para ser reintentada.
2. **Canal en Segundo Plano (Background Sync Inactivo):** El Service Worker (`static/service-worker.js`) define un receptor para el evento `sync` con la etiqueta `sync-pending-sales` que difunde el mensaje `SYNC_PENDING_SALES` a las pestañas activas.
   > [!IMPORTANT]
   > En el código actual **no existe ninguna llamada a `registration.sync.register('sync-pending-sales')`**. Por lo tanto, el evento en segundo plano nunca se programa en el navegador y no se ejecuta de forma autónoma con la pestaña cerrada. La sincronización depende exclusivamente del evento `window.addEventListener('online')` cuando la aplicación se encuentra abierta en una pestaña activa.

---

## 6. Privacidad, Seguridad y Hallazgos para Remediación

Como parte del análisis arquitectónico del código estático, se identifican las siguientes observaciones de seguridad operacional:

> [!WARNING]
> **1. Exposición de PII en Cache Storage API (Stale-While-Revalidate):**  
> `SENSITIVE_API_PATTERNS` excluye las rutas fiscales y financieras (`/bills/`, `/afip/`, `/payments/`, `/reports/`, `/expenses/`, `/auth/`) de la intercepción del Service Worker, evitando que se almacenen en Cache API. Sin embargo, otras rutas bajo `/api/` (como `/api/v1/customers/` y `/api/v1/sales/`) caen bajo la estrategia Stale-While-Revalidate en `bulonera-api-v2.0.3`. Si un dispositivo es compartido entre varios operadores, estas respuestas se almacenan en la Cache Storage API del navegador sin aislamiento por usuario ni purga automática al cerrar sesión.

> [!WARNING]
> **2. Purga Incompleta al Cerrar Sesión (`pending_sales`):**  
> En `templates/core/auth/logout_confirm.html` se invoca `OfflineDB.clearAll()`. Al examinar la implementación en `static/js/offline-db.js`, este método purga:
> ```javascript
> ['products', 'customers', 'price_lists', 'sync_meta']
> ```
> Omitiendo expresamente `pending_sales`. En consecuencia, si un operador genera ventas sin conexión y cierra su sesión antes de sincronizar, **las transacciones pendientes permanecen en el almacenamiento del navegador**, exponiendo datos al siguiente usuario que inicie sesión en esa terminal.

> [!TIP]
> Para auditar formalmente estas políticas de aislamiento de datos y almacenamiento en cliente, ejecutar bajo demanda explícita del usuario la skill [.agents/skills/cybersecurity-audit](.agents/skills/cybersecurity-audit/SKILL.md).

---

## 7. Instalación y Soporte de Plataformas

- **Navegadores con soporte de instalación guiada (Chromium en Desktop y Android):** `sw-register.js` escucha el evento estándar `beforeinstallprompt`. Cuando el navegador lo emite, remueve el `display: none` del botón flotante fijo en la esquina inferior derecha (`#install-button`, estilizado con degradado azul y etiqueta **"Instalar App"** en `templates/includes/pwa.html`). Al pulsarlo, invoca `window.triggerInstallPrompt()` para abrir el diálogo del navegador.
- **Navegadores sin evento `beforeinstallprompt`:**
  - **Firefox (Desktop / Android):** No implementa `beforeinstallprompt`. La instalación o fijado se gestiona manualmente desde el menú del navegador o el icono en la barra de direcciones.
  - **Safari en iOS / iPadOS:** Apple no soporta este evento. La instalación se realiza manualmente mediante la acción nativa de Safari (*"Compartir → Agregar al inicio"*).

---

## 8. Mantenimiento y Reglas de Evolución

Al introducir cambios en los módulos de venta o modelos del catálogo:
1. **Contratos de API:** Toda modificación en los campos de `Sale` o `SaleItem` debe contrastarse con el serializer de subida en `sales/api/views/sync_views.py` y documentarse en [sales/README.md](sales/README.md) y [API_STRUCTURE.md](API_STRUCTURE.md).
2. **Incremento de Versión del SW:** Ante cualquier cambio en `static/service-worker.js`, actualizar la constante `APP_VERSION` (ej. de `v2.0.3` a `v2.0.4`) para forzar la invalidación y purga de cachés obsoletas en los clientes instalados.
3. **Preservación de Exclusiones Sensibles:** Queda estrictamente prohibido remover las rutas fiscales o financieras de `SENSITIVE_API_PATTERNS`.
