#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. ./scripts/compose-modo.sh

case "${1:-}" in
    seguro) destino=seguro; anterior=inseguro ;;
    inseguro) destino=inseguro; anterior=seguro ;;
    *) echo 'Uso: sh scripts/cambiar-modo.sh seguro|inseguro' >&2; exit 2 ;;
esac
compose_modo "$destino" config --quiet
proyecto=$(docker ps --filter 'name=^/pq-mosquitto$' --format '{{.Label "com.docker.compose.project"}}')
case "$anterior:$proyecto" in
    seguro:parqueadero|inseguro:parqueadero-inseguro)
        if [ "$anterior" = seguro ] && direccion=$(compose_modo seguro port grafana 3000 2>/dev/null); then
            umask 077
            compose_modo seguro config --format json |
                python3 scripts/preparar-grafana.py seguro "$direccion"
        fi
        compose_modo "$anterior" stop
        compose_modo "$anterior" rm -f mosquitto
        if ! sh scripts/iniciar.sh "$destino"; then
            printf 'El modo %s falló. Restaurando %s.\n' "$destino" "$anterior" >&2
            compose_modo "$destino" stop
            compose_modo "$destino" rm -f mosquitto
            sh scripts/iniciar.sh "$anterior"
            exit 1
        fi
        ;;
    *) sh scripts/iniciar.sh "$destino" ;;
esac
