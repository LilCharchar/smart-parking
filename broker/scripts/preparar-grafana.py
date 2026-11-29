import base64
import json
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

modo, direccion = sys.argv[1:]
servicios = json.load(sys.stdin)["services"]
grafana = servicios["grafana"]["environment"]
influxdb = servicios["influxdb"]["environment"]
ruta = servicios["web"]["build"]["args"].get("VITE_GRAFANA_DASHBOARD_PATH") or ""
credencial = f'{grafana["GF_SECURITY_ADMIN_USER"]}:{grafana["GF_SECURITY_ADMIN_PASSWORD"]}'
auth = "Basic " + base64.b64encode(credencial.encode()).decode()
abrir = build_opener(ProxyHandler({})).open


def consultar(url, datos=None):
    consulta = Request(
        f"http://{direccion}{url}",
        data=json.dumps(datos).encode() if datos is not None else None,
        headers={"Authorization": auth, "Content-Type": "application/json"},
    )
    with abrir(consulta, timeout=5) as respuesta:
        return json.load(respuesta)


for intento in range(20):
    try:
        consultar("/api/health")
        break
    except (URLError, OSError):
        time.sleep(1)
else:
    sys.exit("Grafana no respondió tras iniciar")

uid_origen = "pq-eventos"
try:
    consultar(f"/api/datasources/uid/{uid_origen}")
except HTTPError as error:
    if error.code != 404:
        raise
    token = "grafana-inseguro-influx.token" if modo == "inseguro" else "grafana-influx.token"
    consultar("/api/datasources", {
        "uid": uid_origen, "name": "Parqueadero · Eventos", "type": "influxdb",
        "access": "proxy", "url": "http://influxdb:8086",
        "jsonData": {"version": "Flux", "organization": influxdb["DOCKER_INFLUXDB_INIT_ORG"],
                     "defaultBucket": influxdb["DOCKER_INFLUXDB_INIT_BUCKET"]},
        "secureJsonData": {"token": (Path("secrets") / token).read_text().strip()},
    })

if ruta.startswith("/d/"):
    uid = ruta.split("/")[2]
    copia = Path("secrets/dashboard-demo.json")
    try:
        dashboard = consultar(f"/api/dashboards/uid/{uid}")["dashboard"]
    except HTTPError as error:
        if error.code != 404:
            raise
        if copia.is_file():
            exportado = json.loads(copia.read_text())
            if exportado["uid"] == uid:
                consultar("/api/dashboards/db", {"dashboard": exportado, "overwrite": False})
                print("Dashboard de la demo importado en", modo)
    else:
        if modo == "seguro":
            dashboard.update(id=None, version=0)
            copia.write_text(json.dumps(dashboard))
