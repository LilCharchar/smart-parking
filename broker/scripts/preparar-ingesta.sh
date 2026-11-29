#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."

. ./scripts/compose-modo.sh
modo=${1:-seguro}
case "$modo" in
    seguro) escritura=secrets/ingesta-influx.token; lectura=secrets/grafana-influx.token ;;
    inseguro) escritura=secrets/ingesta-inseguro-influx.token; lectura=secrets/grafana-inseguro-influx.token ;;
    *) exit 2 ;;
esac

if [ "$modo" = seguro ] && [ ! -s secrets/detector-mqtt.password ]; then
    clave=$(sed -n 's/^detector=//p' secrets/credenciales.txt)
    if [ -z "$clave" ]; then
        printf '%s\n' 'Falta la credencial MQTT existente de detector.' >&2
        exit 1
    fi
    printf '%s\n' "$clave" > secrets/detector-mqtt.password
fi

if [ ! -s "$escritura" ] || [ ! -s "$lectura" ]; then
    buckets=$(compose_modo "$modo" exec -T influxdb sh -ec '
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
        respuesta=$(compose_modo "$modo" exec -T influxdb sh -ec '
            export INFLUX_TOKEN="$DOCKER_INFLUXDB_INIT_ADMIN_TOKEN"
            export INFLUX_ORG="$DOCKER_INFLUXDB_INIT_ORG"
            influx auth create --description "$1" "$2" "$3" --json
        ' sh "$descripcion" "$permiso" "$bucket_id")
        token=$(printf '%s' "$respuesta" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
        test -n "$token"
        printf '%s\n' "$token" > "$archivo"
    }

    crear_token "$escritura" --write-bucket 'escritura de ingesta MQTT'
    crear_token "$lectura" --read-bucket 'lectura de eventos desde Grafana'
fi

printf '%s\n' 'Credenciales locales de ingesta y Grafana listas.'
