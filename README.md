# Parqueadero inteligente IoT

Prototipo local para monitorear dos puestos de parqueadero con un ESP32. Los sensores ultrasónicos detectan la ocupación, un YL-83 informa si hay lluvia y cada puesto tiene un LED RGB. El panel web muestra los cambios en vivo y permite revisar cuánto duró cada ocupación, el clima registrado y las alertas.

La demo compara dos transportes MQTT: en **modo seguro**, el tráfico viaja por TLS y el broker exige credenciales y permisos por tópico. En **modo inseguro**, el broker acepta conexiones anónimas sin cifrado dentro de la red de laboratorio.

## Prueba para el profesor

El prototipo se ejecuta localmente. Para comprobar la API, el panel y el detector IQR necesita Docker con Compose y Python 3. Las pruebas de consola se pueden hacer sin el ESP32.

1. Entre a `broker/`, copie `.env.seguro.example` a `.env.seguro` y `.env.inseguro.example` a `.env.inseguro`. Complete las credenciales de Grafana e InfluxDB con valores propios. Puede generar el token de InfluxDB con `python3 -c "import secrets; print(secrets.token_hex(32))"`. Ajuste `BROKER_IP` en `.env.seguro` a la IP LAN de su equipo. En una instalación nueva, genere los certificados y usuarios del broker con estos comandos:

   ```sh
   docker compose --env-file .env.seguro -f docker-compose.yml --profile herramientas run --rm certificados
   docker compose --env-file .env.seguro -f docker-compose.yml --profile herramientas run --rm usuarios
   ```

