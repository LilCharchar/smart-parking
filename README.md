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

El firmware del repositorio usa TLS. Para probar el modo inseguro con el ESP32, usa una compilación local con `USAR_TLS=0` y `mqtt.connect(NODO_ID)` para conectarte de forma anónima. Configura `MQTT_BIND_IP` con la IP LAN del host en una red de laboratorio aislada. Para una prueba local del listener basta un cliente MQTT en loopback.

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
