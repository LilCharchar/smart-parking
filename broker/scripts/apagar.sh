#!/bin/sh
set -eu

for proyecto in parqueadero parqueadero-inseguro; do
    # Los IDs devueltos por Docker se separan por líneas.
    contenedores=$(docker ps --quiet --filter "label=com.docker.compose.project=$proyecto")
    if [ -n "$contenedores" ]; then
        printf 'Deteniendo %s…\n' "$proyecto"
        set -- $contenedores
        docker stop "$@"
    fi
done

printf '%s\n' 'Parqueadero apagado. Los datos se conservan.'
