#!/bin/sh
# -----------------------------------------------------------------------------
# Pruebas automáticas del broker: autenticación, TLS, ACL, retain, Last Will
# y límite de tamaño. Cada prueba dice qué amenaza STRIDE verifica.
#
#   docker compose --profile herramientas run --rm pruebas
#
# Sale con código 0 solo si todas pasan. Usa client IDs "prueba-*", así que
# no desconecta a los ESP32 ni al detector si están corriendo.
# -----------------------------------------------------------------------------
set -u

HOST=${BROKER_HOST_PRUEBAS:-mosquitto}
PORT=8883
CA=${CA_FILE:-/secrets/ca.crt}
CRED=${CRED_FILE:-/secrets/credenciales.txt}

[ -f "$CA" ]   || { echo "Falta $CA" >&2; exit 2; }
[ -f "$CRED" ] || { echo "Falta $CRED" >&2; exit 2; }

clave() { grep "^$1=" "$CRED" | cut -d= -f2-; }

OK=0
FALLAS=0
N=0
TMP=$(mktemp -d)

resultado() { # $1 = descripción, $2 = 0 si pasó
    N=$((N + 1))
    if [ "$2" -eq 0 ]; then
        OK=$((OK + 1)); printf "  %2d [PASA]  %s\n" "$N" "$1"
    else
        FALLAS=$((FALLAS + 1)); printf "  %2d [FALLA] %s\n" "$N" "$1"
    fi
}

pub() { # usuario tópico mensaje [opciones extra...]
    u=$1; t=$2; m=$3; shift 3
    mosquitto_pub -h "$HOST" -p "$PORT" --cafile "$CA" -V mqttv311 \
        -u "$u" -P "$(clave "$u")" -i "prueba-pub-$u-$$" -q 1 -t "$t" -m "$m" "$@" >/dev/null 2>&1
}

# llega: ¿el suscriptor recibe lo que publica el emisor? (-R ignora retenidos viejos)
#   $1 desc  $2 esperado (si|no)  $3 usuario_sub  $4 tópico_sub
#   $5 usuario_pub  $6 tópico_pub  $7 mensaje
llega() {
    out="$TMP/sub.$N"
    mosquitto_sub -h "$HOST" -p "$PORT" --cafile "$CA" -V mqttv311 \
        -u "$3" -P "$(clave "$3")" -i "prueba-sub-$3-$$" -q 1 -t "$4" -C 1 -W 4 -R >"$out" 2>/dev/null &
    spid=$!
    sleep 1
    pub "$5" "$6" "$7"
    wait "$spid" 2>/dev/null
    if grep -qF -- "$7" "$out"; then recibido=si; else recibido=no; fi
    [ "$recibido" = "$2" ]; resultado "$1" $?
}

echo "Broker: $HOST:$PORT"
echo
echo "1. Autenticación y TLS (Spoofing, Information disclosure)"

mosquitto_pub -h "$HOST" -p "$PORT" --cafile "$CA" -i prueba-anon-$$ -t pq/v1/x -m x >/dev/null 2>&1
[ $? -ne 0 ]; resultado "Cliente anónimo es rechazado" $?

mosquitto_pub -h "$HOST" -p "$PORT" --cafile "$CA" -u nodo-p1 -P clave-falsa -i prueba-mal-$$ -t pq/v1/x -m x >/dev/null 2>&1
[ $? -ne 0 ]; resultado "Contraseña incorrecta es rechazada" $?

mosquitto_pub -h "$HOST" -p "$PORT" -u nodo-p1 -P "$(clave nodo-p1)" -i prueba-plano-$$ -t pq/v1/x -m x >/dev/null 2>&1
[ $? -ne 0 ]; resultado "Conexión sin TLS al puerto 8883 es rechazada" $?

pub nodo-p1 pq/v1/nodo/nodo-p1/salud '{"v":1}'
resultado "Usuario válido con TLS se conecta y publica" $?

echo
echo "2. Permisos por tópico (Tampering, Elevation of privilege)"

llega "nodo-p1 publica su evento y Telegraf lo recibe" si \
    telegraf 'pq/v1/puesto/+/evento' nodo-p1 pq/v1/puesto/p1/evento '{"v":1,"prueba":"evento-ok"}'

llega "El usuario del ESP32 publica el evento de p2 y Telegraf lo recibe" si \
    telegraf 'pq/v1/puesto/p2/evento' nodo-p1 pq/v1/puesto/p2/evento '{"v":1,"prueba":"evento-p2-ok"}'

