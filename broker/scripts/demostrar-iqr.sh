#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. ./scripts/compose-modo.sh

proyecto=$(docker ps --filter 'name=^/pq-mosquitto$' --format '{{.Label "com.docker.compose.project"}}')
case "$proyecto" in
    parqueadero) modo=seguro ;;
    parqueadero-inseguro) modo=inseguro ;;
    *) echo 'Arranca el parqueadero antes de ejecutar la prueba IQR.' >&2; exit 1 ;;
esac

compose_modo "$modo" exec -T ingesta python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from deteccion import Detector, Reglas, SEGUNDO
from ingesta import Cola, Evento


def probar(contexto, duraciones):
    with TemporaryDirectory(prefix="pq-iqr-") as carpeta:
        reglas = Reglas(modo="iqr")
        detector = Detector(reglas)
        cola = Cola(str(Path(carpeta) / "prueba.sqlite3"), detector)
        base = 1_800_000_000 * SEGUNDO
        with cola.conexion() as db:
            db.executemany("""
                INSERT INTO sesiones(puesto,contexto,inicio,fin,duracion,completa)
                VALUES ('p1',?,?,?,?,1)
            """, (
                (contexto, base + i * 60 * SEGUNDO, base + (i * 60 + duracion) * SEGUNDO, duracion)
                for i, duracion in enumerate(duraciones)
            ))
            umbral, metodo = detector.umbral_prolongada(db, "p1", contexto)
            assert detector.umbral_prolongada(db, "p2", contexto)[1] == "fijo"

        q1, q3 = np.percentile(duraciones, [25, 75])
        assert metodo == "iqr" and umbral == q3 + reglas.factor * (q3 - q1)
        print(f"P1 · {contexto}: Q1={q1:g} s, Q3={q3:g} s, IQR={q3-q1:g} s, límite={umbral:g} s")

        inicio = base + 2000 * SEGUNDO
        cola.clima(contexto == "lluvia", inicio - SEGUNDO)
        for seq, estado, instante in [(1, "libre", inicio - SEGUNDO), (2, "ocupado", inicio)]:
            evento = Evento(v=1, nodo_id="nodo-p1-p2", puesto_id="p1",
                            boot_id="c0123456789abcde", seq=seq, ts=0, reloj_sync=False,
                            reloj_sync_evento=False, estado=estado, inicial=seq == 1)
            assert cola.guardar(evento, False, instante)

        revisiones = sorted({25, int(umbral)})
        for segundos in revisiones:
            led = cola.revisar(inicio + segundos * SEGUNDO)
            alerta = "p1" in led
            assert alerta == (segundos >= umbral)
            print(f"  Sigue ocupado a los {segundos} s: {'ALERTA' if alerta else 'sin alerta'}")

        with cola.conexion() as db:
            punto = db.execute("SELECT punto FROM puntos_deteccion").fetchone()[0]
        assert "motivo=ocupacion_prolongada" in punto and 'metodo="iqr"' in punto
        print(f"  Registro generado por el detector: {metodo}, umbral={umbral:g} s")
        print()


print("Ensayo IQR con 20 sesiones sintéticas completas por condición (cada valor se repite 4 veces).")
print("La prueba usa SQLite temporal y simula el avance del reloj.")
print("Fórmula: Q3 + 1.5 × (Q3 − Q1).\n")
print("Historial seco (s): 8, 9, 10, 11, 12")
probar("seco", [8, 9, 10, 11, 12] * 4)
print("Historial lluvia (s): 18, 20, 22, 24, 26")
probar("lluvia", [18, 20, 22, 24, 26] * 4)
PY
