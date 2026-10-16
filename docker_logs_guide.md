# 📋 Guía de Observabilidad y Manejo de Logs — BULONERA ERP

> Guía técnica canónica sobre observabilidad, extracción de logs en vivo, diagnóstico forense y monitoreo visual en **BULONERA ERP**, distinguiendo el entorno de desarrollo local del servidor de producción.
>
> Para la visión global de la infraestructura y topología de servicios, consultar [PROJECT_BRAIN.md](PROJECT_BRAIN.md).  
> Para procedimientos de seguridad del servidor, cortafuegos y backups cifrados, consultar [SecurityChecklist.md](SecurityChecklist.md).  
> Para la normativa de ejecución dentro de contenedores, consultar [.agents/skills/docker-environment](.agents/skills/docker-environment/SKILL.md).

---

## 1. Alcance y Arquitectura de Logs

El ecosistema de BULONERA ERP opera integralmente bajo Docker. Sin embargo, la estrategia de logging difiere de forma intencional entre entornos:

- **Desarrollo Local (Windows Host):** Todos los servicios dirigen sus salidas a los canales estándar (`stdout`/`stderr`). Se monitorean de forma interactiva y multiplexada mediante `docker-compose logs` en PowerShell.
- **Producción (VPS Hostinger Ubuntu 24.04):** Para optimizar el uso de CPU y memoria RAM (evitando la sobrecarga del master de uWSGI por redirección continua a stdout), los logs de Django, uWSGI y Celery **se persisten directamente en archivos físicos del host** mediante el volumen `/var/www/erp/logs/`. Se consultan mediante utilidades estándar de Linux (`tail`, `grep`, `journalctl`) en Bash.

### Matriz Comparativa de Servicios y Logs

| Servicio | Contenedor Local | Contenedor Producción | Destino de Logs (Local) | Destino de Logs (Producción) |
|---|---|---|---|---|
| **Django / Web (uWSGI)** | `bulonera_web` | `erp_web` | `stdout` / `docker-compose logs web` | `/var/www/erp/logs/uwsgi_erp.log` (HTTP)<br>`/var/www/erp/logs/django_prod.log` (App) |
| **Celery Worker** | `bulonera_celery_worker` | `erp_celery_worker` | `stdout` / `docker-compose logs celery_worker` | `/var/www/erp/logs/celery_worker.log` |
| **Celery Beat** | `bulonera_celery_beat` | `erp_celery_beat` | `stdout` / `docker-compose logs celery_beat` | `/var/www/erp/logs/celery_beat.log` |
| **Redis (Broker / Caché)** | `bulonera_redis` | `erp_redis` | `stdout` / `docker-compose logs redis` | `docker compose ... logs redis` |
| **MariaDB (Base de Datos)** | `bulonera_mariadb` | *(Instancia nativa en host)* | `stdout` / `docker-compose logs db` | `journalctl -u mariadb`<br>`/var/log/mysql/error.log` *(según config del host)* |
| **Flower (Monitor Celery)** | `bulonera_flower` | `erp_flower` | `http://localhost:5555` | `127.0.0.1:5555` (Vía túnel SSH) |

---

## 2. Diagnóstico en Desarrollo Local (PowerShell)

En la máquina local de desarrollo, Docker Compose centraliza las salidas de todos los contenedores. Los comandos deben ejecutarse desde la terminal de **PowerShell** en la raíz del repositorio (`C:\Users\frank\Desktop\BULONERA_ERP`).

> [!NOTE]
> Recuerda que según [.agents/skills/docker-environment](.agents/skills/docker-environment/SKILL.md), nunca se ejecutan comandos de Python o tests en la terminal física del host; toda interacción se realiza contra los contenedores en ejecución.

### Seguimiento de Logs en Tiempo Real (`--follow`)

```powershell
# Seguir el flujo de peticiones web y recarga en caliente de Django
docker-compose logs --tail=100 -f web

# Seguir la ejecución de tareas asíncronas de Celery en segundo plano
docker-compose logs --tail=100 -f celery_worker

# Seguir el planificador de cronjobs y periodic tasks
docker-compose logs --tail=50 -f celery_beat

# Monitorear operaciones y conexiones de Redis
docker-compose logs --tail=50 -f redis

# Monitorear consultas y bloqueos en MariaDB
docker-compose logs --tail=50 -f db
```

### Vista Multiplexada (Diagnóstico Integrado)
Ideal para verificar simultáneamente el ciclo completo de una solicitud (Django recibe el request, encola en Redis, Celery toma la tarea y MariaDB persiste el resultado):

```powershell
# Muestra las trazas de todos los servicios coordinados en tiempo real
docker-compose logs -f
```

### Filtrado Rápido de Errores en PowerShell

```powershell
# Buscar excepciones y errores recientes en el servidor web
docker-compose logs --tail=500 web | Select-String -Pattern "ERROR|WARNING|Exception"

# Buscar tareas fallidas en el worker de Celery
docker-compose logs --tail=500 celery_worker | Select-String -Pattern "Task.*failed"
```

