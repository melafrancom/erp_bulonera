---
type: app
domain: ops
app: scripts
status: active
updated: 2026-12-03
summary: "Scripts utilitarios de auditoría de slugs, rotación de logs, listado de URLs y diagnóstico operativo en Docker."
tags: [obsidian/app, domain/ops]
---

# 📦 Scripts de Utilidad y Diagnóstico — Cerebro Local

> **Mapa neuronal:** **Módulos relacionados:** [deployment](../deployment/README.md) · [erp_crm_bulonera](../erp_crm_bulonera/README.md) · [SecurityChecklist](../SecurityChecklist.md)
> **Flujos transversales (local):** `_COMMUNITY_Docker Production OLS and Encrypted Backups.md`

## 🎯 Propósito
Este directorio y la raíz del proyecto contienen scripts auxiliares y herramientas de consola desarrolladas para diagnosticar fallos, auditar la base de datos, configurar integraciones fiscales en frío y optimizar la administración de **BULONERA ERP**.

---

## 🛠️ Scripts en el Directorio `scripts/`

*   [scripts/audit_slugs_erp.py](audit_slugs_erp.py): Audita y regenera de forma segura los slugs de productos en la base de datos, asegurando la compatibilidad de URLs y previniendo caracteres especiales que rompan el ruteo del frontend.
*   [scripts/cleanup_old_logs.py](cleanup_old_logs.py): Script de mantenimiento cron. Elimina de forma segura logs antiguos del host VPS que superen un tamaño o antigüedad límite, protegiendo el almacenamiento del servidor.
*   [scripts/list_urls.py](list_urls.py): Utilidad de desarrollo que lista e imprime por consola de forma estructurada todas las rutas (URLs) registradas en el enrutador global de Django.
*   [scripts/backup_database.sh](backup_database.sh) y [scripts/erp_status.sh](erp_status.sh): Utilidades operativas de respaldo y verificación de estado.

---

## 🔍 Scripts Históricos / Ad-Hoc de Diagnóstico (Raíz / Scratch)

Para facilitar el desarrollo local y el debugging directo dentro del contenedor Docker sin interactuar con la UI, se utilizaron utilidades de consola (temporales/no versionadas si fueron retiradas):

### 1. Integración Fiscal (AFIP)
*   `check_afip_config.py`: Verifica la conexión contra los servidores de AFIP y valida el estado de la clave privada y certificado PEM cargado.
*   `create_afip_config.py`: Crea de forma automatizada las instancias de `ConfiguracionARCA` requeridas en base de datos para pruebas.
*   `test_padron_debug.py`: Ejecuta llamadas directas de prueba al Padrón impositivo de AFIP (Constancia de Inscripción A5) para verificar la respuesta del servidor.

### 2. Inventario y Costos (COGS)
*   `check_cogs_audit.py`: Audita y calcula el Costo de Mercadería Vendida (COGS) y el margen de ganancia histórico de los productos.
*   `diagnose_unit_cost.py`: Diagnostica inconsistencias y desvíos de precios y costos unitarios de los ítems de inventario.

### 3. APIs y Diagnóstico General
*   `debug_api.py`: Ejecuta peticiones de prueba simulando clientes DRF para verificar el formato de los payloads de respuesta JSON.
*   `test_api_direct.py`: Ejecuta testeos HTTP directos contra las APIs de negocio.
*   `test_imports.py`: Valida la integridad del proyecto verificando que todas las importaciones relativas de Python se resuelvan sin arrojar `ImportError`.

### 4. Datos y Reportes
*   `init_expenses_data.py`: Script de inicialización de base de datos (ver management command homónimo en `expenses/`).
*   `debug_export.py`: Diagnostica el rendimiento de los motores de generación y descarga de reportes financieros.
*   `scratch_pdf_gen.py` y `read_pdf.py`: Sandbox de pruebas para optimizar la generación de reportes y facturas en formato PDF (ReportLab / WeasyPrint).

---

## 🐳 Ejecución de Scripts (Docker)
De acuerdo a la **regla crítica del entorno Docker**, ningún script debe correr directamente en la terminal del host. Se deben ejecutar dentro del contenedor `web`:
```powershell
docker compose exec web python nombre_script.py
```
