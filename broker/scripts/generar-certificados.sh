#!/bin/sh
# -----------------------------------------------------------------------------
# Genera la CA propia del proyecto y el certificado del broker.
#
#   Uso normal:              sh generar-certificados.sh
#   Solo renovar servidor:   sh generar-certificados.sh --solo-servidor
#     (por ejemplo, cuando cambia la IP del portátil; la CA no cambia y los
#      ESP32 no necesitan reprogramarse)
#
# Variables (vienen del archivo .env):
#   BROKER_IP     IP del portátil en la red WiFi del laboratorio (obligatoria)
#   BROKER_HOST   nombre del portátil en la red (opcional)
# -----------------------------------------------------------------------------
set -eu

command -v openssl >/dev/null 2>&1 || apk add --no-cache openssl >/dev/null

OUT=${OUT_DIR:-/secrets}
BROKER_IP=${BROKER_IP:?"Define BROKER_IP en el archivo .env (ej. 192.168.1.50)"}
BROKER_HOST=${BROKER_HOST:-pq-broker}
CA_DIAS=3650
SERVIDOR_DIAS=825

mkdir -p "$OUT"
cd "$OUT"
umask 077

if [ "${1:-}" != "--solo-servidor" ]; then
    if [ -f ca.key ]; then
        echo "La CA ya existe; no se regenera (borra secrets/ca.* si de verdad quieres otra)."
    else
        echo "Creando CA del proyecto..."
        openssl genrsa -out ca.key 2048 2>/dev/null
        openssl req -x509 -new -key ca.key -sha256 -days "$CA_DIAS" \
            -subj "/C=CO/O=USC IoT Parqueadero/CN=PQ Root CA" \
            -addext "basicConstraints=critical,CA:TRUE" \
            -addext "keyUsage=critical,keyCertSign,cRLSign" \
            -out ca.crt
    fi
fi

[ -f ca.key ] || { echo "ERROR: no hay CA. Ejecuta sin --solo-servidor." >&2; exit 1; }

echo "Creando certificado del broker para IP=$BROKER_IP y host=$BROKER_HOST ..."
cat > server.ext <<EOF
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:$BROKER_HOST,DNS:$BROKER_IP,DNS:localhost,DNS:mosquitto,IP:$BROKER_IP,IP:127.0.0.1
EOF

openssl genrsa -out server.key 2048 2>/dev/null
# El ESP32 (mbedTLS) valida contra el CN cuando se conecta por IP, aunque el
# certificado tenga la IP en subjectAltName. Por eso el CN es la IP y los
# nombres DNS quedan cubiertos por el SAN.
openssl req -new -key server.key -subj "/C=CO/O=USC IoT Parqueadero/CN=$BROKER_IP" -out server.csr
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
    -days "$SERVIDOR_DIAS" -sha256 -extfile server.ext -out server.crt 2>/dev/null
rm -f server.csr server.ext

openssl verify -CAfile ca.crt server.crt
chmod 644 ca.crt server.crt
chmod 600 ca.key server.key

echo
echo "Listo. Archivos en secrets/:"
echo "  ca.crt      -> se copia al firmware de los ESP32, al detector y a Telegraf"
echo "  ca.key      -> NUNCA sale del portátil ni se sube a Git"
echo "  server.crt  -> lo usa el broker"
echo "  server.key  -> lo usa el broker; NUNCA se sube a Git"
openssl x509 -in server.crt -noout -ext subjectAltName