> [!TIP]
> Los logs en local residen en el buffer del contenedor en el motor Docker. Un comando `docker-compose restart` **conserva** el contenedor existente y su historial de logs previo. Para vaciar el buffer de `stdout` y comenzar una sesión de prueba limpia, se deben destruir y recrear los contenedores mediante `docker-compose down` seguido de `docker-compose up -d` (o remover el contenedor específico con `docker-compose rm -sf <servicio>`).

---

## 3. Diagnóstico en Servidor de Producción (Bash / Host VPS)

En el servidor productivo (`erp.buloneraalvear.online`), las aplicaciones escriben directamente sobre el volumen montado `/var/www/erp/logs/`. El diagnóstico se realiza conectándose vía SSH al host con el usuario operativo `adminbuloneraalvear`.

```bash
# Conexión SSH al servidor de producción
ssh adminbuloneraalvear@erp.buloneraalvear.online
```

### Ubicación y Propósito de los Archivos de Log

- **`/var/www/erp/logs/uwsgi_erp.log`**: Registrado por uWSGI (rotación automática a 10MB por `log-maxsize`). Almacena peticiones HTTP, tiempos de respuesta, códigos de estado 4xx/5xx y reportes periódicos de uso de memoria de los procesos worker.
- **`/var/www/erp/logs/django_prod.log`**: Registrado por el `RotatingFileHandler` de Django (rotación automática a 10MB, 5 backups). Almacena warnings, errores no controlados y tracebacks de la aplicación.
- **`/var/www/erp/logs/celery_worker.log`**: Registrado por el daemon de Celery vía `--logfile` en modo append continuo (sin política de rotación intrínseca en Docker Compose). Almacena el inicio, finalización y excepciones de tareas asíncronas (facturación ARCA/AFIP, correos SMTP, generación de comprobantes PDF).
- **`/var/www/erp/logs/celery_beat.log`**: Registrado por el scheduler de Celery vía `--logfile` en modo append continuo (sin política de rotación intrínseca en Docker Compose). Almacena los disparos de tareas periódicas definidas en base de datos.

### Comandos de Seguimiento en Vivo (`tail -f`)

```bash
# Ver peticiones HTTP en tiempo real (el log más útil ante errores 500 o caídas)
tail -f /var/www/erp/logs/uwsgi_erp.log

# Ver excepciones y trazas de error de Django
tail -f /var/www/erp/logs/django_prod.log

# Ver actividad y errores en tareas asíncronas en segundo plano
tail -f /var/www/erp/logs/celery_worker.log

# Ver disparos del scheduler periódico
tail -f /var/www/erp/logs/celery_beat.log

# Consultar las últimas 50 líneas sin dejar bloqueada la terminal
tail -n 50 /var/www/erp/logs/django_prod.log
```

### Búsqueda Forense y Filtrado de Errores con `grep`

```bash
# Buscar errores 500 y tracebacks en uWSGI
grep -i "500\|error\|traceback" /var/www/erp/logs/uwsgi_erp.log | tail -n 30

# Buscar fallas y excepciones en tareas de Celery
grep -i "error\|traceback\|exception" /var/www/erp/logs/celery_worker.log | tail -n 30

# Buscar advertencias o fallas críticas en Django
grep -i "error\|warning\|critical" /var/www/erp/logs/django_prod.log | tail -n 30

# Filtrar eventos del día actual (ej. fecha del sistema)
grep "$(date +%Y-%m-%d)" /var/www/erp/logs/uwsgi_erp.log | grep -i error
```

---

## 4. Diagnóstico de Servicios de Infraestructura (Redis y MariaDB)

Los servicios de almacenamiento y broker presentan mecanismos particulares de diagnóstico:

### Redis (Caché y Broker de Celery)
En producción, Redis corre en el contenedor `erp_redis` y sus eventos se auditan mediante Docker:

```bash
# Ver logs del contenedor Redis en producción
docker compose -f /var/www/erp/src/docker-compose.production.yml logs --tail=50 redis

# Comprobar conectividad y latencia con autenticación obligatoria
docker exec erp_redis redis-cli --no-auth-warning -a "$REDIS_PASSWORD" ping
# Retorno esperado: PONG

# Consultar clientes conectados (deben figurar web, celery_worker y celery_beat)
docker exec erp_redis redis-cli --no-auth-warning -a "$REDIS_PASSWORD" client list

# Verificar mensajes pendientes en las colas de Celery (Broker en DB 1)
# En el ERP la cola predeterminada es 'default' y existen colas dedicadas: 'afip', 'sales', 'notifications', 'heavy'
docker exec erp_redis redis-cli --no-auth-warning -a "$REDIS_PASSWORD" -n 1 llen default
docker exec erp_redis redis-cli --no-auth-warning -a "$REDIS_PASSWORD" -n 1 llen afip
docker exec erp_redis redis-cli --no-auth-warning -a "$REDIS_PASSWORD" -n 1 llen sales

# Ver todas las claves activas de colas en el broker
docker exec erp_redis redis-cli --no-auth-warning -a "$REDIS_PASSWORD" -n 1 keys "*"
```