llega "nodo-p1 NO puede publicar telemetría de otro sensor" no \
    telegraf 'pq/v1/ambiente/+/telemetria' nodo-p1 pq/v1/ambiente/a2/telemetria '{"v":1,"lluvia":true,"prueba":"lluvia-falsa"}'

llega "nodo-a1 NO puede mandar comandos al LED" no \
    nodo-p1 pq/v1/puesto/p1/cmd/led nodo-a1 pq/v1/puesto/p1/cmd/led '{"v":1,"modo":"anomalia","prueba":"cmd-falso"}'

llega "nodo-p1 NO puede publicar alertas" no \
    telegraf 'pq/v1/puesto/+/alerta' nodo-p1 pq/v1/puesto/p1/alerta '{"v":1,"prueba":"alerta-falsa"}'

llega "Telegraf NO puede publicar (solo lectura)" no \
    detector 'pq/v1/puesto/+/evento' telegraf pq/v1/puesto/p1/evento '{"v":1,"prueba":"telegraf-escribe"}'

llega "nodo-p1 NO puede leer los datos del nodo ambiental" no \
    nodo-p1 pq/v1/ambiente/a1/telemetria nodo-a1 pq/v1/ambiente/a1/telemetria '{"v":1,"prueba":"espiar"}'

llega "El detector manda un comando y nodo-p1 lo recibe" si \
    nodo-p1 pq/v1/puesto/p1/cmd/led detector pq/v1/puesto/p1/cmd/led '{"v":1,"modo":"normal","prueba":"cmd-ok"}'

llega "nodo-a1 publica ambiente y el detector lo recibe" si \
    detector 'pq/v1/ambiente/+/telemetria' nodo-a1 pq/v1/ambiente/a1/telemetria '{"v":1,"prueba":"ambiente-ok"}'

echo
echo "3. Comportamiento MQTT del contrato"

# Retain: el ESP32 que se conecta tarde recibe el último comando.
pub detector pq/v1/puesto/p1/cmd/led '{"v":1,"modo":"normal","prueba":"retenido"}' -r
mosquitto_sub -h "$HOST" -p "$PORT" --cafile "$CA" -u nodo-p1 -P "$(clave nodo-p1)" \
    -i "prueba-ret-$$" -t pq/v1/puesto/p1/cmd/led -C 1 -W 4 2>/dev/null | grep -q retenido
resultado "Mensaje retenido en cmd/led llega a quien se conecta después" $?
# Limpia el retenido de la prueba (mensaje vacío con retain lo borra).
mosquitto_pub -h "$HOST" -p "$PORT" --cafile "$CA" -u detector -P "$(clave detector)" \
    -i "prueba-limpia-$$" -q 1 -t pq/v1/puesto/p1/cmd/led -r -n >/dev/null 2>&1

# Last Will: si el nodo se cae sin despedirse, el broker publica offline (CU5).
out="$TMP/will"
mosquitto_sub -h "$HOST" -p "$PORT" --cafile "$CA" -u telegraf -P "$(clave telegraf)" \
    -i "prueba-will-obs-$$" -t pq/v1/nodo/nodo-p1/presencia -C 1 -W 8 -R >"$out" 2>/dev/null &
obs=$!
sleep 1
mosquitto_sub -h "$HOST" -p "$PORT" --cafile "$CA" -u nodo-p1 -P "$(clave nodo-p1)" \
    -i "prueba-will-$$" -t pq/v1/puesto/p1/cmd/led -k 5 \
    --will-topic pq/v1/nodo/nodo-p1/presencia --will-qos 1 \
    --will-payload '{"v":1,"nodo_id":"nodo-p1","tipo_nodo":"puesto","online":false,"prueba":"will"}' \
    >/dev/null 2>&1 &
victima=$!
sleep 2
kill -9 "$victima" 2>/dev/null
wait "$obs" 2>/dev/null
grep -q '"online":false' "$out"
resultado "Last Will publica online=false cuando un nodo se cae" $?

# Tamaño máximo: un mensaje de 3000 bytes no pasa (Denial of service).
grande=$(head -c 3000 /dev/zero | tr '\0' 'x')
llega "Mensaje de 3000 bytes es rechazado (límite 2048)" no \
    telegraf 'pq/v1/nodo/+/salud' nodo-p1 pq/v1/nodo/nodo-p1/salud "$grande"

rm -rf "$TMP"
echo
echo "Resultado: $OK de $N pruebas pasaron, $FALLAS fallaron."
[ "$FALLAS" -eq 0 ]
