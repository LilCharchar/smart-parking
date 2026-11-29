import sqlite3

from fastapi.testclient import TestClient

import parqueadero_api as api


def test_puestos_y_sesiones(tmp_path, monkeypatch):
    db_path = tmp_path / "ingesta.sqlite3"
    tiempo = 1_800_000_000_000_000_000
    with sqlite3.connect(db_path) as db:
        db.executescript("""
            CREATE TABLE estado_puestos(puesto TEXT, estado TEXT, tiempo INTEGER);
            CREATE TABLE sesiones(id INTEGER, puesto TEXT, contexto TEXT, inicio INTEGER,
                                  fin INTEGER, duracion REAL, completa INTEGER);
        """)
        db.execute("INSERT INTO estado_puestos VALUES ('p1', 'ocupado', ?)", (tiempo,))
        db.executemany("INSERT INTO sesiones VALUES (?,?,?,?,?,?,?)", [
            (1, "p1", "seco", tiempo, tiempo + 5_000_000_000, 5., 1),
            (2, "p2", "lluvia", tiempo, tiempo + 2_000_000_000, 2., 0),
        ])
    monkeypatch.setattr(api, "DB", db_path.as_uri() + "?mode=ro")
    client = TestClient(api.app)
    assert [(p["puesto_id"], p["estado"]) for p in client.get("/api/puestos").json()] == [
        ("p1", "ocupado"), ("p2", "desconocido")
    ]
    datos = client.get("/api/sesiones?puesto_id=p2&limite=1").json()
    assert len(datos) == 1
    assert datos[0]["puesto_id"] == "p2"
    assert datos[0]["duracion_s"] == 2
    assert datos[0]["completa"] is False


def test_filtros_invalidos_y_errores_de_lectura(monkeypatch):
    client = TestClient(api.app)
    assert client.get("/api/sesiones?puesto_id=p9").status_code == 422
    assert client.get("/api/alertas?limite=201").status_code == 422
    assert client.get("/api/alertas?horas=0").status_code == 422

    def error(*_):
        raise OSError("credencial-interna")

    monkeypatch.setattr(api, "consulta_alertas", error)
    respuesta = client.get("/api/alertas")
    assert respuesta.status_code == 503
    assert "credencial-interna" not in respuesta.text


def test_websocket_envia_estado_inicial_y_un_cambio_de_sqlite(tmp_path, monkeypatch):
    db_path = tmp_path / "ingesta.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE estado_puestos(puesto TEXT, estado TEXT, tiempo INTEGER)")
        db.execute("CREATE TABLE clima(id INTEGER, contexto TEXT, observado_ns INTEGER)")
        db.executemany("INSERT INTO estado_puestos VALUES (?, 'libre', 1)", [("p1",), ("p2",)])
    monkeypatch.setattr(api, "DB", db_path.as_uri() + "?mode=ro")

    with TestClient(api.app).websocket_connect(
        "/ws/puestos", headers={"origin": "http://localhost:5173"}
    ) as ws:
        inicial = ws.receive_json()
        assert inicial["tipo"] == "puestos"
        assert inicial["clima"]["lluvia"] is None
        assert [puesto["estado"] for puesto in inicial["puestos"]] == ["libre", "libre"]

        with sqlite3.connect(db_path) as db:
            db.execute("UPDATE estado_puestos SET estado='ocupado', tiempo=2 WHERE puesto='p1'")
            db.execute("INSERT INTO clima VALUES (1, 'lluvia', ?)", (api.time.time_ns(),))
        actualizado = ws.receive_json()
        assert actualizado["clima"]["lluvia"] is True
        assert [puesto["estado"] for puesto in actualizado["puestos"]] == ["ocupado", "libre"]


def test_websocket_rechaza_origen_remoto():
    import pytest
    from fastapi import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect) as error:
        with TestClient(api.app).websocket_connect(
            "/ws/puestos", headers={"origin": "https://example.com"}
        ):
            pytest.fail("Se aceptó un origen remoto")
    assert error.value.code == 1008
