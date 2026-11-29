#!/bin/sh
set -eu

cd "$(dirname "$0")/.."

if [ ! -f .env.seguro ]; then
    printf '%s\n' 'Falta broker/.env.seguro. Copia .env.seguro.example y completa sus valores.' >&2
    exit 1
fi

compose() {
    docker compose --env-file .env.seguro -f docker-compose.yml -f docker-compose.metricas.yml "$@"
}

compose config --quiet
compose up -d --wait --wait-timeout 60
compose ps
printf '\nGrafana: http://%s\n' "$(compose port grafana 3000)"
printf '%s\n' 'Escuchando p1 y p2. Coloca y retira un objeto frente a cada sensor.' \
    'Pulsa Ctrl+C para salir del visor.'

exec docker compose --env-file .env.seguro -f docker-compose.yml -f docker-compose.metricas.yml \
    --profile herramientas run --rm --no-deps --entrypoint /bin/sh pruebas -ec '
        clave=$(sed -n "s/^telegraf=//p" /secrets/credenciales.txt)
        if [ -z "$clave" ]; then
            printf "%s\n" "Falta la credencial MQTT de telegraf." >&2
            exit 1
        fi
        exec mosquitto_sub -h mosquitto -p 8883 --cafile /secrets/ca.crt \
            -u telegraf -P "$clave" -i "visor-$(hostname)" -q 1 -v -R \
            -t "pq/v1/puesto/+/evento"
    '
