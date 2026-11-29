import sqlite3

import pytest
from pydantic import ValidationError

from ingesta import Cola, Evento


def evento(**cambios):
    datos = dict(v=1, nodo_id="nodo-p1-p2", puesto_id="p1", boot_id="123456789abcdef0",
                 seq=2, ts=1_800_000_000_000, reloj_sync=True, reloj_sync_evento=True,
                 estado="ocupado", inicial=False)
    return Evento.model_validate(datos | cambios)


def test_deduplicacion_durable_y_timestamps(tmp_path):
    ruta = str(tmp_path / "ingesta.sqlite3")
    cola = Cola(ruta)
    recibido = 1_800_000_001_000_000_000
    assert cola.guardar(evento(), True, recibido)
    assert cola.guardar(evento(puesto_id="p2"), False, recibido)
    assert cola.guardar(evento(seq=1), False, recibido)
    id_evento, punto = cola.pendiente()
    assert "retenido=true" in punto
    assert punto.endswith(" 1800000000000000000")

    cola = Cola(ruta)
    assert cola.pendiente() == (id_evento, punto)
    cola.confirmar(id_evento)
    assert not cola.guardar(evento(), False, recibido)
    with sqlite3.connect(ruta) as db:
        tiempos = db.execute("SELECT tiempo_ns FROM eventos ORDER BY id").fetchall()
    assert tiempos == [(1_800_000_000_000_000_000 + i,) for i in range(3)]


@pytest.mark.parametrize("cambios", [{"reloj_sync": False}, {"ts": 10}, {"ts": 1_900_000_000_000}])
def test_reloj_no_utilizable(tmp_path, cambios):
    cola = Cola(str(tmp_path / "ingesta.sqlite3"))
    recibido = 1_800_000_001_000_000_000
    cola.guardar(evento(**cambios), False, recibido)
    _, punto = cola.pendiente()
    assert "tiempo_del_esp32=false" in punto
    assert punto.endswith(f" {recibido}")


def test_rechaza_secuencia_de_tipo_incorrecto():
    with pytest.raises(ValidationError):
        evento(seq="2")
