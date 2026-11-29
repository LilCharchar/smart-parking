from deteccion import Detector, Reglas, SEGUNDO
from ingesta import Cola
from test_ingesta import evento

INICIO = 1_800_000_000 * SEGUNDO


def preparar(tmp_path, reglas=Reglas()):
    detector = Detector(reglas)
    return Cola(str(tmp_path / "ingesta.sqlite3"), detector)


def enviar(cola, seq, estado, segundo, **cambios):
    cola.guardar(evento(seq=seq, estado=estado, reloj_sync=False, **cambios),
                 False, INICIO + round(segundo * SEGUNDO))


def puntos(cola, medida):
    with cola.conexion() as db:
        return [fila[0] for fila in db.execute(
            "SELECT punto FROM puntos_deteccion WHERE punto LIKE ? ORDER BY id", (medida + "%",)
        )]


def test_prolongada_se_emite_una_vez_mientras_sigue_ocupado(tmp_path):
    cola = preparar(tmp_path)
    enviar(cola, 1, "libre", 0, inicial=True)
    enviar(cola, 2, "ocupado", 1)
    cola.revisar(INICIO + 20 * SEGUNDO)
    assert not puntos(cola, "puesto_alerta")
    cola.revisar(INICIO + 21 * SEGUNDO)
    cola.revisar(INICIO + 30 * SEGUNDO)
    enviar(cola, 3, "libre", 31)
    alertas = puntos(cola, "puesto_alerta")
    assert len(alertas) == 1 and "motivo=ocupacion_prolongada" in alertas[0]
    assert "duracion_s=30.0" in puntos(cola, "puesto_sesion")[0]


def test_sesiones_cortas_se_guardan_y_la_rafaga_es_la_unica_alerta(tmp_path):
    cola = preparar(tmp_path)
    enviar(cola, 1, "libre", 0, inicial=True)
    for seq, estado in enumerate(["ocupado", "libre"] * 2, 2):
        enviar(cola, seq, estado, seq)
    assert not puntos(cola, "puesto_alerta")
    enviar(cola, 6, "ocupado", 6)
    assert not puntos(cola, "puesto_alerta")
    enviar(cola, 7, "libre", 7)
    alertas = puntos(cola, "puesto_alerta")
    assert len(alertas) == 1 and "motivo=rafaga" in alertas[0]
    assert len(puntos(cola, "puesto_sesion")) == 3
    assert all("duracion_s=1.0" in punto for punto in puntos(cola, "puesto_sesion"))


def test_lluvia_y_sesion_incompleta_por_desconexion(tmp_path):
    cola = preparar(tmp_path)
    cola.clima(True, INICIO)
    enviar(cola, 1, "libre", 0)
    enviar(cola, 2, "ocupado", 1)
    cola.revisar(INICIO + 25 * SEGUNDO)
    assert not puntos(cola, "puesto_alerta")
    cola.offline("nodo-p1-p2", INICIO + 30 * SEGUNDO)
    cola.revisar(INICIO + 40 * SEGUNDO)
    assert not puntos(cola, "puesto_alerta")
    assert "contexto=lluvia" in puntos(cola, "puesto_sesion")[0]
    assert "completa=false" in puntos(cola, "puesto_sesion")[0]


def test_iqr_separa_puesto_y_contexto(tmp_path):
    cola = preparar(tmp_path, Reglas(minimo=4, modo="iqr"))
    with cola.conexion() as db:
        db.executemany(
            "INSERT INTO sesiones(puesto,contexto,inicio,fin,duracion,completa) VALUES (?,?,?,?,?,?)",
            [("p1", "seco", 0, 1, d, 1) for d in [10, 12, 14, 16]],
        )
        assert cola.detector.umbral_prolongada(db, "p1", "seco") == (19, "iqr")
        assert cola.detector.umbral_prolongada(db, "p2", "seco") == (20, "fijo")
        assert cola.detector.umbral_prolongada(db, "p1", "lluvia") == (35, "fijo")


def test_ausencia_de_secuencia_no_genera_duracion_valida(tmp_path):
    cola = preparar(tmp_path)
    enviar(cola, 1, "libre", 0)
    enviar(cola, 2, "ocupado", 1)
    enviar(cola, 4, "libre", 2)
    enviar(cola, 3, "ocupado", 1.5)
    assert not puntos(cola, "puesto_alerta")
    assert len(puntos(cola, "puesto_sesion")) == 1
    assert "completa=false" in puntos(cola, "puesto_sesion")[0]


