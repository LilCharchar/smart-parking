import math
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from ingesta import Evento

SEGUNDO = 1_000_000_000
VIGENCIA_CLIMA_NS = 45 * SEGUNDO
AVISO_LED_NS = 9 * SEGUNDO


@dataclass(frozen=True)
class Reglas:
    seca: float = 20.0
    lluvia: float = 35.0
    cambios: int = 6
    ventana: float = 15.0
    factor: float = 1.5
    historial: int = 100
    minimo: int = 20
    modo: str = "fijo"

    @classmethod
    def entorno(cls):
        valores = cls()
        reglas = cls(**{
            nombre: type(valor)(os.getenv(f"DETECCION_{nombre.upper()}", str(valor)))
            for nombre, valor in vars(valores).items()
        })
        if (
            reglas.modo not in {"fijo", "iqr"}
            or any(not math.isfinite(valor) or valor <= 0
                   for nombre, valor in vars(reglas).items() if nombre != "modo")
            or not 2 <= reglas.minimo <= reglas.historial
            or reglas.cambios < 2
        ):
            raise ValueError("Umbrales de detección inválidos")
        return reglas


class Detector:
    def __init__(self, reglas: Reglas, modo_mqtt: str = "seguro"):
        self.reglas = reglas
        self.modo_mqtt = modo_mqtt

    def iniciar(self, db):
        db.executescript("""
            CREATE TABLE IF NOT EXISTS estado_puestos (
                puesto TEXT PRIMARY KEY,
                nodo TEXT NOT NULL, boot TEXT NOT NULL, seq INTEGER NOT NULL,
                tiempo INTEGER NOT NULL, estado TEXT NOT NULL,
                inicio INTEGER, contexto TEXT,
                maximo REAL, metodo TEXT,
                prolongada INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS sesiones (
                id INTEGER PRIMARY KEY, puesto TEXT NOT NULL, contexto TEXT NOT NULL,
                inicio INTEGER NOT NULL, fin INTEGER NOT NULL, duracion REAL NOT NULL,
                completa INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS sesiones_referencia
                ON sesiones(puesto, contexto, id) WHERE completa=1;
            CREATE TABLE IF NOT EXISTS cambios_puesto (
                puesto TEXT NOT NULL, tiempo INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS aviso_led (
                puesto TEXT PRIMARY KEY, motivo TEXT NOT NULL, vence INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS clima (
                id INTEGER PRIMARY KEY CHECK (id=1), contexto TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS puntos_deteccion (
                id INTEGER PRIMARY KEY AUTOINCREMENT, punto TEXT NOT NULL
            );
        """)

        if not any(columna[1] == "observado_ns" for columna in db.execute("PRAGMA table_info(clima)")):
            db.execute("ALTER TABLE clima ADD COLUMN observado_ns INTEGER")

    def contexto(self, db, lluvia: bool, tiempo: int):
        db.execute("""
            INSERT INTO clima(id,contexto,observado_ns) VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET contexto=excluded.contexto, observado_ns=excluded.observado_ns
            WHERE clima.observado_ns IS NULL OR clima.observado_ns <= excluded.observado_ns
        """, ("lluvia" if lluvia else "seco", tiempo))

    def umbral_prolongada(self, db, puesto: str, contexto: str):
        maximo = self.reglas.lluvia if contexto == "lluvia" else self.reglas.seca
        if self.reglas.modo == "fijo":
            return maximo, "fijo"
        duraciones = db.execute("""
            SELECT duracion FROM sesiones WHERE puesto=? AND contexto=? AND completa=1
            ORDER BY id DESC LIMIT ?
        """, (puesto, contexto, self.reglas.historial)).fetchall()
        if len(duraciones) >= self.reglas.minimo:
            q1, q3 = np.percentile([fila[0] for fila in duraciones], [25, 75])
            margen = (q3 - q1) * self.reglas.factor
            if margen > 0:
                return float(q3 + margen), "iqr"
        return maximo, "fijo"

    def punto(self, db, medida: str, puesto: str, contexto: str, campos: str, tiempo: int):
        db.execute("INSERT INTO puntos_deteccion(punto) VALUES (?)", (
            f"{medida},puesto_id={puesto},contexto={contexto},modo={self.modo_mqtt} {campos} {tiempo}",
        ))

    def alerta(self, db, puesto, contexto, motivo, metodo, inicio, valor, umbral, tiempo):
        self.punto(db, "puesto_alerta", puesto, f"{contexto},motivo={motivo}",
                   f'metodo="{metodo}",inicio_ns={inicio}i,'
                   f'valor={float(valor)},umbral={float(umbral)}', tiempo)

        if motivo == "rafaga":
            db.execute("INSERT OR REPLACE INTO aviso_led VALUES (?,?,?)",
                       (puesto, motivo, tiempo + AVISO_LED_NS))

    def estado_led(self, db, tiempo):
        motivos = {
            puesto: (motivo, vence)
            for puesto, motivo, vence in db.execute(
                "SELECT puesto,motivo,vence FROM aviso_led WHERE motivo='rafaga' AND vence>?", (tiempo,)
            )
        }
        for fila in db.execute("""
            SELECT puesto FROM estado_puestos WHERE estado='ocupado' AND prolongada=1
        """):
            motivos[fila["puesto"]] = ("ocupacion_prolongada", None)
        return motivos

    def cerrar(self, db, previo, tiempo, completa):
        duracion = (tiempo - previo["inicio"]) / SEGUNDO
        puesto, contexto = previo["puesto"], previo["contexto"]
        db.execute(
            "INSERT INTO sesiones(puesto,contexto,inicio,fin,duracion,completa) VALUES (?,?,?,?,?,?)",
            (puesto, contexto, previo["inicio"], tiempo, duracion, completa),
        )
        self.punto(db, "puesto_sesion", puesto, contexto,
                   f'duracion_s={duracion},inicio_ns={previo["inicio"]}i,'
                   f'completa={str(completa).lower()}', tiempo)
        if completa:
            self.prolongada(db, previo, tiempo)

    def prolongada(self, db, fila, tiempo):
        duracion = (tiempo - fila["inicio"]) / SEGUNDO
        if duracion >= fila["maximo"] and not fila["prolongada"]:
            # El límite fija el instante del punto y mantiene el reenvío idempotente.
            vencimiento = fila["inicio"] + round(fila["maximo"] * SEGUNDO)
            self.alerta(db, fila["puesto"], fila["contexto"], "ocupacion_prolongada",
                        fila["metodo"], fila["inicio"], duracion, fila["maximo"], vencimiento)
            db.execute("UPDATE estado_puestos SET prolongada=1 WHERE puesto=?", (fila["puesto"],))

    def revisar(self, db, tiempo: int):
        for fila in db.execute(
            "SELECT * FROM estado_puestos WHERE inicio IS NOT NULL AND prolongada=0"
        ).fetchall():
            self.prolongada(db, fila, tiempo)

    def offline(self, db, nodo, tiempo):
        puestos = db.execute("SELECT * FROM estado_puestos WHERE nodo=?", (nodo,)).fetchall()
        for previo in puestos:
            if previo["inicio"] is not None:
                self.cerrar(db, previo, max(tiempo, previo["tiempo"]), False)
            db.execute("DELETE FROM cambios_puesto WHERE puesto=?", (previo["puesto"],))
            db.execute("DELETE FROM aviso_led WHERE puesto=?", (previo["puesto"],))
        db.execute("""
            UPDATE estado_puestos SET estado='desconocido', inicio=NULL, prolongada=0 WHERE nodo=?
        """, (nodo,))

    def evento(self, db, evento: "Evento", tiempo: int):
        puesto, boot = evento.puesto_id, evento.boot_id.lower()
        previo = db.execute("SELECT * FROM estado_puestos WHERE puesto=?", (puesto,)).fetchone()
        mismo_arranque = previo and (previo["nodo"], previo["boot"]) == (evento.nodo_id, boot)
        if previo and (tiempo <= previo["tiempo"] or mismo_arranque and evento.seq <= previo["seq"]):
            return
        if previo and not mismo_arranque and not evento.inicial and db.execute("""
            SELECT 1 FROM eventos WHERE nodo=? AND puesto=? AND arranque=? AND secuencia>?
        """, (evento.nodo_id, puesto, boot, evento.seq)).fetchone():
            return
        continuo = mismo_arranque and not evento.inicial and evento.seq == previo["seq"] + 1
        contexto_fila = db.execute(
            "SELECT contexto FROM clima WHERE id=1 AND observado_ns BETWEEN ? AND ?",
            (tiempo - VIGENCIA_CLIMA_NS, tiempo),
        ).fetchone()
        contexto = contexto_fila[0] if contexto_fila else "seco"
        estado = evento.estado
        if not continuo or estado not in {"libre", "ocupado"}:
            db.execute("DELETE FROM aviso_led WHERE puesto=?", (puesto,))
        if previo and previo["inicio"] is not None:
            if continuo and estado == "ocupado":
                db.execute("UPDATE estado_puestos SET seq=?, tiempo=? WHERE puesto=?",
                           (evento.seq, tiempo, puesto))
                return
            self.cerrar(db, previo, tiempo, bool(continuo and estado == "libre"))

        if continuo and {previo["estado"], estado} == {"libre", "ocupado"}:
            self.rafaga(db, puesto, contexto, tiempo)
        else:
            db.execute("DELETE FROM cambios_puesto WHERE puesto=?", (puesto,))

        # Una ocupación inicial o posterior a un salto carece de hora de entrada confirmada.
        entrada = not previo and not evento.inicial or continuo and previo["estado"] == "libre"
        inicio = tiempo if entrada and estado == "ocupado" else None
        maximo, metodo = self.umbral_prolongada(db, puesto, contexto) if inicio else (None, None)
        db.execute("""
            INSERT OR REPLACE INTO estado_puestos
                (puesto,nodo,boot,seq,tiempo,estado,inicio,contexto,maximo,metodo)
            VALUES (?,?,?,?,?,?,?,?,?,?)
        """, (puesto, evento.nodo_id, boot, evento.seq, tiempo, estado, inicio,
              contexto, maximo, metodo))

    def rafaga(self, db, puesto, contexto, tiempo):
        corte = tiempo - round(self.reglas.ventana * SEGUNDO)
        db.execute("DELETE FROM cambios_puesto WHERE puesto=? AND tiempo<?", (puesto, corte))
        db.execute("INSERT INTO cambios_puesto VALUES (?,?)", (puesto, tiempo))
        cantidad, inicio = db.execute("SELECT count(*), min(tiempo) FROM cambios_puesto WHERE puesto=?",
                                      (puesto,)).fetchone()
        if cantidad >= self.reglas.cambios:
            self.alerta(db, puesto, contexto, "rafaga", "ventana", inicio, cantidad,
                        self.reglas.cambios, tiempo)
            db.execute("DELETE FROM cambios_puesto WHERE puesto=?", (puesto,))
