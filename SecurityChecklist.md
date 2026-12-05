---
type: ops
domain: infra
apps: [deployment, scripts, erp_crm_bulonera, afip, core]
status: active
updated: 2026-12-05
summary: "Manual operativo de seguridad VPS, SSH Ed25519, UFW, Fail2ban, Redis, Celery, MariaDB y backups cifrados AES-256-CBC."
tags: [obsidian/ops, domain/infra]
---

# 🛡️ Manual de Seguridad y Operaciones del Servidor — BULONERA ERP

> **Mapa neuronal:** **Infraestructura y módulos:** [deployment](deployment/README.md) · [scripts](scripts/README.md) · [erp_crm_bulonera](erp_crm_bulonera/README.md) · [afip](afip/README.md) · [core](core/README.md)

> Documento central de referencia para la seguridad, diagnóstico, mantenimiento y operación del servidor de producción (VPS Hostinger Ubuntu 24.04).
> Para detalles del código fuente de cada script de servidor, ver `docs/infra/script_creados.md` (local). Para guías de despliegue y módulos Docker locales, ver [deployment/README.md](deployment/README.md), [scripts/README.md](scripts/README.md), `PROJECT_BRAIN.md` y `PRODUCTION_DEPLOY_STEPS.md`. Una auditoría formal de AppSec/InfraSec se realiza bajo demanda mediante `.agents/skills/cybersecurity-audit/SKILL.md`.

> **Alcance y autorización:** Este runbook describe la línea base esperada; no confirma por sí solo el estado actual del VPS. Verifica primero el estado real con comandos de lectura. Los comandos que reinician servicios, modifican firewall/SSH, aplican migraciones, alteran Redis o restauran una base de datos son operaciones de producción: ejecútalos solo con autorización explícita y siguiendo el procedimiento de despliegue/rollback. No pegues ni imprimas secretos, `.env`, contraseñas, tokens, claves privadas o certificados AFIP/ARCA en el chat, logs o capturas.

**Clave de lectura:** los ejemplos de inspección son de solo lectura salvo que se indique lo contrario. Las operaciones marcadas **⚠️ Cambio** modifican el servidor; **🛑 Destructivo** pueden borrar o sobrescribir datos.

---

## 📋 Índice de Contenidos

