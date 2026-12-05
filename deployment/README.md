---
type: app
domain: infra
app: deployment
status: active
updated: 2026-12-03
summary: "Orquestación Docker local/producción, recetas Dockerfile, configuración uWSGI y runtime de BULONERA ERP."
tags: [obsidian/app, domain/infra]
---

# 📦 Configuración de Infraestructura y Despliegue — Cerebro Local

> **Mapa neuronal:** **Módulos relacionados:** [scripts](../scripts/README.md) · [erp_crm_bulonera](../erp_crm_bulonera/README.md) · [settings_environments](../erp_crm_bulonera/docs/settings_environments.md) · [SecurityChecklist](../SecurityChecklist.md)
> **Flujos transversales (local):** `_COMMUNITY_Docker Production OLS and Encrypted Backups.md`

## 🎯 Propósito
Este módulo de configuración documenta los archivos esenciales de infraestructura del proyecto, detallando cómo se construyen y orquestan los contenedores Docker en desarrollo y producción, la gestión de dependencias de Python y el servidor de aplicación **uWSGI**.

---

## 🛠️ Archivos de Infraestructura y Orquestación

### 1. Orquestadores de Contenedores (`docker-compose`)
*   [docker-compose.yml](../docker-compose.yml): Orquestador del entorno de desarrollo local. Levanta la base de datos MariaDB local en el puerto `3307`, Redis, Django con runserver, Celery worker, Celery beat y Flower.
*   [docker-compose.production.yml](../docker-compose.production.yml): Orquestador para producción en el VPS de Hostinger. 
    *   **Diferencia Crítica:** NO levanta MariaDB en Docker. Se conecta de forma directa a la base de datos MariaDB nativa del sistema host (`127.0.0.1:3306`) mediante la definición de red `host-gateway`.
    *   **Puertos:** El puerto web interno `8000` se expone únicamente a localhost (`127.0.0.1:8002`) para ser consumido por el servidor web OpenLiteSpeed como proxy inverso SSL.
    *   **Volúmenes:** Mapea el volumen compartido de fotos y facturas `/var/www/shared/media/`, logs y certificados fiscales de AFIP.

### 2. Recetas de Construcción de Imágenes (`Dockerfile`)
*   [Dockerfile](../Dockerfile): Construye la imagen de desarrollo local.
*   [Dockerfile.production](../Dockerfile.production): Receta optimizada para el VPS de producción. Realiza una compilación limpia, instala los paquetes C del sistema requeridos para compilar dependencias criptográficas y la base de datos, instala los requerimientos de Python y copia el código del ERP.

### 3. Servidor de Aplicación (`uwsgi.production.ini`)
*   [uwsgi.production.ini](../uwsgi.production.ini): Archivo de inicialización del servidor de aplicaciones uWSGI utilizado en producción.
    *   **Procesos y Hilos:** Configura 3 procesos y 2 hilos (fórmula óptima para los 2 núcleos de CPU del VPS).
    *   **Gestión de Memoria:** Implementa reciclado de procesos (`max-requests = 2000`, `reload-on-rss = 256MB`) para evitar fugas de memoria (memory leaks).
    *   **Logging:** Silencia la duplicación a stdout y escribe en `/app/logs/uwsgi_erp.log` para optimizar el consumo de CPU de la regex del master logger de uWSGI.

### 4. Dependencias y Punto de Entrada
*   [requirements.txt](../requirements.txt): Declaración de librerías de Python requeridas para el ERP (Django 5, DRF, zeep, cryptography, mysqlclient, redis, pytest).
*   [manage.py](../manage.py): Script de consola estándar de Django para tareas administrativas locales (migraciones, creación de superusuarios, etc.). **Recordar:** Nunca correr directamente en el host, siempre vía `docker compose exec web python manage.py <comando>`.
