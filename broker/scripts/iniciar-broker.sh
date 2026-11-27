#!/bin/sh
# -----------------------------------------------------------------------------
# Arranque del broker dentro del contenedor.
# Copia contraseñas, ACL y certificados a /mosquitto/run con dueño "mosquitto"
# y permisos restrictivos. Mosquitto 2.1 rechaza o advierte sobre archivos de
# contraseñas legibles por otros usuarios, y en Docker Desktop (Windows/macOS)
# los archivos montados llegan con permisos abiertos.
# -----------------------------------------------------------------------------
set -eu

SECRETS=/mosquitto/secrets
RUN=/mosquitto/run
CONF=${MOSQUITTO_CONF:-/mosquitto/config/mosquitto.conf}

falta() {
    echo "ERROR: falta $1. Ejecuta primero los pasos 2 y 3 del README." >&2
    exit 1
}

[ -f "$SECRETS/passwd" ]     || falta "secrets/passwd"
[ -f "$SECRETS/ca.crt" ]     || falta "secrets/ca.crt"
[ -f "$SECRETS/server.crt" ] || falta "secrets/server.crt"
[ -f "$SECRETS/server.key" ] || falta "secrets/server.key"
[ -f /mosquitto/config/acl ] || falta "config/acl"

mkdir -p "$RUN" /mosquitto/data /mosquitto/log

install -m 0600 -o mosquitto -g mosquitto "$SECRETS/passwd"     "$RUN/passwd"
install -m 0600 -o mosquitto -g mosquitto /mosquitto/config/acl "$RUN/acl"
install -m 0644 -o mosquitto -g mosquitto "$SECRETS/ca.crt"     "$RUN/ca.crt"
install -m 0644 -o mosquitto -g mosquitto "$SECRETS/server.crt" "$RUN/server.crt"
install -m 0600 -o mosquitto -g mosquitto "$SECRETS/server.key" "$RUN/server.key"
chown -R mosquitto:mosquitto /mosquitto/data /mosquitto/log

echo "Broker: archivos de seguridad listos en $RUN. Iniciando Mosquitto..."
exec /usr/sbin/mosquitto -c "$CONF"
