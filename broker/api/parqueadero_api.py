import asyncio
import csv
import io
import json
import logging
import os
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

LOG = logging.getLogger(__name__)
DB = "file:/datos/ingesta.sqlite3?mode=ro"
PuestoId = Literal["p1", "p2"]
Limite = Annotated[int, Query(ge=1, le=200)]
Horas = Annotated[int, Query(ge=1, le=720)]
app = FastAPI(title="API del parqueadero", version="1.0", docs_url=None, redoc_url=None)
app.mount(
    "/docs-assets",
    StaticFiles(directory=Path(__file__).with_name("swagger"), check_dir=False),
    name="docs-assets",
)


@app.get("/docs", include_in_schema=False)
def documentacion():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=app.title,
        swagger_js_url="/docs-assets/swagger-ui-bundle.js",
        swagger_css_url="/docs-assets/swagger-ui.css",
        swagger_favicon_url="/docs-assets/favicon-32x32.png",
    )


class Puesto(BaseModel):
    puesto_id: PuestoId
    estado: Literal["libre", "ocupado", "falla", "desconocido"]
    ultimo_evento: datetime | None = None


class Clima(BaseModel):
    lluvia: bool | None = None
    ultimo_evento: datetime | None = None


class Sesion(BaseModel):
    id: int
    puesto_id: PuestoId
    contexto: Literal["seco", "lluvia"]
    inicio: datetime
    fin: datetime
    duracion_s: float
    completa: bool


class Alerta(BaseModel):
    fecha: datetime
    puesto_id: PuestoId
    contexto: Literal["seco", "lluvia"]
    motivo: Literal["ocupacion_prolongada", "rafaga"]
    valor: float
    umbral: float


def fecha_ns(tiempo: int) -> datetime:
    segundos, nanos = divmod(tiempo, 1_000_000_000)
    return datetime.fromtimestamp(segundos, UTC) + timedelta(microseconds=nanos // 1000)


def consulta_sql(sql: str, parametros: tuple = ()) -> list[sqlite3.Row]:
    try:
        with closing(sqlite3.connect(DB, uri=True)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(sql, parametros).fetchall()
    except sqlite3.Error as error:
        LOG.warning("SQLite no disponible: %s", error)
        raise HTTPException(503, "Datos operativos no disponibles") from error


@app.get("/api/puestos", response_model=list[Puesto])
def puestos():
    filas = {
        fila["puesto"]: fila
        for fila in consulta_sql("SELECT puesto, estado, tiempo FROM estado_puestos WHERE puesto IN ('p1','p2')")
    }
    return [
        Puesto(puesto_id=id_puesto, estado=filas[id_puesto]["estado"],
               ultimo_evento=fecha_ns(filas[id_puesto]["tiempo"]))
        if id_puesto in filas else Puesto(puesto_id=id_puesto, estado="desconocido")
        for id_puesto in ("p1", "p2")
    ]


@app.get("/api/clima", response_model=Clima)
def clima():
    filas = consulta_sql("SELECT contexto, observado_ns FROM clima WHERE id=1")
    if not filas or filas[0]["observado_ns"] is None:
        return Clima()
    fila = filas[0]
    observado = fila["observado_ns"]
    vigente = 0 <= time.time_ns() - observado <= 45_000_000_000
    return Clima(
        lluvia=(fila["contexto"] == "lluvia") if vigente else None,
        ultimo_evento=fecha_ns(observado),
    )


def estado_en_vivo():
    return puestos(), clima()


def origen_local(origen: str) -> bool:
    try:
        url = urlsplit(origen)
    except ValueError:
        return False
    return url.scheme in {"http", "https"} and url.hostname in {"127.0.0.1", "::1", "localhost"}


@app.websocket("/ws/puestos")
async def puestos_en_vivo(websocket: WebSocket):
    origen = websocket.headers.get("origin")
    if origen is not None and not origen_local(origen):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    anterior = None
    try:
        while True:
            actual = await run_in_threadpool(estado_en_vivo)
            if actual != anterior:
                await websocket.send_json({
                    "tipo": "puestos",
                    "puestos": [puesto.model_dump(mode="json") for puesto in actual[0]],
                    "clima": actual[1].model_dump(mode="json"),
                })
                anterior = actual

            try:
                mensaje = await asyncio.wait_for(websocket.receive(), timeout=0.5)
            except TimeoutError:
                continue
            if mensaje["type"] != "websocket.disconnect":
                await websocket.close(code=1008, reason="Canal de solo lectura")
            return
    except WebSocketDisconnect:
        return
    except HTTPException:
        await websocket.close(code=1013, reason="Datos operativos no disponibles")


@app.get("/api/sesiones", response_model=list[Sesion])
def sesiones(puesto_id: PuestoId | None = None, limite: Limite = 50):
    filtro = "WHERE puesto=?" if puesto_id else ""
    parametros = (puesto_id, limite) if puesto_id else (limite,)
    filas = consulta_sql(
        f"""SELECT id, puesto, contexto, inicio, fin, duracion, completa
            FROM sesiones {filtro} ORDER BY fin DESC, id DESC LIMIT ?""",
        parametros,
    )
    return [
        Sesion(id=fila["id"], puesto_id=fila["puesto"], contexto=fila["contexto"],
               inicio=fecha_ns(fila["inicio"]), fin=fecha_ns(fila["fin"]),
               duracion_s=fila["duracion"], completa=bool(fila["completa"]))
        for fila in filas
    ]


def consulta_alertas(puesto_id: PuestoId | None, limite: int, horas: int) -> list[Alerta]:
    organizacion = urlencode({"org": os.environ["INFLUXDB_ORG"]})
    bucket = json.dumps(os.environ["INFLUXDB_BUCKET"], ensure_ascii=False)
    token = Path("/run/secrets/influx-lectura").read_text().strip()
    filtro = f'|> filter(fn: (r) => r.puesto_id == "{puesto_id}")' if puesto_id else ""
    consulta = f"""
        from(bucket: {bucket})
          |> range(start: -{horas}h)
          |> filter(fn: (r) => r._measurement == "puesto_alerta" and
                (r.motivo == "ocupacion_prolongada" or r.motivo == "rafaga") and
                (r._field == "valor" or r._field == "umbral"))
          {filtro}
          |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
          |> group()
          |> sort(columns: ["_time", "puesto_id", "motivo"], desc: true)
          |> limit(n: {limite})
          |> keep(columns: ["_time", "puesto_id", "contexto", "motivo", "valor", "umbral"])
          |> rename(columns: {{_time: "fecha"}})
    """
    solicitud = Request(
        f"http://influxdb:8086/api/v2/query?{organizacion}",
        data=json.dumps({"query": consulta, "dialect": {"annotations": []}}).encode(),
        headers={"Authorization": f"Token {token}", "Content-Type": "application/json",
                 "Accept": "application/csv"},
        method="POST",
    )
    with urlopen(solicitud, timeout=5) as respuesta:
        with io.TextIOWrapper(respuesta, encoding="utf-8") as texto:
            return [Alerta.model_validate(fila) for fila in csv.DictReader(texto)]


@app.get("/api/alertas", response_model=list[Alerta])
def alertas(puesto_id: PuestoId | None = None, limite: Limite = 50, horas: Horas = 24):
    try:
        return consulta_alertas(puesto_id, limite, horas)
    except (OSError, ValidationError, KeyError) as error:
        LOG.warning("Consulta de alertas fallida (%s)", type(error).__name__)
        raise HTTPException(503, "Historial de alertas no disponible") from error
