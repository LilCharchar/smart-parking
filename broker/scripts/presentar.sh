#!/bin/sh
set -eu

cd "$(dirname "$0")/.."

. ./scripts/compose-modo.sh
sh scripts/iniciar.sh seguro
printf '%s\n' 'Escuchando p1 y p2. Coloca y retira un objeto frente a cada sensor.' \
    'Pulsa Ctrl+C para salir del visor.'

compose_modo seguro \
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
