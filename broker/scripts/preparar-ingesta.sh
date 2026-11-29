#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."

compose() {
    docker compose --env-file .env.seguro -f docker-compose.yml -f docker-compose.metricas.yml "$@"
}

if [ ! -s secrets/detector-mqtt.password ]; then
    clave=$(sed -n 's/^detector=//p' secrets/credenciales.txt)
    if [ -z "$clave" ]; then
        printf '%s\n' 'Falta la credencial MQTT existente de detector.' >&2
        exit 1
    fi
    printf '%s\n' "$clave" > secrets/detector-mqtt.password
fi

if [ ! -s secrets/ingesta-influx.token ] || [ ! -s secrets/grafana-influx.token ]; then
    buckets=$(compose exec -T influxdb sh -ec '
        export INFLUX_TOKEN="$DOCKER_INFLUXDB_INIT_ADMIN_TOKEN"
        export INFLUX_ORG="$DOCKER_INFLUXDB_INIT_ORG"
        influx bucket list --name "$DOCKER_INFLUXDB_INIT_BUCKET" --json
    ')
    bucket_id=$(printf '%s' "$buckets" | python3 -c 'import json,sys; items=json.load(sys.stdin); print(items[0]["id"] if len(items) == 1 else "")')
    if [ -z "$bucket_id" ]; then
        printf '%s\n' 'No se pudo consultar el bucket de InfluxDB.' >&2
        exit 1
    fi
    crear_token() {
        archivo=$1
        permiso=$2
        descripcion=$3
        if [ -s "$archivo" ]; then
            return
        fi
        respuesta=$(compose exec -T influxdb sh -ec '
            export INFLUX_TOKEN="$DOCKER_INFLUXDB_INIT_ADMIN_TOKEN"
            export INFLUX_ORG="$DOCKER_INFLUXDB_INIT_ORG"
            influx auth create --description "$1" "$2" "$3" --json
        ' sh "$descripcion" "$permiso" "$bucket_id")
        token=$(printf '%s' "$respuesta" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
        test -n "$token"
        printf '%s\n' "$token" > "$archivo"
    }

    crear_token secrets/ingesta-influx.token --write-bucket 'escritura de ingesta MQTT'
    crear_token secrets/grafana-influx.token --read-bucket 'lectura de eventos desde Grafana'
fi

printf '%s\n' 'Credenciales locales de ingesta y Grafana listas.'
