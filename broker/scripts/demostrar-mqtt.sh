#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. ./scripts/compose-modo.sh

proyecto=$(docker ps --filter 'name=^/pq-mosquitto$' --format '{{.Label "com.docker.compose.project"}}')
case "$proyecto" in
    parqueadero)
        printf '%s\n' 'SEGURO · 8883 · TLS con CA y autenticación'
        compose_modo seguro exec -T mosquitto sh -ec '
            resultado=0
            salida=$(mosquitto_sub -h localhost -p 8883 --cafile /mosquitto/run/ca.crt \
                -i "demo-anon-$$" -t "\$SYS/broker/uptime" -C 1 -W 4 2>&1) || resultado=$?
            if [ "$resultado" = 0 ] || ! printf "%s\n" "$salida" | grep -Eqi "not authori[sz]ed|bad user name or password"; then
                printf "El rechazo esperado no se pudo verificar.\n%s\n" "$salida" >&2
                exit 1
            fi
            printf "%s\n" "Sin credencial: el broker rechazó la conexión."
            uptime=$(mosquitto_sub -h localhost -p 8883 --cafile /mosquitto/run/ca.crt \
                -u monitor -P "$(cat /mosquitto/secrets/monitor.txt)" \
                -i "demo-tls-$$" -t "\$SYS/broker/uptime" -C 1 -W 15)
            printf "Con credencial y CA: lectura confirmada (%s).\n" "$uptime"
        '
        ;;
    parqueadero-inseguro)
        printf '%s\n' 'INSEGURO · 1883 · MQTT en texto plano sin credenciales'
        compose_modo inseguro exec -T mosquitto sh -ec '
            topico="pq/demo/transporte/$$"
            mensaje="mensaje de demostracion sin credenciales"
            borrar() {
                mosquitto_pub -h localhost -p 1883 -t "$topico" -q 1 -r -n
            }
            trap borrar EXIT
            mosquitto_pub -h localhost -p 1883 -t "$topico" -q 1 -r -m "$mensaje"
            lectura=$(mosquitto_sub -h localhost -p 1883 -t "$topico" -C 1 -W 5)
            test "$lectura" = "$mensaje"
            printf "Publicación anónima recibida en %s: %s\n" "$topico" "$lectura"
        '
        ;;
    *) echo 'Primero arranca uno de los modos del parqueadero.' >&2; exit 1 ;;
esac
