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
broker=$(docker ps --all --filter 'name=^/pq-mosquitto$' --format '{{.ID}}|{{.State}}|{{.Label "com.docker.compose.project"}}|{{.Label "com.docker.compose.service"}}')
IFS='|' read -r id estado proyecto servicio <<EOF
$broker
EOF
case "$modo:$proyecto:$servicio:$id" in
    seguro:parqueadero-inseguro:mosquitto:*|inseguro:parqueadero:mosquitto:*)
        case "$estado" in
            exited|created)
                printf 'Liberando el nombre del broker detenido de %s.\n' "$proyecto"
                docker rm "$id" >/dev/null
                ;;
            *)
                printf 'El otro modo está activo. Ejecuta sh scripts/cambiar-modo.sh %s.\n' "$modo" >&2
                exit 1
                ;;
        esac
        ;;
    seguro:parqueadero:mosquitto:*|inseguro:parqueadero-inseguro:mosquitto:*|*:::) ;;
    *)
        echo 'El nombre pq-mosquitto pertenece a un contenedor ajeno al proyecto.' >&2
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
