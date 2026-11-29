# Parqueadero inteligente · Fase 1

La infraestructura local usa Mosquitto, InfluxDB OSS 2 y Grafana OSS. Los comandos siguientes se ejecutan desde `broker/` y requieren Docker con el plugin Compose.

| Modo | MQTT | Archivo de entorno |
| --- | --- | --- |
| Seguro | TLS en 8883, usuario y contraseña, ACL | `.env.seguro` |
| Inseguro | MQTT anónimo en 1883, loopback por defecto | `.env.inseguro` |

InfluxDB está en una red interna accesible desde Grafana mediante `http://influxdb:8086`. Grafana publica su interfaz en loopback. Cada modo tiene su propio proyecto Compose y volúmenes de métricas. El broker seguro conserva los montajes existentes `data/` y `log/`, y el inseguro usa un volumen separado. `down` conserva los datos. Los valores de inicialización de las bases se aplican al crear sus volúmenes por primera vez.

## Modo seguro

Copia `.env.seguro.example` a `.env.seguro` y completa los valores con tu usuario, claves, organización, bucket y token. Usa comillas simples en el archivo de entorno si un valor contiene caracteres como `$`. Los valores de inicialización están disponibles a través de la inspección de contenedores para quienes tienen acceso a Docker.

Reutiliza los archivos existentes de `secrets/`. Si el certificado ya cubre la IP LAN del host, puedes usarlo directamente. Para una instalación nueva sin esos archivos, usa el [procedimiento de certificados y usuarios](broker/README.md#puesta-en-marcha-una-sola-vez).

```sh
docker compose --env-file .env.seguro -f docker-compose.yml -f docker-compose.metricas.yml config --quiet
docker compose --env-file .env.seguro -f docker-compose.yml -f docker-compose.metricas.yml up -d
docker compose --env-file .env.seguro -f docker-compose.yml -f docker-compose.metricas.yml ps
```

## Modo inseguro

Copia `.env.inseguro.example` a `.env.inseguro` y completa los valores de InfluxDB y Grafana. Detén primero el modo seguro con los mismos archivos y opciones de entorno que usaste para iniciarlo, sustituyendo `up -d` por `down`. Los dos modos reservan el nombre de contenedor `pq-mosquitto` para impedir que se ejecuten juntos. Si ya tienes un contenedor de broker con ese nombre, detén su despliegue antes de arrancar el modo elegido. Si el puerto 3000 está ocupado, configura `GRAFANA_PORT` con otro puerto local.

```sh
docker compose --env-file .env.inseguro -f docker-compose.inseguro.yml -f docker-compose.metricas.yml config --quiet
docker compose --env-file .env.inseguro -f docker-compose.inseguro.yml -f docker-compose.metricas.yml up -d
docker compose --env-file .env.inseguro -f docker-compose.inseguro.yml -f docker-compose.metricas.yml ps
docker compose --env-file .env.inseguro -f docker-compose.inseguro.yml exec mosquitto mosquitto_sub -h localhost -p 1883 -v -t 'pq/v1/puesto/+/evento'
```

El firmware del repositorio usa TLS. Para probar el modo inseguro con el ESP32, usa el entorno PlatformIO `esp32dev-inseguro` para conectarte de forma anónima. Configura `MQTT_BIND_IP` con la IP LAN del host en una red de laboratorio aislada. Para una prueba local del listener basta un cliente MQTT en loopback.

## Comprobar InfluxDB y Grafana

Con el modo activo, reutiliza los argumentos de Compose correspondientes y ejecuta `exec influxdb influx ping --host http://localhost:8086`. Abre Grafana en `http://127.0.0.1:3000` (o el puerto configurado). Para probar la conexión desde Grafana, agrega un origen InfluxDB con Flux, la URL interna, tu organización y bucket y un token con permiso de lectura sobre el bucket. Usa **Save & test**.

Configuración de referencia. [InfluxDB OSS con Docker Compose](https://docs.influxdata.com/influxdb/v2/install/use-docker-compose/) · [Grafana OSS para Docker](https://grafana.com/grafana/download?edition=oss&platform=docker)

Para almacenar y consultar eventos de los puestos, activa la [ingesta de la fase 2](#fase-2-ingesta-mqtt).

## Presentar la fase 1

Con `.env.seguro` y los secretos del broker preparados, ejecuta desde la raíz del repositorio:

```sh
sh broker/scripts/presentar.sh
```

El script levanta el modo seguro, muestra los servicios y la dirección de Grafana y escucha los eventos nuevos de los dos puestos. Al pulsar `Ctrl+C`, se cierra el visor y los servicios siguen activos.

## Comprobar los dos puestos con el ESP32

1. Conecta el ESP32 y el host a la misma red. Comprueba que el host MQTT del firmware coincide con la IP del certificado y que el firmware usa la CA del proyecto y la credencial existente de `nodo-p1`. El monitor serie debe mostrar `MQTT conectado; p1 y p2 suscritos`.
2. En el modo seguro, inicia la siguiente suscripción con el usuario de solo lectura `telegraf`. El contenedor de herramientas usa un identificador de cliente distinto al del ESP32.

   ```sh
   docker compose --env-file .env.seguro -f docker-compose.yml --profile herramientas run --rm \
     --entrypoint /bin/sh pruebas -ec '
       clave=$(sed -n "s/^telegraf=//p" /secrets/credenciales.txt)
       test -n "$clave"
       exec mosquitto_sub -h mosquitto -p 8883 --cafile /secrets/ca.crt \
         -u telegraf -P "$clave" -i "visor-$(hostname)" -q 1 -v -R -t "pq/v1/puesto/+/evento"
     '
   ```

3. Coloca y retira un objeto frente al sensor de `p1`, luego repite para `p2`. Deben aparecer eventos nuevos en `pq/v1/puesto/p1/evento` y `pq/v1/puesto/p2/evento`, con `puesto_id` igual al segmento del tópico, `nodo_id` igual a `nodo-p1-p2` y una transición a `ocupado` al colocar el objeto y a `libre` al retirarlo y dejar una lectura válida por encima de 20 cm. Comprueba que `seq` aumenta para cada puesto dentro del mismo `boot_id`. La opción `-R` descarta los retenidos al suscribirse.

## Detección prevista para el prototipo

La detección usará por defecto la escala en segundos de la presentación. Los [valores configurables y el criterio para incorporar IQR](AGENTS.md#valores-predeterminados-del-prototipo) están definidos para la fase de detección.

## Fase 2 · Ingesta MQTT

Desde `broker/`, con el modo seguro preparado y los servicios de la fase 1 activos:

```sh
sh scripts/preparar-ingesta.sh
docker compose --env-file .env.seguro -f docker-compose.yml \
  -f docker-compose.metricas.yml -f docker-compose.ingesta.yml up -d --build ingesta
docker compose --env-file .env.seguro -f docker-compose.yml \
  -f docker-compose.metricas.yml -f docker-compose.ingesta.yml logs -f ingesta
```

La preparación requiere `python3` en el host. Reutiliza el usuario MQTT `detector` con los permisos existentes para leer eventos y publicar comandos LED, y genera un token de escritura para la ingesta y otro de lectura para Grafana. Ambos quedan en `broker/secrets/`.

La ingesta recibe `pq/v1/puesto/+/evento` con QoS 1 y confirma al broker después de guardar el evento en SQLite. Deduplica por nodo, puesto, arranque y secuencia. Conserva los retenidos y los eventos fuera de orden como historial. Si el reloj del ESP32 no proporciona una fecha UTC válida, usa la hora de recepción y conserva el valor original. Durante una caída de InfluxDB, la cola persistente mantiene los eventos pendientes y reintenta el envío.

En **Explore**, selecciona el origen **Parqueadero · Eventos**. Si preparas una instalación nueva, crea ese origen InfluxDB con Flux, URL `http://influxdb:8086`, la organización y el bucket de `.env.seguro` y el token de lectura de `broker/secrets/grafana-influx.token`. Ejecuta esta consulta, sustituyendo `eventos` si tu bucket tiene otro nombre:

```flux
from(bucket: "eventos")
  |> range(start: -15m)
  |> filter(fn: (r) => r._measurement == "puesto_evento" and r._field == "estado")
  |> group()
  |> keep(columns: ["_time", "puesto_id", "_value"])
  |> sort(columns: ["_time"], desc: true)
```

La consulta reúne ambos puestos en una tabla. Para contar eventos por puesto, sustituye los últimos tres pasos por `|> group(columns: ["puesto_id"]) |> count(column: "_value")`.

Haz un ciclo libre, ocupado y libre en cada puesto. Deben aparecer entradas con `puesto_id` igual a `p1` o `p2`. Amplía el rango de tiempo para ver retenidos antiguos con reloj sincronizado.

## Fase 3 · Sesiones y alertas

Para actualizar la ingesta desde `broker/`:

```sh
docker compose --env-file .env.seguro -f docker-compose.yml \
  -f docker-compose.metricas.yml -f docker-compose.ingesta.yml up -d --build ingesta
```

Empieza con el puesto libre. Para probar una estancia prolongada, coloca un objeto y déjalo **20 segundos** en seco. Para una ráfaga, provoca **6 cambios confirmados en 15 segundos** en un puesto. Con la telemetría de lluvia activa antes de iniciar la estancia, el límite fijo de ocupación prolongada pasa a **35 segundos**.

La ingesta toma el contexto al abrir la sesión. Usa seco mientras no haya recibido telemetría ambiental válida en `pq/v1/ambiente/a1/telemetria`. La demo usa umbrales fijos aun cuando se acumule historial. Con `DETECCION_MODO=iqr`, calcula IQR por puesto y contexto sobre las sesiones completas. El detector toma los límites al abrir cada sesión. Con historial insuficiente o IQR cero, aplica el umbral fijo de ocupación prolongada. Las estancias cortas se registran como sesiones con su duración. Los eventos retenidos se conservan como historial de eventos. Las sesiones se construyen a partir de las transiciones recibidas en vivo.

En `.env.seguro` puedes ajustar `DETECCION_SECA`, `DETECCION_LLUVIA`, `DETECCION_CAMBIOS` y `DETECCION_VENTANA`. Para IQR, los valores iniciales de `DETECCION_FACTOR`, `DETECCION_HISTORIAL` y `DETECCION_MINIMO` son 1.5, 100 y 20.

En Grafana, abre **Explore → Parqueadero · Eventos** y ejecuta:

```flux
from(bucket: "eventos")
  |> range(start: -15m)
  |> filter(fn: (r) => r._measurement == "puesto_alerta" and r._field == "valor" and
    (r.motivo == "ocupacion_prolongada" or r.motivo == "rafaga"))
  |> group()
  |> keep(columns: ["_time", "puesto_id", "contexto", "motivo", "_value"])
  |> sort(columns: ["_time"], desc: true)
```

Las alertas de duración muestran segundos en `_value`. Las de ráfaga muestran la cantidad de cambios. Para consultar sesiones, cambia la medición a `puesto_sesion`, el campo a `duracion_s` y quita el filtro por motivo y `"motivo"` de la lista de columnas.

### Señalización de los LED

Si actualizas desde la versión anterior de la ingesta, ejecuta `sh scripts/preparar-ingesta.sh` antes de reconstruir el servicio. El script prepara la credencial local del usuario `detector`.

Cada puesto recibe comandos QoS 1 en su propio tópico `pq/v1/puesto/<puesto_id>/cmd/led`. La estancia prolongada hace parpadear el amarillo mientras la sesión siga activa. Una ráfaga activa el aviso durante nueve segundos. Después el ESP32 vuelve a su color de estado habitual. El último comando normal queda retenido y la ingesta vuelve a sincronizar los modos cuando el nodo se anuncia en línea.

Para la demo, deja ambos puestos libres y genera una ocupación prolongada en uno. Comprueba que solo ese puesto parpadea y que vuelve a verde al retirar el objeto. En el monitor serie del ESP32 deben aparecer `[p1] cmd/led -> anomalia` y `[p1] cmd/led -> normal` para una prueba en `p1`. Repite en `p2`.

## Fase 4 · API local

Desde `broker/`, con las credenciales de ingesta preparadas:

```sh
docker compose --env-file .env.seguro -f docker-compose.yml \
  -f docker-compose.metricas.yml -f docker-compose.ingesta.yml \
  -f docker-compose.api.yml up -d --build --wait api
```

Abre [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) para probar los endpoints. Docker descarga las dependencias al construir la imagen y la interfaz Swagger se sirve desde el contenedor. Si necesitas otro puerto local, cambia `API_PORT` en `.env.seguro`.

| Endpoint | Qué devuelve |
| --- | --- |
| `GET /api/puestos` | Estado operativo y hora del último evento de `p1` y `p2`. |
| `GET /api/sesiones?puesto_id=p1&limite=20` | Sesiones recientes, con duración en segundos y bandera de sesión completa. |
| `GET /api/alertas?puesto_id=p1&horas=24&limite=20` | Alertas de ráfaga y ocupación prolongada, con valor y umbral. |

`puesto_id` es opcional en sesiones y alertas. Las fechas se entregan en UTC. La API consulta estados y sesiones en SQLite y alertas en InfluxDB con el token de solo lectura. Para el ensayo, ocupa y libera un puesto y pulsa **Try it out → Execute** en `/api/puestos` y `/api/sesiones` para comprobar la transición y su duración.

### Estados en vivo por WebSocket

El canal `ws://127.0.0.1:8000/ws/puestos` envía un JSON con `tipo` igual a `puestos` y una lista `puestos` con el mismo formato de `GET /api/puestos`. Al conectar, envía el estado actual de ambos puestos. Después replica los cambios detectados en SQLite en un intervalo de aproximadamente medio segundo. El canal acepta conexiones de navegador desde orígenes locales y se usa solo para recibir estados.

Para probarlo, abre `http://127.0.0.1:8000/docs`, abre la consola del navegador y ejecuta:

```js
const visor = new WebSocket("ws://" + location.host + "/ws/puestos");
visor.onmessage = ({ data }) => console.table(JSON.parse(data).puestos);
```

Deberías ver el estado inicial. Coloca y retira un objeto en cada puesto para ver nuevas actualizaciones. Ejecuta `visor.close()` al terminar.

## Fase 5 · Panel React

Desde `broker/`, con las credenciales de ingesta preparadas:

```sh
docker compose --env-file .env.seguro -f docker-compose.yml \
  -f docker-compose.metricas.yml -f docker-compose.ingesta.yml \
  -f docker-compose.api.yml -f docker-compose.web.yml up -d --build --wait web
```

Abre [http://127.0.0.1:8080](http://127.0.0.1:8080). En **Vista general**, los dos puestos se actualizan por WebSocket. En **Sesiones** y **Alertas** puedes filtrar por puesto. El panel reintenta la conexión en vivo si se interrumpe y actualiza el historial cada cinco segundos. En **Gráficos**, el dashboard de Grafana se muestra dentro del panel React con sus filtros y controles de tiempo.

Nginx publica la interfaz en loopback y reenvía `/api/` y `/ws/` a FastAPI. Para cambiar el puerto local de la interfaz, define `WEB_PORT` en `.env.seguro`. Para desarrollar con Vite, ejecuta `npm ci` y `npm run dev` desde `frontend/` con la API activa en el puerto 8000. Si cambiaste el puerto de la API, proporciona `API_DEV_URL` al arrancar Vite.

### Dashboard integrado

Define en `.env.seguro` la ruta de tu dashboard guardado, empezando por `/d/`, en la variable `GRAFANA_DASHBOARD_PATH`. Si está vacía, la pestaña **Gráficos** abre la lista de dashboards dentro de React. Después de cambiar la ruta, reconstruye `web` con el comando de arranque anterior.

Grafana usa su inicio de sesión habitual dentro de la pestaña **Gráficos**. La configuración de Compose permite incrustarlo desde el panel local en el puerto `WEB_PORT` (8080 por defecto). Abre el panel y Grafana con el mismo nombre de host, por ejemplo `127.0.0.1` en ambos, para reutilizar una sesión iniciada.

## Arranque y demostración de los dos modos

Ejecuta los scripts con `sh` desde `broker/`. Completa `.env.seguro` y `.env.inseguro` a partir de sus plantillas. El modo inseguro publica MQTT en loopback por defecto.

```sh
sh scripts/iniciar.sh
sh scripts/demostrar-mqtt.sh
sh scripts/cambiar-modo.sh inseguro
sh scripts/demostrar-mqtt.sh
sh scripts/cambiar-modo.sh seguro
```

- **Iniciar** levanta Mosquitto, InfluxDB, Grafana, la ingesta, FastAPI y React. El valor predeterminado es `seguro`; también acepta `inseguro`.
- **Cambiar de modo** detiene el anterior y arranca el nuevo. Cada modo conserva sus propios volúmenes de datos. El dashboard configurado en `GRAFANA_DASHBOARD_PATH` se copia al modo inseguro si allí todavía no existe y ambos usan la misma ruta.
- **Demostrar** comprueba el broker activo. En seguro, verifica el rechazo anónimo y una lectura autenticada con CA en **8883**. En inseguro, publica y recibe un mensaje anónimo de prueba en **1883**, en un tópico separado de los eventos del parqueadero.

Para apagar todo el parqueadero y conservar los datos de ambos modos:

```sh
sh scripts/apagar.sh
```

La prueba de consola funciona sin el ESP32. Si quieres comparar con el dispositivo físico, usa el perfil PlatformIO `esp32dev` para TLS y `esp32dev-inseguro` para la prueba anónima. Para este último, define `MQTT_BIND_IP` en `.env.inseguro` con la IP del equipo en la red de laboratorio aislada. Cambiar Docker Compose deja al ESP32 con el perfil que tiene cargado hasta que lo vuelvas a programar.
