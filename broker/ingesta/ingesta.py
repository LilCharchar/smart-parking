import contextlib
import json
import logging
import os
import signal
import sqlite3
import threading
import time
from pathlib import Path
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from paho.mqtt import client as mqtt
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from deteccion import Detector, Reglas

LOG = logging.getLogger("ingesta")
TOPIC = "pq/v1/puesto/+/evento"
TOPIC_CLIMA = "pq/v1/ambiente/a1/telemetria"
TOPIC_PRESENCIA = "pq/v1/nodo/+/presencia"
MIN_EPOCH_MS = 1_577_836_800_000  # 2020-01-01 UTC
FUTURE_TOLERANCE_MS = 300_000


class Evento(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    v: Literal[1]
    nodo_id: Literal["nodo-p1-p2", "nodo-p1"]
    puesto_id: Literal["p1", "p2"]
    boot_id: Annotated[str, Field(pattern=r"^[0-9a-fA-F]{16}$")]
    seq: Annotated[int, Field(ge=0, le=2**32 - 1)]
    ts: Annotated[int, Field(ge=0, le=2**63 - 1)]
    reloj_sync: bool
    reloj_sync_evento: bool
    estado: Literal["libre", "ocupado", "falla", "desconocido"]
    inicial: bool
    distancia_cm: Annotated[float, Field(gt=0)] | None = None


class Clima(BaseModel):
    model_config = ConfigDict(strict=True)
    lluvia: bool
    ts: Annotated[int, Field(ge=0, le=2**63 - 1)] | None = None
    reloj_sync: bool = False


class Presencia(BaseModel):
    model_config = ConfigDict(strict=True)
    nodo_id: str
    online: bool


class Cola:
    def __init__(self, path: str, detector: Detector | None = None, modo_mqtt: str = "seguro"):
        self.path = path
        self.detector = detector
        self.modo_mqtt = modo_mqtt
        with self.conexion() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS eventos (
                    id INTEGER PRIMARY KEY,
                    nodo TEXT NOT NULL, puesto TEXT NOT NULL,
                    arranque TEXT NOT NULL, secuencia INTEGER NOT NULL,
                    tiempo_ns INTEGER NOT NULL UNIQUE,
                    punto TEXT NOT NULL,
                    enviado INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(nodo, puesto, arranque, secuencia)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS pendientes ON eventos(id) WHERE enviado = 0")
            if self.detector:
                self.detector.iniciar(db)

    @contextlib.contextmanager
    def conexion(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def guardar(self, evento: Evento, retenido: bool, recibido_ns: int) -> bool:
        recibido_ms = recibido_ns // 1_000_000
        usar_reloj = evento.reloj_sync and (
            MIN_EPOCH_MS <= evento.ts <= recibido_ms + FUTURE_TOLERANCE_MS
        )
        tiempo_ns = evento.ts * 1_000_000 if usar_reloj else recibido_ns
        identidad = (evento.nodo_id, evento.puesto_id, evento.boot_id.lower(), evento.seq)
        with self.conexion() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM eventos WHERE nodo=? AND puesto=? AND arranque=? AND secuencia=?",
                identidad,
            ).fetchone():
                return False
            while db.execute("SELECT 1 FROM eventos WHERE tiempo_ns=?", (tiempo_ns,)).fetchone():
                tiempo_ns += 1

            tags = f"puesto_id={evento.puesto_id},nodo_id={evento.nodo_id},modo={self.modo_mqtt}"
            campos = [
                f'estado="{evento.estado}"',
                f'boot_id="{identidad[2]}"',
                f"seq={evento.seq}i",
                f"ts_original_ms={evento.ts}i",
                f"recibido_ns={recibido_ns}i",
                f"reloj_sync={str(evento.reloj_sync).lower()}",
                f"reloj_sync_evento={str(evento.reloj_sync_evento).lower()}",
                f"inicial={str(evento.inicial).lower()}",
                f"retenido={str(retenido).lower()}",
                f"tiempo_del_esp32={str(usar_reloj).lower()}",
            ]
            if evento.distancia_cm is not None:
                campos.append(f"distancia_cm={evento.distancia_cm}")
            punto = f"puesto_evento,{tags} {','.join(campos)} {tiempo_ns}"
            db.execute(
                """INSERT INTO eventos(nodo,puesto,arranque,secuencia,tiempo_ns,punto)
                   VALUES(?,?,?,?,?,?)""",
                (*identidad, tiempo_ns, punto),
            )
            if self.detector and not retenido:
                tiempo_evento = min(evento.ts * 1_000_000, recibido_ns) if usar_reloj else recibido_ns
                self.detector.evento(db, evento, tiempo_evento)
        return True

    def clima(self, lluvia: bool, tiempo: int):
        with self.conexion() as db:
            self.detector.contexto(db, lluvia, tiempo)

    def offline(self, nodo: str, tiempo: int):
        with self.conexion() as db:
            db.execute("BEGIN IMMEDIATE")
            self.detector.offline(db, nodo, tiempo)

    def revisar(self, tiempo: int) -> dict[str, tuple[str, int | None]]:
        with self.conexion() as db:
            db.execute("BEGIN IMMEDIATE")
            self.detector.revisar(db, tiempo)
            return self.detector.estado_led(db, tiempo)

    def pendiente_deteccion(self):
        with self.conexion() as db:
            return db.execute("SELECT id,punto FROM puntos_deteccion ORDER BY id LIMIT 1").fetchone()

    def confirmar_deteccion(self, id_evento: int):
        with self.conexion() as db:
            db.execute("DELETE FROM puntos_deteccion WHERE id=?", (id_evento,))

    def pendiente(self):
        with self.conexion() as db:
            fila = db.execute("SELECT id,punto FROM eventos WHERE enviado=0 ORDER BY id LIMIT 1").fetchone()
            return tuple(fila) if fila else None

    def confirmar(self, id_evento: int):
        with self.conexion() as db:
            db.execute("UPDATE eventos SET enviado=1 WHERE id=?", (id_evento,))


def escribir(url: str, token: str, punto: str):
    solicitud = Request(
        url, data=punto.encode(), method="POST",
        headers={"Authorization": f"Token {token}", "Content-Type": "text/plain"},
    )
    with urlopen(solicitud, timeout=5):
        pass


def sincronizar_led(cliente, motivos, publicados):
    for puesto in ("p1", "p2"):
        aviso = motivos.get(puesto, ("sin_alerta", None))
        if publicados.get(puesto) == aviso:
            continue
        motivo, _vence = aviso
        modo = "normal" if motivo == "sin_alerta" else "anomalia"
        payload = json.dumps({"v": 1, "modo": modo, "motivo": motivo,
                              "ts": time.time_ns() // 1_000_000})
        envio = cliente.publish(f"pq/v1/puesto/{puesto}/cmd/led", payload,
                                qos=1, retain=(modo == "normal"))
        if envio.rc == mqtt.MQTT_ERR_SUCCESS:
            # Paho reenvía publicaciones QoS 1 si se interrumpe la conexión.
            publicados[puesto] = aviso
            LOG.info("LED %s -> %s (%s)", puesto, modo, motivo)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    modo_mqtt = os.environ.get("MQTT_MODO", "seguro")
    if modo_mqtt not in {"seguro", "inseguro"}:
        raise RuntimeError("MQTT_MODO inválido")
    seguro = modo_mqtt == "seguro"
    cola = Cola("/datos/ingesta.sqlite3", Detector(Reglas.entorno(), modo_mqtt), modo_mqtt)
    token = Path("/run/secrets/influx-token").read_text().strip()
    if not token:
        raise RuntimeError("Falta la credencial de InfluxDB")
    parametros = urlencode({
        "org": os.environ["INFLUXDB_ORG"],
        "bucket": os.environ["INFLUXDB_BUCKET"],
        "precision": "ns",
    })
    url = f"http://influxdb:8086/api/v2/write?{parametros}"
    detener = threading.Event()
    fallo_sqlite = threading.Event()
    conectado = threading.Event()
    refrescar_led = threading.Event()

    def conectar(cliente, _datos, _flags, motivo, _propiedades):
        if motivo.is_failure:
            LOG.error("Conexión MQTT rechazada: %s", motivo)
            return
        cliente.subscribe([(TOPIC, 1), (TOPIC_CLIMA, 1), (TOPIC_PRESENCIA, 1)])
        refrescar_led.set()
        conectado.set()

    def desconectar(_cliente, _datos, _flags, _motivo, _propiedades):
        conectado.clear()

    def suscribir(_cliente, _datos, _mid, motivos, _propiedades):
        if any(motivo.is_failure for motivo in motivos):
            LOG.error("Suscripción MQTT rechazada: %s", motivos)
        else:
            LOG.info("Suscrito a %s", TOPIC)

    def recibir(cliente, _datos, mensaje):
        try:
            tiempo = time.time_ns()
            if mensaje.topic == TOPIC_CLIMA:
                clima = Clima.model_validate_json(mensaje.payload)
                if not mensaje.retain:
                    cola.clima(clima.lluvia, tiempo)
                elif clima.reloj_sync and clima.ts is not None and MIN_EPOCH_MS <= clima.ts <= tiempo // 1_000_000:
                    cola.clima(clima.lluvia, clima.ts * 1_000_000)
            elif mensaje.topic.endswith("/presencia"):
                presencia = Presencia.model_validate_json(mensaje.payload)
                if mensaje.topic != f"pq/v1/nodo/{presencia.nodo_id}/presencia":
                    raise ValueError("El nodo del tópico difiere del mensaje")
                if presencia.nodo_id in {"nodo-p1-p2", "nodo-p1"}:
                    if presencia.online:
                        refrescar_led.set()
                    else:
                        cola.offline(presencia.nodo_id, tiempo)
            else:
                evento = Evento.model_validate_json(mensaje.payload)
                if mensaje.topic != f"pq/v1/puesto/{evento.puesto_id}/evento":
                    raise ValueError("El puesto del tópico difiere del mensaje")
                guardado = cola.guardar(evento, mensaje.retain, tiempo)
                LOG.info("%s %s seq=%d %s", "En cola" if guardado else "Duplicado",
                         evento.puesto_id, evento.seq, evento.estado)
        except (ValidationError, ValueError):
            LOG.warning("Evento MQTT inválido en %s", mensaje.topic)
        except sqlite3.Error:
            LOG.exception("Fallo al guardar el evento MQTT")
            fallo_sqlite.set()
            detener.set()
            return
        if mensaje.qos:
            cliente.ack(mensaje.mid, mensaje.qos)

    cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pq-ingesta",
                          clean_session=False, manual_ack=True)
    if seguro:
        clave = Path("/run/secrets/mqtt-password").read_text().strip()
        if not clave:
            raise RuntimeError("Falta la credencial MQTT del detector")
        cliente.tls_set(ca_certs="/run/secrets/mqtt-ca")
        cliente.username_pw_set("detector", clave)
    cliente.on_connect = conectar
    cliente.on_disconnect = desconectar
    cliente.on_subscribe = suscribir
    cliente.on_message = recibir
    cliente.connect_async("mosquitto", port=8883 if seguro else 1883, keepalive=30)
    LOG.info("Modo MQTT: %s", modo_mqtt)
    signal.signal(signal.SIGTERM, lambda *_: detener.set())
    signal.signal(signal.SIGINT, lambda *_: detener.set())
    def controlar_led():
        publicados = {}
        try:
            while not detener.is_set():
                if conectado.is_set():
                    if refrescar_led.is_set():
                        refrescar_led.clear()
                        publicados.clear()
                    sincronizar_led(cliente, cola.revisar(time.time_ns()), publicados)
                detener.wait(0.25)
        except sqlite3.Error:
            LOG.exception("Fallo al actualizar las alertas y los LED")
            fallo_sqlite.set()
            detener.set()

    cliente.loop_start()
    control = threading.Thread(target=controlar_led)
    control.start()
    try:
        reintento = 0.
        while not detener.is_set():
            ahora = time.monotonic()
            if ahora < reintento:
                detener.wait(0.25)
                continue
            fila = cola.pendiente_deteccion()
            confirmar = cola.confirmar_deteccion if fila else cola.confirmar
            if fila is None:
                fila = cola.pendiente()
            if fila is None:
                detener.wait(0.5)
                continue
            id_evento, punto = fila
            try:
                escribir(url, token, punto)
            except HTTPError as error:
                LOG.warning("InfluxDB respondió HTTP %d. Se reintentará el envío", error.code)
                error.close()
                reintento = time.monotonic() + 5
            except (OSError, URLError):
                LOG.warning("InfluxDB no disponible. Se reintentará el envío")
                reintento = time.monotonic() + 5
            else:
                confirmar(id_evento)
                LOG.info("Punto de %s %d guardado en InfluxDB",
                         "evento" if confirmar == cola.confirmar else "detección", id_evento)
    finally:
        detener.set()
        control.join()
        cliente.disconnect()
        cliente.loop_stop()
    if fallo_sqlite.is_set():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