def test_iqr_cero_restaura_el_umbral_fijo(tmp_path):
    cola = preparar(tmp_path, Reglas(minimo=4, modo="iqr"))
    with cola.conexion() as db:
        db.executemany(
            "INSERT INTO sesiones(puesto,contexto,inicio,fin,duracion,completa) VALUES (?,?,?,?,?,?)",
            [("p1", "seco", 0, 1, d, 1) for d in [2, 2, 2, 2]],
        )
        assert cola.detector.umbral_prolongada(db, "p1", "seco") == (20, "fijo")
    enviar(cola, 1, "libre", 0, inicial=True)
    enviar(cola, 2, "ocupado", 1)
    enviar(cola, 3, "libre", 2)
    assert not puntos(cola, "puesto_alerta")
    assert cola.revisar(INICIO + 2 * SEGUNDO) == {}


def test_led_independiente_y_limpieza_al_salir(tmp_path):
    cola = preparar(tmp_path)
    enviar(cola, 1, "libre", 0, inicial=True)
    enviar(cola, 2, "ocupado", 1)
    enviar(cola, 1, "libre", 0, inicial=True, puesto_id="p2")
    assert cola.revisar(INICIO + 21 * SEGUNDO) == {"p1": ("ocupacion_prolongada", None)}
    enviar(cola, 3, "libre", 22)
    assert cola.revisar(INICIO + 22 * SEGUNDO) == {}


def test_led_rafaga_expira_y_se_limpia_al_desconectar(tmp_path):
    cola = preparar(tmp_path)
    enviar(cola, 1, "libre", 0, inicial=True, puesto_id="p2")
    for sec, base in [(1, 2), (17, 8)]:
        for indice, estado in enumerate(["ocupado", "libre"] * 3):
            enviar(cola, base + indice, estado, sec + indice, puesto_id="p2")
        assert cola.revisar(INICIO + (sec + 5) * SEGUNDO) == {
            "p2": ("rafaga", INICIO + (sec + 14) * SEGUNDO)
        }
        if sec == 1:
            assert cola.revisar(INICIO + 14 * SEGUNDO)
            assert cola.revisar(INICIO + 15 * SEGUNDO) == {}
    cola.offline("nodo-p1-p2", INICIO + 23 * SEGUNDO)
    assert cola.revisar(INICIO + 23 * SEGUNDO) == {}


def test_demo_mantiene_umbral_fijo_aunque_haya_historial(tmp_path):
    cola = preparar(tmp_path, Reglas(minimo=4))
    with cola.conexion() as db:
        db.executemany(
            "INSERT INTO sesiones(puesto,contexto,inicio,fin,duracion,completa) VALUES (?,?,?,?,?,?)",
            [("p1", "seco", 0, 1, d, 1) for d in [0.8, 1.0, 1.1, 1.2]],
        )
    enviar(cola, 1, "libre", 0, inicial=True)
    enviar(cola, 2, "ocupado", 1)
    assert cola.revisar(INICIO + 3 * SEGUNDO) == {}
    assert cola.revisar(INICIO + 20 * SEGUNDO) == {}
    assert cola.revisar(INICIO + 21 * SEGUNDO) == {"p1": ("ocupacion_prolongada", None)}



def test_lluvia_reciente_y_retenido_anterior(tmp_path):
    cola = preparar(tmp_path)
    cola.clima(True, INICIO)
    cola.clima(False, INICIO - SEGUNDO)
    enviar(cola, 1, "libre", 0, puesto_id="p1", inicial=True)
    enviar(cola, 2, "ocupado", 1, puesto_id="p1")
    enviar(cola, 1, "libre", 46, puesto_id="p2", inicial=True)
    enviar(cola, 2, "ocupado", 47, puesto_id="p2")
    with cola.conexion() as db:
        filas = db.execute("SELECT puesto, contexto, maximo FROM estado_puestos ORDER BY puesto")
        assert [tuple(fila) for fila in filas] == [("p1", "lluvia", 35), ("p2", "seco", 20)]
