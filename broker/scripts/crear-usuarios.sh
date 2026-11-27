#!/bin/sh
# -----------------------------------------------------------------------------
# Crea el archivo de contraseñas de Mosquitto con una clave aleatoria por usuario.
#
#   Uso normal:   sh crear-usuarios.sh            (conserva claves existentes)
#   Regenerar:    sh crear-usuarios.sh --forzar   (claves nuevas para todos)
#
# Resultado en secrets/:
#   passwd            claves con hash, lo lee el broker
#   credenciales.txt  claves en texto plano para repartir al equipo;
#                     NUNCA se sube a Git ni se pega en el código
# -----------------------------------------------------------------------------
set -eu

OUT=${OUT_DIR:-/secrets}
USUARIOS="nodo-p1 nodo-a1 detector telegraf monitor"
CRED="$OUT/credenciales.txt"
PASSWD="$OUT/passwd"

mkdir -p "$OUT"
umask 077

clave() {
    # 24 caracteres alfanuméricos (~143 bits)
    tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24
}

if [ -f "$CRED" ] && [ "${1:-}" != "--forzar" ]; then
    echo "Ya existen credenciales; se reconstruye passwd con las mismas claves."
else
    echo "# Credenciales MQTT · Parqueadero inteligente · $(date -u +%Y-%m-%dT%H:%MZ)" > "$CRED"
    echo "# CONFIDENCIAL. No subir a Git. Formato: usuario=clave" >> "$CRED"
    for u in $USUARIOS; do
        echo "$u=$(clave)" >> "$CRED"
    done
fi

rm -f "$PASSWD"
touch "$PASSWD"
grep -v '^#' "$CRED" | while IFS='=' read -r usuario pass; do
    [ -n "$usuario" ] || continue
    mosquitto_passwd -b "$PASSWD" "$usuario" "$pass"
done
# Clave del usuario "monitor" aparte: es lo único que el healthcheck del
# contenedor necesita, así credenciales.txt no se monta en el broker.
grep '^monitor=' "$CRED" | cut -d= -f2- > "$OUT/monitor.txt"
chmod 600 "$PASSWD" "$CRED" "$OUT/monitor.txt"

echo "Usuarios creados: $USUARIOS"
echo "Reinicia el broker para aplicarlos: docker compose restart mosquitto"