### MariaDB (Base de Datos Relacional)
En producción, MariaDB **no corre en Docker**: se ejecuta como servicio nativo en el sistema operativo del host en `127.0.0.1:3306` para garantizar rendimiento y consistencia I/O:

```bash
# Método canónico y universal: ver eventos y errores en el journal de systemd (independiente de rutas de archivo)
sudo journalctl -u mariadb -n 50 --no-pager

# Inspección de archivo físico en el host (ubicación habitual en Ubuntu/Debian; verificar existencia según config)
# Nota: La ruta depende de /etc/mysql/ (ej. /var/log/mysql/error.log o /var/log/mariadb/mariadb.log)
if [ -f /var/log/mysql/error.log ]; then
    sudo tail -n 50 /var/log/mysql/error.log
fi
```

---

## 5. Monitoreo Gráfico con Flower y Acceso Seguro

Flower provee un panel interactivo para auditar el estado de los workers, tiempos de ejecución, argumentos y fallas de tareas Celery.

### Acceso en Desarrollo Local
- **URL:** `http://localhost:5555` (expuesto por el contenedor `bulonera_flower`).
- Sin restricciones de red local; ideal para depurar tareas asíncronas en tiempo de desarrollo.

### Acceso Seguro en Producción
En producción, el contenedor `erp_flower` escucha estrictamente en **`127.0.0.1:5555`** y exige autenticación HTTP básica (`FLOWER_USER` y `FLOWER_PASSWORD` configuradas en el archivo `.env`).

> [!WARNING]
> Queda terminantemente prohibido publicar Flower en interfaces públicas (`0.0.0.0`) o abrir el puerto 5555 en el firewall UFW.

Para acceder de manera segura desde la estación de trabajo del administrador:

```powershell
# 1. Establecer túnel SSH local desde PowerShell hacia el VPS
ssh -L 5555:127.0.0.1:5555 adminbuloneraalvear@erp.buloneraalvear.online

# 2. Abrir el navegador en el equipo local:
#    http://localhost:5555
#
# 3. Introducir las credenciales definidas en FLOWER_USER y FLOWER_PASSWORD
```

---

## 6. Buenas Prácticas de Diagnóstico y Seguridad (AppSec)

1. **Principio del Mínimo Fragmento:** Al analizar incidentes o solicitar asistencia de soporte o agentes de IA, extrae únicamente las líneas o el bloque de traceback pertinente mediante `tail -n` o `grep`.
2. **Protección de Datos Sensibles (PII y Secretos):**
   - **Prohibido exponer en chats o notas:** Contraseñas de base de datos (`MYSQL_PASSWORD`), tokens de Redis (`REDIS_PASSWORD`), claves de cifrado (`SECRET_KEY`), certificados y claves privadas de AFIP/ARCA (`.crt`, `.key`).
   - **Privacidad Fiscal:** Sanitiza los CUIT, razones sociales o montos confidenciales de clientes antes de adjuntar volcados de log en reportes externos.
3. **Persistencia Garantizada:** Gracias a los volúmenes montados en `/var/www/erp/logs/`, los archivos históricos sobreviven intactos a reconstrucciones (`docker compose up -d --build`) o reinicios del servidor.
4. **Políticas de Rotación y Crecimiento de Logs:**
   - **uWSGI y Django:** Cuentan con rotación automática acotada a **10 MB** (`log-maxsize` en uWSGI y `RotatingFileHandler` con hasta 5 copias en Django), previniendo la saturación del almacenamiento.
   - **Celery Worker y Beat:** Escriben mediante el argumento `--logfile` en modo *append* continuo **sin límite de tamaño ni rotación intrínseca en Docker Compose**. Por lo tanto, no todos los logs persistentes tienen límites automáticos; se recomienda vigilar periódicamente el tamaño de `celery_worker.log` y `celery_beat.log` en tareas de mantenimiento del VPS o gestionar su rotación mediante `logrotate` en el host.

---

## 7. Referencias Canónicas

- [PROJECT_BRAIN.md](PROJECT_BRAIN.md): Visión global de arquitectura, topología Docker y despliegue.
- [SecurityChecklist.md](SecurityChecklist.md): Manual integral de seguridad, firewall UFW, Fail2ban y backups cifrados.
- [.agents/skills/docker-environment](.agents/skills/docker-environment/SKILL.md): Regla crítica de ejecución exclusiva dentro de contenedores.
- [.agents/skills/cybersecurity-audit](.agents/skills/cybersecurity-audit/SKILL.md): Protocolos de auditoría de seguridad y credenciales.
