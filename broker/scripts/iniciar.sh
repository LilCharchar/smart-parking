#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."
. ./scripts/compose-modo.sh

modo=${1:-seguro}
case "$modo" in seguro|inseguro) ;; *) echo 'Uso: sh scripts/iniciar.sh [seguro|inseguro]' >&2; exit 2 ;; esac

if [ ! -f ".env.$modo" ]; then
    printf 'Falta .env.%s. Completa la plantilla .env.%s.example.\n' "$modo" "$modo" >&2
    exit 1
fi

compose_modo "$modo" config --quiet
proyecto=$(docker ps --filter 'name=^/pq-mosquitto$' --format '{{.Label "com.docker.compose.project"}}')
case "$modo:$proyecto" in
    seguro:parqueadero-inseguro|inseguro:parqueadero)
        printf 'El otro modo está activo. Ejecuta sh scripts/cambiar-modo.sh %s.\n' "$modo" >&2
        exit 1
        ;;
esac
compose_modo "$modo" up -d influxdb
for intento in $(seq 1 45); do
    if compose_modo "$modo" exec -T influxdb sh -ec '
        influx ping --host http://127.0.0.1:8086 >/dev/null &&
        influx bucket list --name "$DOCKER_INFLUXDB_INIT_BUCKET" --org "$DOCKER_INFLUXDB_INIT_ORG" \
          --token "$DOCKER_INFLUXDB_INIT_ADMIN_TOKEN" >/dev/null
    ' >/dev/null 2>&1; then
        sh scripts/preparar-ingesta.sh "$modo"
        compose_modo "$modo" up -d --build --wait --wait-timeout 90
        compose_modo "$modo" config --format json |
            python3 scripts/preparar-grafana.py "$modo" "$(compose_modo "$modo" port grafana 3000)"
        compose_modo "$modo" ps
        printf '\nModo MQTT: %s\nPanel: http://%s\n' "$modo" "$(compose_modo "$modo" port web 80)"
        exit 0
    fi
    sleep 2
done
echo 'InfluxDB no terminó de inicializarse o las credenciales no coinciden con el volumen.' >&2
exit 1