2. Ejecute `sh scripts/iniciar.sh` y abra el [panel React](http://127.0.0.1:8080). Siga los [pasos de visualización](#visualización-en-react-y-grafana) para consultar los datos y configurar los gráficos.
3. Ejecute `sh scripts/demostrar-mqtt.sh` para comprobar la autenticación y TLS, y `sh scripts/demostrar-iqr.sh` para observar cómo el umbral calculado cambia entre seco y lluvia.
4. Para comparar con MQTT plano desde el mismo equipo, ponga `MQTT_BIND_IP=127.0.0.1` en `.env.inseguro`, ejecute `sh scripts/cambiar-modo.sh inseguro` y repita `sh scripts/demostrar-mqtt.sh`. Vuelva a seguro con `sh scripts/cambiar-modo.sh seguro`.
5. Si cuenta con el prototipo físico, siga el [guion de la demo](#guion-de-la-demo) para probar los dos puestos y el sensor de lluvia. Al terminar, ejecute `sh scripts/apagar.sh`.

### Visualización en React y Grafana

1. Abra el [panel React](http://127.0.0.1:8080). En **Vista general** verá el estado de `P1` y `P2` y el indicador de lluvia. Si tiene el ESP32 conectado, ocupe y libere cada puesto para comprobar los cambios en vivo.
2. Entre a **Sesiones** para ver entrada, salida, duración y clima. Entre a **Alertas** para ver el puesto, el motivo, el valor, el umbral y el clima. Use el selector de puesto para filtrar cualquiera de las dos tablas.
3. Entre a **Gráficos** e inicie sesión con el usuario y contraseña de Grafana de su `.env`. En una instalación nueva, deje vacía la variable `GRAFANA_DASHBOARD_PATH` para abrir la lista de dashboards. El arranque ya configura el origen **Parqueadero · Eventos**.
4. Si aún no tiene dashboard, en Grafana entre a **Dashboards → New → New dashboard → Add visualization**. Seleccione **Parqueadero · Eventos**, elija **State timeline** y pegue la consulta de abajo. Use **Last 30 minutes** para el ensayo. Guarde el dashboard con el nombre **Parqueadero**. Si quiere que **Gráficos** lo abra directamente, copie la ruta `/d/…` del dashboard a `GRAFANA_DASHBOARD_PATH` y vuelva a ejecutar el script de arranque del modo activo.

```flux
from(bucket: "eventos")
  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)
  |> filter(fn: (r) =>
    r._measurement == "puesto_evento" and r._field == "estado"
  )
  |> group(columns: ["puesto_id"])
  |> keep(columns: ["_time", "puesto_id", "_value"])
  |> sort(columns: ["_time"])
```

Sustituya `eventos` por el valor de `INFLUXDB_BUCKET` si eligió otro nombre. Para un panel de duración, use **Time series** con puntos y cambie la medición a `puesto_sesion` y el campo a `duracion_s`. Para ver alertas en una tabla, use `puesto_alerta` con el campo `valor` y agregue `motivo` y `contexto` a las columnas de `keep`. El campo `metodo` muestra si una alerta de ocupación prolongada usó `iqr` o el umbral `fijo`.

En una instalación sin eventos del ESP32, es normal que los gráficos estén vacíos. `demostrar-mqtt.sh` y `demostrar-iqr.sh` prueban el transporte y el detector en consola y dejan intacto el historial que consulta Grafana.

## Cómo funciona

```mermaid
flowchart LR
    ESP["ESP32 · dos puestos y sensor de lluvia"] -->|Eventos, clima y presencia| MQTT["Eclipse Mosquitto"]
    MQTT --> Ingesta["Ingesta y detector · Python"]
    Ingesta -->|Estado, sesiones y cola de envío| SQLite[(SQLite)]
    Ingesta -->|Eventos, sesiones y alertas| Influx[(InfluxDB OSS 2)]
    Ingesta -->|Comandos LED por puesto| MQTT
    MQTT --> ESP
    SQLite --> API["FastAPI"]
    Influx -->|Historial de alertas| API
    Influx --> Grafana["Grafana OSS"]
    API -->|REST y WebSocket| React["Panel React"]
    Grafana -->|Dashboard integrado| React
```

El firmware envía los cambios de ocupación con QoS 1. La ingesta guarda primero los eventos en una cola persistente de SQLite y descarta duplicados por nodo, puesto, arranque y secuencia. Nginx sirve React y redirige las solicitudes de API y WebSocket a FastAPI. Los servicios web se publican en el equipo local e InfluxDB está en una red interna de Docker.

### Qué muestra el panel

- **Vista general** muestra los estados de `P1` y `P2` en vivo y el último estado del sensor de lluvia.
- **Sesiones** muestra entrada, salida, duración y clima. **Alertas** muestra el motivo, el valor detectado, el umbral y el clima. Ambas vistas se filtran por puesto.
- **Gráficos** abre el dashboard de Grafana dentro de React. Usa la sesión de Grafana y conserva sus filtros y controles de tiempo.

### Reglas de la demo

| Alerta | Condición | Señalización |
| --- | --- | --- |
| Ocupación prolongada | El puesto sigue ocupado al llegar a **20 s en seco** o **35 s con lluvia**. | Amarillo intermitente mientras la sesión siga activa. |
| Ráfaga | **6 cambios confirmados** entre libre y ocupado en **15 s**, en el mismo puesto. | Amarillo intermitente durante aproximadamente **9 s**. |

Las ocupaciones cortas aisladas se guardan como sesiones. El contexto se toma al iniciar cada ocupación. Si pasan 45 s sin telemetría, la vista en vivo muestra **Sin señal** y las nuevas sesiones usan el umbral en seco como respaldo. Para el ensayo estadístico se puede activar `DETECCION_MODO=iqr`; los parámetros y el criterio de respaldo están en [AGENTS.md](AGENTS.md#detección-de-anomalías).

## Tecnologías utilizadas

| Área | Tecnología | Función en el proyecto |
| --- | --- | --- |
| Firmware | C++, Arduino para ESP32 y PlatformIO | Lectura de sensores, control de LED y compilación de los dos perfiles MQTT. |
| Comunicación | Wi‑Fi, MQTT y Eclipse Mosquitto | Transporte de eventos de ocupación, telemetría de lluvia y comandos para los LED. |
| Seguridad MQTT | TLS con CA, usuario y contraseña, y ACL de Mosquitto | Validación del broker, autenticación y permisos por tópico en el modo seguro. |
| Ingesta y detección | Python, Paho MQTT, Pydantic y NumPy | Suscripción, validación de mensajes, reglas de alerta y cálculo de IQR cuando se activa el modo estadístico. |
| Base operativa | SQLite | Estado de los puestos, sesiones, último clima y cola persistente de eventos pendientes. |
| Series temporales | InfluxDB OSS 2 | Historial de eventos, sesiones y alertas para consultas por intervalo. |
| Backend web | FastAPI y Uvicorn | API REST de consulta y WebSocket para puestos y clima en vivo. |
| Interfaz | React, TypeScript, Vite y Tailwind CSS | Panel de ocupación, historial de sesiones y alertas, y acceso a los gráficos. |
| Visualización | Grafana OSS y Flux | Consultas y gráficos de InfluxDB en el dashboard integrado en React. |
| Despliegue | Docker Compose, Nginx y scripts de shell | Arranque local, cambio de modo y acceso del navegador a FastAPI. |
| Pruebas y demo | pytest y Wireshark | Pruebas del backend y comparación visual del tráfico MQTT plano y cifrado. |

## Hardware utilizado

| Cantidad | Componente | Función |
| ---: | --- | --- |
| 1 | ESP32 Dev Module | Lee los sensores de ambos puestos, controla los LED y se conecta al broker por Wi‑Fi. |
| 2 | Sensores ultrasónicos HC‑SR04 | Miden la distancia para determinar si cada puesto está libre u ocupado. |
| 2 | LED RGB de ánodo común | Señalizan el estado y las alertas, uno por puesto. |
| 1 | Sensor de lluvia YL‑83 con placa de detección | Aporta el contexto seco o lluvia para las sesiones y las alertas de duración. |
| 1 | Computador con Docker | Ejecuta los servicios y permite abrir el panel y capturar el tráfico de la demo. |

### Conexiones del ESP32

| Componente | GPIO |
| --- | --- |
| HC‑SR04 de P1 | TRIG 5, ECHO 18 |
| LED RGB de P1 | R 25, G 26, B 27 |
| HC‑SR04 de P2 | TRIG 19, ECHO 23 |
| LED RGB de P2 | R 21, G 22, B 32 |
| YL‑83 | AO 34, DO 35, GND común y alimentación de 3,3 V para conexión directa |

En operación normal, el LED muestra verde para libre, rojo para ocupado y azul para falla. En el YL‑83, el firmware usa DO activo en bajo y confirma tres muestras. AO se publica como lectura cruda de diagnóstico. Para ensayarlo, humedece solo la placa de detección.

## Preparar la instalación

Necesitas Docker con Compose, Python 3 en el equipo y PlatformIO para compilar y cargar el ESP32. El ESP32 y el computador deben estar en la misma red Wi‑Fi. Las imágenes y las dependencias se descargan al construir por primera vez.

Desde la raíz del repositorio:

```sh
cd broker
test -f .env.seguro || cp .env.seguro.example .env.seguro
test -f .env.inseguro || cp .env.inseguro.example .env.inseguro
```

Completa los valores de InfluxDB y Grafana en los archivos locales. Conserva la configuración que ya corresponda a tus volúmenes si el sistema está instalado.

- **Seguro:** define `BROKER_IP` con la IP LAN del computador. Reutiliza la CA, el certificado y los usuarios existentes si corresponden a esa IP. En una instalación nueva, créalos con los [comandos del broker](broker/README.md#puesta-en-marcha-una-sola-vez).
- **Inseguro:** `MQTT_BIND_IP=127.0.0.1` permite probar desde el computador. Para usar el ESP32, cambia esa variable en `.env.inseguro` a la IP LAN del computador, en una red de laboratorio aislada.
- **ESP32:** configura localmente el Wi‑Fi y el host MQTT en `firmware/include/secrets.h`. Para TLS, configura también la credencial de `nodo-p1` y la CA del broker. El perfil seguro necesita sincronizar el reloj por NTP.

## Arrancar y cambiar de modo

Ejecuta estos comandos desde `broker/`:

```sh
sh scripts/iniciar.sh
```

El modo seguro es el predeterminado. Abre el [panel React](http://127.0.0.1:8080) o [Swagger](http://127.0.0.1:8000/docs). El script prepara los tokens de lectura y escritura de InfluxDB. Para abrir directamente un dashboard guardado en **Gráficos**, configura su ruta `/d/…` en `GRAFANA_DASHBOARD_PATH` y vuelve a ejecutar el script de arranque. Con la variable vacía, la pestaña muestra la lista de dashboards.

| Modo | MQTT | Perfil PlatformIO |
| --- | --- | --- |
| Seguro | `8883`, TLS validado con CA, credenciales y ACL | `esp32dev` |
| Inseguro | `1883`, MQTT en texto plano y anónimo | `esp32dev-inseguro` |

```sh
sh scripts/cambiar-modo.sh inseguro
sh scripts/cambiar-modo.sh seguro
sh scripts/apagar.sh
```

Los modos se ejecutan de forma excluyente y conservan sus propios datos. Para usar el ESP32 después de cambiar de modo, carga el perfil correspondiente desde `broker/`:

```sh
# Seguro
pio run -d ../firmware -e esp32dev -t upload

# Inseguro
pio run -d ../firmware -e esp32dev-inseguro -t upload
```

## Guion de la demo

1. **Sensores y panel.** Con el panel abierto, coloca y retira un objeto en cada puesto. Comprueba que solo cambia el puesto que estás probando y que la sesión aparece en el historial.
2. **Lluvia.** Pon unas gotas en la placa del YL‑83. Espera a que el panel muestre **Lloviendo** y empieza una nueva ocupación. Comprueba que el historial indique **Lluvia** y que la alerta prolongada aparezca al alcanzar 35 segundos. Luego seca la placa y repite en seco con el umbral de 20 segundos.
3. **Ráfaga.** Deja libre el puesto por más de 15 segundos. Haz tres ciclos completos de colocar y retirar el objeto dentro de 15 segundos, confirmando cada cambio en el panel. El sexto cambio dispara la alerta.
4. **Seguridad MQTT.** Ejecuta `sh scripts/demostrar-mqtt.sh` en ambos modos. En seguro verifica el rechazo anónimo y una lectura con credenciales y CA. En inseguro verifica una publicación y recepción anónimas en un tópico de prueba. El script funciona sin el ESP32.
5. **Captura de red.** En Wireshark, selecciona la interfaz Wi‑Fi del computador y genera un cambio con el ESP32. Con el filtro `tcp.port == 1883` podrás leer el tópico y el JSON del mensaje. Con `tcp.port == 8883` verás el tráfico TLS y su contenido cifrado. Genera el tráfico desde el ESP32 para que pase por esa interfaz.

### Demostrar el IQR

Con el parqueadero activo, ejecuta desde `broker/`:

```sh
sh scripts/demostrar-iqr.sh
```

El script ejecuta el detector con historiales sintéticos en SQLite temporal. Con 20 sesiones completas por condición en `P1`, calcula el umbral superior `Q3 + 1,5 × (Q3 − Q1)`. Obtiene **14 s en seco** y **30 s con lluvia**. Una ocupación simulada de 25 s dispara la alerta en seco. Con lluvia, se activa al llegar a 30 s. El detector registra `metodo="iqr"` en ambas alertas. La prueba de consola conserva los datos del parqueadero.

Para evaluar el IQR con el ESP32, usa `DETECCION_MODO=iqr` en el archivo de entorno del modo activo y vuelve a ejecutar el script de arranque de ese modo. Usa al menos 20 sesiones completas por puesto y condición, con duraciones variadas. En Grafana puedes consultar los campos `metodo` y `umbral` de la medición `puesto_alerta` para comprobar el método de cada alerta.

## API y tópicos MQTT

| Interfaz | Información |
| --- | --- |
| `GET /api/puestos` | Estado actual de los dos puestos y hora del último evento. |
| `GET /api/clima` | Lluvia, seco o señal no disponible. |
| `GET /api/sesiones?puesto_id=p1` | Duraciones y contexto de las sesiones. |
| `GET /api/alertas?puesto_id=p1` | Motivo, valor, umbral y contexto de las alertas. |
| `WS /ws/puestos` | Estado de los dos puestos y clima en vivo. |

Los tópicos principales son `pq/v1/puesto/{p1,p2}/evento` para ocupación, `pq/v1/ambiente/a1/telemetria` para lluvia, `pq/v1/nodo/nodo-p1-p2/{presencia,salud}` para el estado del ESP32 y `pq/v1/puesto/{p1,p2}/cmd/led` para señalización.

Para inspeccionar en consola los eventos en modo seguro, ejecuta `sh scripts/presentar.sh` desde `broker/`. `Ctrl+C` cierra el visor y deja el sistema en ejecución. Para consultas manuales, selecciona **Parqueadero · Eventos** en **Grafana → Explore** y usa las mediciones `puesto_evento`, `puesto_sesion` y `puesto_alerta`.

## Estructura del repositorio

| Carpeta | Contenido |
| --- | --- |
| [`firmware/`](firmware/) | Sensores, LED, conexión MQTT y perfiles de PlatformIO. |
| [`broker/`](broker/) | Compose, Mosquitto, TLS, configuración y scripts de demo. |
| [`broker/ingesta/`](broker/ingesta/) | Consumo MQTT, sesiones, detector y persistencia. |
| [`broker/api/`](broker/api/) | API FastAPI y canal WebSocket. |
| [`frontend/`](frontend/) | Panel React con TypeScript y Vite, servido por Nginx. |
