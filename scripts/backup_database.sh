#!/bin/bash
# ==============================================================================
# backup_database.sh (instalado en el VPS como /usr/local/bin/backup_databases.sh)
#
# QUÉ:
#   Respalda buloneraalvearDB y erp_db en el host VPS con mysqldump, compresión
#   gzip, cifrado AES-256-CBC (PBKDF2), checksum SHA-256, shred del temporal y
#   sincronización offsite vía rclone hacia Google Drive (remoto gdrive-backups).
#
# POR QUÉ:
#   1. Exige EUID 0 porque /root/.backup_vault_key (0400) y rclone.conf (0600)
#      son exclusivos de root; un cron sin privilegios fallaba silenciosamente.
#   2. Fija umask 077 y PATH explícito para que los dumps temporales y finales
#      nazcan en 0600 y el entorno mínimo de cron encuentre rclone/mysqldump.
#   3. Propaga fallos de rclone con OVERALL_STATUS=1 en lugar de enmascararlos.
# ==============================================================================
set -euo pipefail

export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
umask 077

if [ "$EUID" -ne 0 ]; then
    echo "❌ ERROR: Ejecutá este script con sudo: sudo backup_databases.sh"
    exit 1
fi

BACKUP_BASE_DIR="/var/backups/databases"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
MYSQL_USER="root"
MYSQL_HOST="localhost"
RETENTION_DAYS=7
VAULT_KEY="/root/.backup_vault_key"
RCLONE_CONFIG="/root/.config/rclone/rclone.conf"
REMOTE="gdrive-backups"

# POR QUÉ: Evitar barras de progreso ANSI en logs cuando corre bajo cron sin TTY.
if [ -t 1 ]; then
    RCLONE_FLAGS="--progress"
else
    RCLONE_FLAGS="--stats-one-line --stats=30s"
fi

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

echo -e "${YELLOW}═══════════════════════════════════════════════════${NC}"
echo -e "${YELLOW}Iniciando Backup Cifrado de Bases de Datos ($(date -Is))${NC}"
echo -e "${YELLOW}═══════════════════════════════════════════════════${NC}"

if [ ! -f "$VAULT_KEY" ]; then
    echo -e "${RED}✗ ERROR: No se encontró la clave de cifrado en ${VAULT_KEY}${NC}"
    exit 1
fi

if [ ! -f "$RCLONE_CONFIG" ]; then
    echo -e "${RED}✗ ERROR: No se encontró la configuración de rclone en ${RCLONE_CONFIG}${NC}"
    exit 1
fi

mkdir -p "$BACKUP_BASE_DIR"
chmod 700 "$BACKUP_BASE_DIR"