1. [Datos del Servidor y Acceso SSH](#-1-datos-del-servidor-y-acceso-ssh)
2. [Servicios Docker (ERP)](#-2-servicios-docker-erp)
3. [Logs y Diagnóstico de Errores](#-3-logs-y-diagnóstico-de-errores)
4. [Redis (Caché y Broker Celery)](#-4-redis-caché-y-broker-celery)
5. [Celery (Tareas Asíncronas)](#-5-celery-tareas-asíncronas)
6. [Base de Datos (MariaDB)](#-6-base-de-datos-mariadb)
7. [Backups Cifrados (AES-256)](#-7-backups-cifrados-aes-256)
8. [Firewall UFW y Puertos](#-8-firewall-ufw-y-puertos)
9. [Fail2ban (Protección contra Fuerza Bruta)](#-9-fail2ban-protección-contra-fuerza-bruta)
10. [OpenLiteSpeed Admin (ols-open / ols-close)](#-10-openlitespeed-admin-ols-open--ols-close)
11. [SSH y Llaves de Acceso](#-11-ssh-y-llaves-de-acceso)
12. [SSL/TLS y Headers de Seguridad](#-12-ssltls-y-headers-de-seguridad)
13. [Sistema de Archivos y Permisos](#-13-sistema-de-archivos-y-permisos)
14. [Scripts de Infraestructura (Referencia Rápida)](#-14-scripts-de-infraestructura-referencia-rápida)
15. [Revisión Periódica de Operación y Controles](#-15-revisión-periódica-de-operación-y-controles)

---

## 🖥️ 1. Datos del Servidor y Acceso SSH

| Dato | Valor |
|---|---|
| **IP Pública** | `212.85.12.132` |
| **Dominio ERP** | `erp.buloneraalvear.online` |
| **Dominio Web** | `buloneraalvear.online` |
| **SO** | Ubuntu 24.04 LTS |
| **Proveedor** | Hostinger VPS |
| **Usuario SSH** | `adminbuloneraalvear` |
| **Método de acceso** | Llave pública Ed25519 (contraseñas **deshabilitadas**) |
| **App ERP** | `/var/www/erp/src` |
| **App Web Legacy** | `/var/www/bulonera/` |
| **Media Compartida** | `/var/www/shared/media/` |

### Cómo conectarte al servidor

```bash
# Conexión directa (desde PC con llave configurada)
ssh adminbuloneraalvear@erp.buloneraalvear.online

# Con túnel SSH para acceder a OLS Admin (alternativa a ols-open)
ssh -L 7080:127.0.0.1:7080 adminbuloneraalvear@erp.buloneraalvear.online
# → Abrir en navegador: https://127.0.0.1:7080
```

### Cómo agregar acceso desde otra computadora

```bash
# 1. En la computadora nueva: generar llave
ssh-keygen -t ed25519 -C "nombre-del-dispositivo"

# 2. Copiar el contenido de la llave pública
cat ~/.ssh/id_ed25519.pub   # Linux/Mac
# En Windows PowerShell:
Get-Content $env:USERPROFILE\.ssh\id_ed25519.pub

# 3. Desde una PC que ya tiene acceso, entrar al servidor y agregar la llave:
echo "ssh-ed25519 AAAA...TuLlaveAqui..." >> ~/.ssh/authorized_keys
```

> ⚠️ **Acceso de emergencia:** Si perdés todas tus llaves, entrás a la **Consola VNC** desde el panel de Hostinger (hPanel) → VPS → Terminal Web.

---

## 🐳 2. Servicios Docker (ERP)

### Ver estado de todos los contenedores

```bash
docker compose -f /var/www/erp/src/docker-compose.production.yml ps
```

### Contenedores del ERP

| Contenedor | Función | Puerto Interno | Healthcheck |
|---|---|---|---|
| `erp_web` | Django + uWSGI | `127.0.0.1:8002` | `curl localhost:8000` |
| `erp_redis` | Caché + Broker Celery | `6379` (solo red Docker) | Healthcheck Compose autenticado |
| `erp_celery_worker` | Ejecuta tareas asíncronas | — | — |
| `erp_celery_beat` | Scheduler de tareas programadas | — | — |
| `erp_flower` | Monitor visual de Celery | `5555` | — |

### Comandos esenciales de Docker

```bash
# Estado general rápido (script personalizado)
sudo ~/erp_status.sh

# Reiniciar todos los servicios (sin rebuild)
docker compose -f /var/www/erp/src/docker-compose.production.yml restart

# Reiniciar solo un servicio específico
docker compose -f /var/www/erp/src/docker-compose.production.yml restart web
docker compose -f /var/www/erp/src/docker-compose.production.yml restart celery_worker

# Healthchecks individuales
docker inspect -f '{{.Name}}: {{.State.Health.Status}}' erp_web erp_redis

# Chequeo de solo lectura de Django
docker exec erp_web python manage.py check

# ⚠️ Cambio: shell interactiva con acceso a datos de producción; requiere autorización
docker exec -it erp_web python manage.py shell

# Ver estado de migraciones
docker exec erp_web python manage.py showmigrations

# ⚠️ Cambio: aplicar migraciones en producción solo dentro de un despliegue autorizado
docker compose -f /var/www/erp/src/docker-compose.production.yml run --rm web python manage.py migrate --no-input

# ⚠️ Cambio: modifica los estáticos publicados; preferir el flujo de despliegue autorizado
docker compose -f /var/www/erp/src/docker-compose.production.yml run --rm web python manage.py collectstatic --no-input
```

---

## 📝 3. Logs y Diagnóstico de Errores

Los logs de Django, uWSGI y Celery se persisten en el host mediante los volúmenes definidos en `docker-compose.production.yml`. Redis no tiene un volumen de logs de aplicación equivalente en esta configuración; consultar su salida mediante Docker.

### Ubicación de los logs

| Log | Archivo | Qué registra |
|---|---|---|
| **uWSGI** | `/var/www/erp/logs/uwsgi_erp.log` | Peticiones HTTP, errores 500, tiempos de respuesta |
| **Django** | `/var/www/erp/logs/django_prod.log` | Warnings, errores de Django, tracebacks |
| **Celery Worker** | `/var/www/erp/logs/celery_worker.log` | Ejecución de tareas asíncronas (facturación ARCA, emails, etc.) |
| **Celery Beat** | `/var/www/erp/logs/celery_beat.log` | Scheduler de tareas programadas (cuándo se disparan) |

### Ver logs en tiempo real

```bash
# uWSGI (peticiones web — el más útil para diagnosticar errores HTTP)
tail -f /var/www/erp/logs/uwsgi_erp.log

# Django (errores internos y warnings)
tail -f /var/www/erp/logs/django_prod.log

# Celery Worker (tareas en background)
tail -f /var/www/erp/logs/celery_worker.log

# Celery Beat (programador de tareas)
tail -f /var/www/erp/logs/celery_beat.log

# Ver las últimas 40 líneas de un log (sin follow)
tail -n 40 /var/www/erp/logs/celery_worker.log

# Logs de Redis desde Docker
docker compose -f /var/www/erp/src/docker-compose.production.yml logs --tail=40 redis
```

### Buscar errores específicos en logs

```bash
# Buscar errores 500 en uWSGI
grep -i "500\|error\|traceback" /var/www/erp/logs/uwsgi_erp.log | tail -20

# Buscar errores de Celery (tareas fallidas)
grep -i "error\|traceback\|exception" /var/www/erp/logs/celery_worker.log | tail -20

# Buscar errores de Django
grep -i "error\|warning\|critical" /var/www/erp/logs/django_prod.log | tail -20

# Buscar por fecha específica (ejemplo: hoy)
grep "$(date +%Y-%m-%d)" /var/www/erp/logs/uwsgi_erp.log | grep -i error
```

### Logs del sistema operativo

```bash
# Log general del sistema (errores de servicios, kernel, etc.)
sudo journalctl -xe --no-pager | tail -50

# Logs de SSH (intentos de acceso)
sudo journalctl -u ssh --since "1 hour ago" --no-pager

# Logs de fail2ban (IPs baneadas)
sudo tail -n 30 /var/log/fail2ban.log

# Logs de UFW (paquetes bloqueados por el firewall)
sudo grep UFW /var/log/syslog | tail -20
```

---

## 🔴 4. Redis (Caché y Broker Celery)

Redis funciona dentro de la red Docker con autenticación obligatoria (`requirepass`), configurada por Compose desde `REDIS_PASSWORD`. No uses `redis-cli -a <contraseña>`: el argumento puede quedar expuesto en historial o listado de procesos. Usa únicamente el mecanismo de entrega segura de secretos aprobado para el VPS; nunca copies el valor de la contraseña al chat.

### Verificaciones básicas

El healthcheck del servicio Compose ejecuta un `PING` autenticado. Para otras consultas administrativas autenticadas, sigue el procedimiento seguro de inyección de secretos del VPS; no pongas la contraseña en la línea de comandos.

> 🛑 **No ejecutar `FLUSHALL` como diagnóstico o limpieza de caché.** Redis sirve tanto caché como broker de Celery; `FLUSHALL` puede borrar datos de todos los DB lógicos, incluidas colas de tareas pendientes.

### Diagnóstico de problemas de Redis

```bash
# Verificar que Celery puede conectarse a Redis
docker exec erp_celery_worker celery -A erp_crm_bulonera inspect ping

# Ver tareas activas, reservadas o programadas en los workers
docker exec erp_celery_worker celery -A erp_crm_bulonera inspect active
docker exec erp_celery_worker celery -A erp_crm_bulonera inspect reserved
docker exec erp_celery_worker celery -A erp_crm_bulonera inspect scheduled
```

Las colas configuradas en producción son `default`, `sales`, `notifications`, `afip` y `heavy`; no asumir una clave Redis literal llamada `celery`.

---

## ⚙️ 5. Celery (Tareas Asíncronas)

Celery se usa para facturación ARCA/AFIP, envío de emails, generación de PDFs y tareas programadas.

### Estado y monitoreo

```bash
# Ver estado del worker (¿está escuchando tareas?)
docker exec erp_celery_worker celery -A erp_crm_bulonera inspect active

# Ver tareas registradas
docker exec erp_celery_worker celery -A erp_crm_bulonera inspect registered

# Ver tareas programadas (scheduled)
docker exec erp_celery_worker celery -A erp_crm_bulonera inspect scheduled

# Monitor visual (Flower) — solo accesible desde localhost o mediante túnel SSH
# URL: http://127.0.0.1:5555 (tras establecer túnel SSH: ssh -L 5555:127.0.0.1:5555 adminbuloneraalvear@erp.buloneraalvear.online)
```

### Reinicio de Workers

```bash
# Reiniciar solo el worker (si hay tareas atascadas)
docker compose -f /var/www/erp/src/docker-compose.production.yml restart celery_worker

# Reiniciar el scheduler
docker compose -f /var/www/erp/src/docker-compose.production.yml restart celery_beat

# Reiniciar ambos
docker compose -f /var/www/erp/src/docker-compose.production.yml restart celery_worker celery_beat
```

---

## 🗄️ 6. Base de Datos (MariaDB)

MariaDB corre directamente en el host (no en Docker). El ERP se conecta vía `host-gateway`.

### Configuración de Red y Blindaje
* **Bind Address:** `127.0.0.1,172.17.0.1` configurado en `/etc/mysql/mariadb.conf.d/50-server.cnf`
* **Defensa en Profundidad:** El puerto 3306 **no escucha en `0.0.0.0`**. Solo admite tráfico desde `localhost` (`127.0.0.1`) y la red bridge interna de Docker (`172.17.0.1`).
* **Verificación de escucha:** `sudo ss -tulpn | grep 3306` (debe mostrar únicamente `127.0.0.1:3306` y `172.17.0.1:3306`).

### Bases de datos

| Base de Datos | Usuario | Aplicación |
|---|---|---|
| `erp_db` | `erp_user` | ERP Django |
| `buloneraalvearDB` | `bulonera_user` | Web Legacy Bulonera |

### Comandos de diagnóstico

```bash
# Conectar a la consola de MariaDB
sudo mysql

# Conectar a una base específica
sudo mysql -u erp_user -p erp_db

# Ver conexiones activas
sudo mysql -e "SHOW STATUS LIKE 'Threads_connected';"

# Ver procesos en ejecución (queries activas)
sudo mysql -e "SHOW PROCESSLIST;"

# Ver tamaño de las bases de datos
sudo mysql -e "SELECT table_schema AS 'Base de Datos', 
  ROUND(SUM(data_length + index_length) / 1024 / 1024, 2) AS 'Tamaño (MB)' 
  FROM information_schema.TABLES GROUP BY table_schema;"

# Ver las tablas más pesadas del ERP
sudo mysql -e "SELECT table_name, 
  ROUND((data_length + index_length) / 1024 / 1024, 2) AS 'MB' 
  FROM information_schema.TABLES 
  WHERE table_schema = 'erp_db' 
  ORDER BY (data_length + index_length) DESC LIMIT 10;"
```

---

## 🔐 7. Backups Cifrados (AES-256)

El script usa **AES-256-CBC + PBKDF2** (100.000 iteraciones) y genera un checksum **SHA-256** del archivo cifrado. El checksum detecta cambios respecto de una suma confiable, pero no es una firma ni un MAC: no autentica el origen si el archivo y su checksum se reemplazan juntos. `shred` intenta sobrescribir el temporal sin cifrar; no garantiza borrado físico en SSD, almacenamiento copy-on-write o snapshots.

> 📖 **Código fuente completo del script (referencia local):** `docs/infra/script_creados.md` → Sección 1 (y utilidades versionadas en [scripts/README.md](scripts/README.md))

### Archivos clave

| Archivo | Ubicación | Descripción |
|---|---|---|
| **Script de backup** | `/usr/local/bin/backup_databases.sh` | `root:root` `0755`, `umask 077`; dump + gzip + AES-256 + SHA-256 + `shred` + sync `rclone` a `gdrive-backups` |
| **Clave de cifrado** | `/root/.backup_vault_key` | Clave maestra AES-256 (permisos `0400`, solo `root`) |
| **Configuración `rclone`** | `/root/.config/rclone/rclone.conf` | Credenciales OAuth de Google Drive para `gdrive-backups` (permisos `0600`, solo `root`) |
| **Backups cifrados** | `/var/backups/databases/<DB>/` | Directorio `0700`; archivos `.sql.gz.enc` + `.sha256` en `0600` (`root:root`) |
| **Log y cron diario** | `/var/log/backup_databases.log` | Cron `root` (`0 6 * * *`, 03:00 ART); archivo de log `0600` |

### Generar un backup bajo demanda

⚠️ Esta operación lee las bases de datos de producción, crea archivos en `/var/backups` y sincroniza con Google Drive; requiere autorización y espacio disponible.

```bash
sudo backup_databases.sh
```

### Verificar integridad del último backup

```bash
sudo sh -c 'cd /var/backups/databases/erp_db/ && sha256sum -c "$(ls -t *.sha256 | head -1)"'
# Resultado esperado: OK
```

### Restaurar un backup (procedimiento de alto riesgo)

> 🛑 La restauración sobrescribe datos de producción. No la ejecutes como verificación rutinaria. Requiere autorización explícita, confirmar base y archivo objetivo, validar checksum, respaldar el estado actual y acordar ventana de mantenimiento. Usa una ubicación temporal accesible solo por root y elimina el SQL descifrado al terminar. El ejemplo siguiente ilustra el orden de pasos; debe adaptarse al procedimiento aprobado del servidor.

```bash
# 1. Listar backups disponibles (requiere sudo por directorio 0700)
sudo ls -lh /var/backups/databases/erp_db/*.enc

# 2. Verificar integridad SHA-256
sudo sh -c 'cd /var/backups/databases/erp_db/ && sha256sum -c *.sha256'

# 3. Preparar carpeta temporal privada (solo root)
sudo install -d -m 700 /root/erp-restore

# Seleccionar y confirmar manualmente el archivo exacto verificado; no elegirlo a ciegas por fecha
LATEST_ENC="/var/backups/databases/erp_db/erp_db_YYYYMMDD_HHMMSS.sql.gz.enc"
# Descifrar el archivo elegido; no usar /tmp para el dump sin cifrar
sudo sh -c 'umask 077; openssl enc -d -aes-256-cbc -pbkdf2 -iter 100000 \
    -in "$1" \
    -out /root/erp-restore/restore.sql.gz \
    -pass file:/root/.backup_vault_key' sh "$LATEST_ENC"

# 4. Verificar integridad del gzip
sudo gzip -t /root/erp-restore/restore.sql.gz && echo "✓ Archivo íntegro"

# 5. Descomprimir
sudo gunzip /root/erp-restore/restore.sql.gz

# 6. 🛑 Restaurar en MariaDB (sobrescribe la BD objetivo)
sudo sh -c 'mysql erp_db < /root/erp-restore/restore.sql'

# 7. 🛑 Intentar eliminar el SQL temporal tras verificar la restauración
sudo shred -u /root/erp-restore/restore.sql
sudo rmdir /root/erp-restore
```

### Ver y limpiar backups antiguos

```bash
# Ver todos los backups con fecha y tamaño
sudo ls -lh /var/backups/databases/erp_db/
sudo ls -lh /var/backups/databases/buloneraalvearDB/

# Espacio total usado por backups
sudo du -sh /var/backups/databases/

# Localizar archivos vacíos para revisión manual (no borra nada)
sudo find /var/backups/databases/ -type f -size 0 -print
```

No borres backups automáticamente por tamaño cero sin inspeccionar el archivo, su checksum y la política de retención.

---

## 🧱 8. Firewall UFW y Puertos

El firewall sigue una política **Zero-Trust**: todo el tráfico entrante está bloqueado por defecto (`deny incoming`) y solo se permiten los puertos estrictamente necesarios.

### Ver estado actual del firewall

```bash
# Estado resumido
sudo ufw status

# Estado con números de regla (para eliminar reglas específicas)
sudo ufw status numbered

# Estado detallado (incluye políticas por defecto)
sudo ufw status verbose
```

### Puertos permitidos (estado normal)

| Puerto | Protocolo | Acceso | Propósito |
|---|---|---|---|
| `22` | TCP | `LIMIT` (rate-limited) | SSH (solo llaves públicas) |
| `80` | TCP | `ALLOW` | HTTP (redirige a HTTPS) |
| `443` | TCP | `ALLOW` | HTTPS terminado en OpenLiteSpeed; verificar la versión TLS negociada en el endpoint vigente. |
| `3306` | TCP | No expuesto a WAN; limitado por bind address y regla de red Docker vigente | MariaDB nativo del host; confirmar CIDR y regla efectivos con `ss` y `ufw status`. |
| `7080` | — | **BLOQUEADO por defecto** | OLS Admin (se abre bajo demanda con `ols-open`) |

### Ver qué puertos están escuchando realmente

```bash
sudo ss -tulpn | grep -E ':(22|80|443|7080|3306|6379|8002)'
```

### Gestión de reglas

```bash
# ⚠️ Cambio: una regla incorrecta puede exponer servicios o cortar el acceso SSH.
# No uses reglas genéricas sin confirmar origen, destino y acceso de recuperación.
sudo ufw allow 443/tcp comment "HTTPS"

# Eliminar una regla por número
sudo ufw status numbered
sudo ufw delete [NUMERO]

# Recargar el firewall después de cambios
sudo ufw reload
```

---

## 🚫 9. Fail2ban (Protección contra Fuerza Bruta)

Fail2ban monitorea los logs del servidor y banea automáticamente las IPs que realizan demasiados intentos fallidos.

> 📖 **Configuración actual:** `/etc/fail2ban/jail.d/custom-hardening.local`

### Jails activas

| Jail | Máx. Intentos | Tiempo de Baneo | Qué protege |
|---|---|---|---|
| `sshd` | 3 | 24 horas | Intentos fallidos de SSH |
| `recidive` | 2 (reincidencias en 24h) | 7 días | IPs que caen en múltiples jails |
| `django-erp` | Configurable | Configurable | Intentos fallidos de login en la app Django |

### Comandos de Fail2ban

```bash
# Ver todas las jails activas
sudo fail2ban-client status

# Estado detallado de cada jail
sudo fail2ban-client status sshd
sudo fail2ban-client status recidive
sudo fail2ban-client status django-erp

# Ver IPs actualmente baneadas en una jail
sudo fail2ban-client status sshd | grep "Banned IP"

# Desbanear una IP confirmada como legítima (reemplazar por la IP real verificada)
sudo fail2ban-client set sshd unbanip 203.0.113.10

# Ver el log de Fail2ban (baneos y desbaneos)
sudo tail -n 30 /var/log/fail2ban.log

# Reiniciar Fail2ban
sudo systemctl restart fail2ban
```

---

## 🌐 10. OpenLiteSpeed Admin (`ols-open` / `ols-close`)

La consola web de OpenLiteSpeed (`:7080`) está **cerrada por defecto** en el firewall. Se recomienda el túnel SSH, que no abre el puerto a Internet. `ols-open` modifica UFW y expone temporalmente el panel; úsalo solo si el túnel no es viable, con autorización y verificando el cierre posterior.

> 📖 **Código fuente completo de los scripts (referencia local):** `docs/infra/script_creados.md` → Sección 5

### Método A: Scripts `ols-open` / `ols-close` (Rápido)

```bash
# Abrir el puerto 7080 por 60 minutos (se cierra solo si te olvidas)
sudo ols-open

# Abrir con tiempo personalizado (ej. 30 minutos)
sudo ols-open 30

# Cerrar el puerto inmediatamente cuando terminaste
sudo ols-close

# Verificar que el puerto quedó cerrado
sudo ufw status | grep 7080 || echo "✅ Puerto 7080 bloqueado"
```

Una vez abierto, accedés desde tu navegador a:
`https://212.85.12.132:7080`

### Método B: Túnel SSH (recomendado; no abre el puerto)

```bash
# Desde tu PC (PowerShell o terminal):
ssh -L 7080:127.0.0.1:7080 adminbuloneraalvear@erp.buloneraalvear.online

# Abrir en navegador: https://127.0.0.1:7080
```

### Credenciales de OLS Admin

Obtén la credencial desde el gestor de secretos aprobado. No la imprimas con `cat`, no la copies a logs/chat y rótala mediante el procedimiento administrativo si se sospecha exposición.

---

## 🔑 11. SSH y Llaves de Acceso

### Configuración actual

| Parámetro | Valor | Archivo |
|---|---|---|
| `PasswordAuthentication` | `no` | `/etc/ssh/sshd_config.d/01-hardening.conf` |
| `PubkeyAuthentication` | `yes` | `/etc/ssh/sshd_config.d/01-hardening.conf` |
| `PermitRootLogin` | `no` | `/etc/ssh/sshd_config.d/01-hardening.conf` |
| `MaxAuthTries` | `4` | `/etc/ssh/sshd_config.d/01-hardening.conf` |
| `X11Forwarding` | `no` | `/etc/ssh/sshd_config.d/01-hardening.conf` |
| `AllowTcpForwarding` | `yes` | `/etc/ssh/sshd_config.d/01-hardening.conf` |

### Verificar la configuración activa de SSH

```bash
# Ver qué directiva ganó (la efectiva)
sudo sshd -T | grep -iE 'passwordauthentication|pubkeyauthentication|permitrootlogin'

# Inspeccionar archivos incluidos; confirmar siempre el resultado efectivo con `sshd -T`
ls -la /etc/ssh/sshd_config.d/

# Ver llaves autorizadas
cat ~/.ssh/authorized_keys
```

### Gestionar llaves autorizadas

```bash
# Agregar una nueva llave (para un nuevo dispositivo)
echo "ssh-ed25519 AAAA...NuevaLlave... nombre@dispositivo" >> ~/.ssh/authorized_keys

# Revocar acceso de un dispositivo (eliminar su línea del archivo)
nano ~/.ssh/authorized_keys
# Borrar la línea correspondiente y guardar (Ctrl+O, Enter, Ctrl+X)

# ⚠️ Cambio: validar sintaxis y conservar la sesión actual para evitar perder acceso.
sudo sshd -t
sudo systemctl restart ssh
# Abre una segunda sesión SSH y verifica el acceso antes de cerrar la actual.
```

---

## 🔒 12. SSL/TLS y Headers de Seguridad

### Verificaciones de SSL

```bash
# Verificar SSL y HSTS
curl -I https://erp.buloneraalvear.online/ | grep -i "Strict-Transport"

# Verificar X-Frame-Options y Content-Type-Options
curl -I https://erp.buloneraalvear.online/ | grep -E -i "X-Frame|Content-Type-Options"

# Verificar que el .env NO es accesible desde la web
curl -I https://erp.buloneraalvear.online/.env | grep "403\|404"
# Resultado esperado: 403 Forbidden o 404 Not Found

# Ver la versión TLS negociada en esta conexión (no enumera todas las versiones admitidas)
curl -vvv https://erp.buloneraalvear.online/ 2>&1 | grep "TLS\|SSL"
```

---

## 📂 13. Sistema de Archivos y Permisos

### Verificaciones críticas

```bash
# Permisos del .env (debe ser 600 — solo legible por el dueño) y ausencia de residuos .env.save
stat -c "%U:%G %a %n" /var/www/erp/src/.env
ls -la /var/www/erp/src/.env.save 2>/dev/null || echo "✅ Sin archivo residual .env.save"

# Permisos de certificados AFIP/ARCA (750 dirs, 440 archivos bajo ubuntu:erp-certs; cero acceso público)
stat -c "%U:%G %a %n" /var/www/erp/src/afip/certs /var/www/erp/src/afip/certs/homologacion /var/www/erp/src/afip/certs/produccion
stat -c "%U:%G %a %n" /var/www/erp/src/afip/certs/*/*

# Validar lectura efectiva desde los contenedores del ERP (no debe fallar tras endurecer a 750/440)
docker exec erp_web test -r /app/afip/certs/produccion/certificado_con_clave_produccion.pem && echo "✅ erp_web lee certificado OK"
docker exec erp_celery_worker test -r /app/afip/certs/produccion/certificado_con_clave_produccion.pem && echo "✅ erp_celery_worker lee certificado OK"

# Permisos de claves privadas AFIP (700 directorio, 400 archivos .key)
stat -c "%U:%G %a %n" /var/www/erp/src/afip/keys /var/www/erp/src/afip/keys/*/*.key

# Verificar que no existan archivos propiedad de root en el checkout excluyendo afip/certs
find /var/www/erp/src -path /var/www/erp/src/afip/certs -prune -o -user root -ls

# Permisos de la clave de cifrado de backups, rclone.conf y bóveda local (solo root)
sudo stat -c "%a" /root/.backup_vault_key
sudo stat -c "%U:%G %a %n" /root/.config/rclone/rclone.conf /var/backups/databases /var/log/backup_databases.log

# Confirmar cron diario de backup en root y ausencia de @reboot inseguros sobre afip/certs
sudo crontab -l

# Espacio en disco del servidor
df -h /
df -h /var/www/erp/

# Espacio usado por backups
sudo du -sh /var/backups/databases/

# Espacio usado por logs
du -sh /var/www/erp/logs/

# Espacio usado por media compartida
du -sh /var/www/shared/media/

# RAM disponible
free -h

# Carga del sistema
uptime
```

---

## 🧰 14. Scripts de Infraestructura (Referencia Rápida)

Todos los scripts de servidor están documentados en detalle en `docs/infra/script_creados.md` (documentación local) y la infraestructura Docker en [deployment/README.md](deployment/README.md).

| Script | Ubicación | Ejecución | Función |
|---|---|---|---|
| `backup_databases.sh` | `/usr/local/bin/backup_databases.sh` | `sudo backup_databases.sh` (cron `root` `0 6 * * *`) | Backup cifrado AES-256 (`umask 077`, `0600`) de `buloneraalvearDB` y `erp_db`, SHA-256 y sync `rclone` a Google Drive |
| `erp_status.sh` | `~/erp_status.sh` | `sudo ~/erp_status.sh` | Diagnóstico rápido: Docker, HTTP, disco, RAM, Redis, Celery, DB, logs |
| `deploy_erp.sh` | `/usr/local/bin/deploy_erp.sh` | `deploy_erp.sh` (sin `sudo`) | Deploy seguro: guardrail anti-root (`EUID -eq 0`), `.env` `600`, rama `main`, `git pull --ff-only` + `build` + `migrate` + `collectstatic` + `restart` |
| `ols-open` | `/usr/local/bin/ols-open` | `sudo ols-open [min]` | Abrir puerto 7080 temporalmente con auto-cierre (default 60 min) |
| `ols-close` | `/usr/local/bin/ols-close` | `sudo ols-close` | Cerrar puerto 7080 inmediatamente |

---

## ✅ 15. Revisión Periódica de Operación y Controles

Ejecutar estas comprobaciones de solo lectura periódicamente (semanal o quincenal). Esta lista operativa no sustituye una auditoría formal de ciberseguridad ni verifica por sí sola el estado real de cada control.

### Salud General (lecturas salvo donde se indique)

```bash
# 1. Estado de contenedores Docker
docker compose -f /var/www/erp/src/docker-compose.production.yml ps

# 2. Healthchecks
docker inspect -f '{{.Name}}: {{.State.Health.Status}}' erp_web erp_redis

# 3. Chequeo de Django
docker exec erp_web python manage.py check

# 4. Mostrar migraciones pendientes (salida vacía significa que no se encontraron)
docker exec erp_web python manage.py showmigrations | grep -E '^\[ \]' || true

# 5. Estado rápido del sistema
sudo ~/erp_status.sh
```

### Seguridad Perimetral

```bash
# 6. Firewall — verificar que solo 22, 80, 443 están abiertos a WAN
sudo ufw status

# 7. OLS Admin cerrado por defecto
sudo ufw status | grep 7080 || echo "✅ Puerto 7080 correctamente bloqueado"

# 8. SSH no acepta contraseñas ni login directo de root
sudo sshd -T | grep -E "passwordauthentication|permitrootlogin"
# Esperado: passwordauthentication no, permitrootlogin no

# 9. MariaDB blindado (solo localhost y red Docker, nunca 0.0.0.0)
sudo ss -tulpn | grep 3306
# Esperado: 127.0.0.1:3306 y 172.17.0.1:3306

# 10. Fail2ban activo con jails correctas
sudo fail2ban-client status

# 11. IPs baneadas recientemente
sudo tail -n 20 /var/log/fail2ban.log | grep Ban
```

### Integridad de Datos

```bash
# 11. Verificar integridad del último backup cifrado
sudo sh -c 'cd /var/backups/databases/erp_db/ && sha256sum -c "$(ls -t *.sha256 | head -1)"'

# 12. Espacio en disco
df -h /

# 13. Espacio de backups
sudo du -sh /var/backups/databases/

# 14. Permisos del .env, certificados AFIP/ARCA, vault key y rclone.conf
stat -c "%U:%G %a %n" /var/www/erp/src/.env
stat -c "%U:%G %a %n" /var/www/erp/src/afip/certs /var/www/erp/src/afip/certs/produccion /var/www/erp/src/afip/certs/produccion/*.pem
sudo stat -c "%a" /root/.backup_vault_key
sudo stat -c "%a" /root/.config/rclone/rclone.conf
```

La revisión periódica comprueba el backup existente; no genera uno nuevo automáticamente. Para un backup bajo demanda, usa la sección 7 y el procedimiento autorizado.

---

*Última revisión documental: Diciembre 2026. Las configuraciones del VPS deben comprobarse en el servidor; esta fecha no certifica el estado actual del host.*
