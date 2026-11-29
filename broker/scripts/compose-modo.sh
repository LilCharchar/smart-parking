# Funciones compartidas por los scripts. Ejecutar desde broker/.
compose_modo() {
    modo_compose=$1
    shift
    case "$modo_compose" in
        seguro)
            docker compose --env-file .env.seguro -f docker-compose.yml \
                -f docker-compose.metricas.yml -f docker-compose.ingesta.yml \
                -f docker-compose.api.yml -f docker-compose.web.yml "$@"
            ;;
        inseguro)
            docker compose --env-file .env.inseguro -f docker-compose.inseguro.yml \
                -f docker-compose.metricas.yml -f docker-compose.ingesta.yml \
                -f docker-compose.api.yml -f docker-compose.web.yml \
                -f docker-compose.operacion-insegura.yml "$@"
            ;;
        *) return 2 ;;
    esac
}