backup_database() {
    local DB_NAME=$1
    local BACKUP_DIR="${BACKUP_BASE_DIR}/${DB_NAME}"
    local BACKUP_FILE="${BACKUP_DIR}/${DB_NAME}_${TIMESTAMP}.sql"
    local BACKUP_FILE_GZ="${BACKUP_FILE}.gz"
    local BACKUP_FILE_ENC="${BACKUP_FILE_GZ}.enc"
    local REMOTE_OK=0

    echo -e "\n${YELLOW}→ Haciendo backup de: ${DB_NAME}${NC}"
    mkdir -p "$BACKUP_DIR"
    chmod 700 "$BACKUP_DIR"

    # 1. Dump SQL consistente (sin bloquear tablas InnoDB)
    if mysqldump -u "$MYSQL_USER" -h "$MYSQL_HOST" \
        --single-transaction \
        --quick \
        --lock-tables=false \
        "$DB_NAME" > "$BACKUP_FILE"; then
        echo -e "${GREEN}✓ Dump completado${NC}"
    else
        echo -e "${RED}✗ Error en backup de ${DB_NAME}${NC}"
        rm -f "$BACKUP_FILE"
        return 1
    fi

    # 2. Comprimir con gzip
    echo -e "${YELLOW}→ Comprimiendo...${NC}"
    if gzip "$BACKUP_FILE"; then
        echo -e "${GREEN}✓ Compresión completada${NC}"
    else
        echo -e "${RED}✗ Error en compresión de ${DB_NAME}${NC}"
        rm -f "$BACKUP_FILE" "$BACKUP_FILE_GZ"
        return 1
    fi

    # 3. Cifrar con OpenSSL AES-256-CBC + PBKDF2 (100.000 iteraciones)
    echo -e "${YELLOW}→ Cifrando con AES-256...${NC}"
    if openssl enc -aes-256-cbc -salt -pbkdf2 -iter 100000 \
        -in "$BACKUP_FILE_GZ" \
        -out "$BACKUP_FILE_ENC" \
        -pass file:"$VAULT_KEY"; then
        echo -e "${GREEN}✓ Cifrado completado${NC}"
    else
        echo -e "${RED}✗ Error en cifrado de ${DB_NAME}${NC}"
        shred -u "$BACKUP_FILE_GZ" 2>/dev/null || rm -f "$BACKUP_FILE_GZ"
        rm -f "$BACKUP_FILE_ENC"
        return 1
    fi

    # 4. Checksum SHA-256 para validación de integridad
    echo -e "${YELLOW}→ Generando checksum SHA-256...${NC}"
    sha256sum "$BACKUP_FILE_ENC" > "${BACKUP_FILE_ENC}.sha256"
    echo -e "${GREEN}✓ Checksum generado${NC}"

    # 5. Destrucción segura del archivo comprimido sin cifrar
    echo -e "${YELLOW}→ Triturando archivo temporal sin cifrar...${NC}"
    shred -u "$BACKUP_FILE_GZ"
    echo -e "${GREEN}✓ Temporal destruido (shred)${NC}"
    ls -lh "$BACKUP_FILE_ENC"

    # 6. Sincronización Remota a Google Drive (Offsite)
    echo -e "${YELLOW}→ Sincronizando a bóveda remota (Google Drive)...${NC}"
    if rclone --config "$RCLONE_CONFIG" copy "$BACKUP_FILE_ENC" "${REMOTE}:${DB_NAME}/" $RCLONE_FLAGS \
       && rclone --config "$RCLONE_CONFIG" copy "${BACKUP_FILE_ENC}.sha256" "${REMOTE}:${DB_NAME}/" $RCLONE_FLAGS; then
        echo -e "${GREEN}✓ Backup de ${DB_NAME} sincronizado a Google Drive${NC}"
        REMOTE_OK=1
    else
        echo -e "${RED}✗ ERROR: Falló la sincronización remota a Google Drive para ${DB_NAME}${NC}"
    fi

    echo -e "${YELLOW}→ Limpiando backups antiguos en nube (> ${RETENTION_DAYS} días)...${NC}"
    rclone --config "$RCLONE_CONFIG" delete "${REMOTE}:${DB_NAME}/" --min-age "${RETENTION_DAYS}d" 2>/dev/null || true

    # 7. Rotación de backups antiguos LOCALES (> RETENTION_DAYS días)
    echo -e "${YELLOW}→ Limpiando backups antiguos locales (> ${RETENTION_DAYS} días)...${NC}"
    find "$BACKUP_DIR" -type f \( -name "*.sql" -o -name "*.gz" -o -name "*.enc" -o -name "*.sha256" \) -mtime +"$RETENTION_DAYS" -delete

    if [ "$REMOTE_OK" -ne 1 ]; then
        return 1
    fi
    return 0
}

OVERALL_STATUS=0

if backup_database "buloneraalvearDB"; then
    echo -e "${GREEN}✓ buloneraalvearDB: EXITOSO (LOCAL + DRIVE CIFRADO)${NC}"
else
    echo -e "${RED}✗ buloneraalvearDB: CON ERRORES${NC}"
    OVERALL_STATUS=1
fi

if backup_database "erp_db"; then
    echo -e "${GREEN}✓ erp_db: EXITOSO (LOCAL + DRIVE CIFRADO)${NC}"
else
    echo -e "${RED}✗ erp_db: CON ERRORES${NC}"
    OVERALL_STATUS=1
fi

echo -e "\n${YELLOW}═══════════════════════════════════════════════════${NC}"
if [ "$OVERALL_STATUS" -eq 0 ]; then
    echo -e "${GREEN}✓ Proceso de Backup Cifrado Finalizado OK ($(date -Is))${NC}"
else
    echo -e "${RED}⚠ Proceso de Backup Finalizado CON ERRORES ($(date -Is))${NC}"
fi
echo -e "${YELLOW}═══════════════════════════════════════════════════${NC}"
exit "$OVERALL_STATUS"
