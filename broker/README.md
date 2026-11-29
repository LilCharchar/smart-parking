# Broker MQTT · Parqueadero inteligente

Mosquitto en Docker con TLS, usuario y contraseña por cliente, ACL por tópico, límites contra abuso y registro de conexiones. Implementa la *Especificación de tópicos MQTT v1.0* (prefijo `pq/v1`).

| Dato | Valor |
| --- | --- |
| Imagen | `eclipse-mosquitto:2.1.2-alpine` (versión fijada, nunca `latest`) |
| Puerto seguro | 8883 (MQTT sobre TLS 1.2 o superior) |
| Puerto inseguro | 1883, con `docker-compose.inseguro.yml` |
| Usuarios | `nodo-p1`, `nodo-a1`, `detector`, `telegraf`, `monitor` |
| Pruebas | 16 automáticas (`scripts/pruebas.sh`) |

Para ejecutar los tres servicios de la fase 1, consulta la [guía de infraestructura local](../README.md).

## Estructura

```
broker/
├── docker-compose.yml          servicios: broker seguro y herramientas
├── .env.example                plantilla con la IP del portátil
├── config/
│   ├── mosquitto.conf          configuración segura
│   ├── mosquitto.inseguro.conf solo para la demo del "antes"
│   └── acl                     permisos por usuario y tópico
├── scripts/
│   ├── generar-certificados.sh CA del proyecto y certificado del broker
│   ├── crear-usuarios.sh       claves aleatorias y archivo passwd
│   ├── iniciar-broker.sh       arranque con permisos correctos
│   └── pruebas.sh              pruebas de seguridad y del contrato
├── secrets/                    certificados y claves (NO se sube a Git)
├── data/                       persistencia del broker
└── log/                        mosquitto.log
```

## Requisitos

- Docker Desktop (Windows o macOS) o Docker Engine (Linux), con `docker compose`.
- El portátil y los ESP32 en la misma red WiFi.
- Internet la primera vez, para descargar las imágenes.

Todo corre dentro de contenedores, así que no hace falta instalar OpenSSL ni Mosquitto en el portátil. Los comandos son iguales en PowerShell, CMD y terminal de Linux.

## Puesta en marcha (una sola vez)

**1. Configurar la IP.** Copia `.env.example` como `.env` y pon la IP del portátil en `BROKER_IP`.

```
cp .env.example .env        # en PowerShell: Copy-Item .env.example .env
```

**2. Generar certificados.** Si ya tienes la CA y un certificado válido para la IP configurada, reutilízalos. Para una instalación nueva, crea la CA y el certificado del broker con la IP del paso 1.

```
docker compose --profile herramientas run --rm certificados
```

**3. Crear usuarios.** Si ya existen los archivos de usuarios, reutilízalos. Para una instalación nueva, genera una clave aleatoria de 24 caracteres por usuario.

```
docker compose --profile herramientas run --rm usuarios
```

Las claves quedan en `secrets/credenciales.txt`.

**4. Levantar el broker.**

```
docker compose up -d
docker compose ps           # debe decir "healthy" a los pocos segundos
```

**5. Correr las pruebas.**

```
docker compose --profile herramientas run --rm pruebas
```

Deben pasar las 16. Si alguna falla, no se conecta nada más hasta resolverla.

## Uso diario

| Acción | Comando |
| --- | --- |
| Encender | `docker compose up -d` |
| Apagar | `docker compose down` |
| Ver el log en vivo | `docker compose logs -f mosquitto` |
| Reiniciar tras cambiar ACL o usuarios | `docker compose restart mosquitto` |
| Estado | `docker compose ps` |

## Qué entregar a cada compañero

Por canal privado, nunca en el grupo general ni en el repositorio.

| Para | Archivo | Credencial | Client ID |
| --- | --- | --- | --- |
| Firmware de los dos puestos | `secrets/ca.crt` | `nodo-p1` | `nodo-p1-p2` |
| Firmware nodo ambiente | `secrets/ca.crt` | `nodo-a1` | `nodo-a1` |
| Detector | `secrets/ca.crt` | `detector` | `detector` |
| Telegraf | `secrets/ca.crt` | `telegraf` | `telegraf` |

Datos de conexión para todos: host = la IP de `.env`, puerto `8883`, TLS validando contra `ca.crt`. En el ESP32 se usa `setCACert()`, nunca `setInsecure()`.

Los dos ESP32 deben registrar el Last Will al conectarse:

| Campo | Valor |
| --- | --- |
| Tópico | `pq/v1/nodo/<client_id>/presencia` |
| Payload | `{"v":1,"nodo_id":"<client_id>","tipo_nodo":"puesto\|ambiente","online":false}` |
| QoS / retain | 1 / sí |
| Keepalive | 30 s |

Apenas conectan, publican en ese mismo tópico `"online":true` con retain.

## Si cambia la IP del portátil

El certificado del broker incluye la IP. Si el portátil recibe otra IP:

1. Actualiza `BROKER_IP` en `.env`.
2. `docker compose --profile herramientas run --rm certificados --solo-servidor`
3. `docker compose restart mosquitto`

La CA no cambia, así que el firmware solo necesita la IP nueva, no otro `ca.crt`. Para evitarlo, reserva la IP del portátil en el router o usa siempre el mismo hotspot.

## Demostración antes / después (propuesta, sección 6.2)

Para publicar desde otro equipo se puede usar MQTTX (aplicación gratuita con interfaz gráfica) o `mosquitto_pub`. Para capturar el tráfico se usa Wireshark.

**Antes**

1. `docker compose down`
2. Configura `MQTT_BIND_IP` en `.env.inseguro` con la IP de la LAN de pruebas y ejecuta `docker compose --env-file .env.inseguro -f docker-compose.inseguro.yml up`.
3. En Wireshark, filtro `tcp.port == 1883`.
4. Desde otro equipo, sin usuario ni clave:
   `mosquitto_pub -h <IP> -p 1883 -t pq/v1/ambiente/a1/telemetria -m '{"v":1,"lluvia":true}'`
5. El broker acepta el mensaje, y Wireshark muestra el tópico y el JSON en texto plano.

**Después**

1. Pulsa `Ctrl+C`, ejecuta `docker compose --env-file .env.inseguro -f docker-compose.inseguro.yml down` y luego `docker compose up -d`.
2. En Wireshark, filtro `tcp.port == 8883`: solo se ve "Application Data" cifrado.
3. El mismo comando contra el puerto 1883 falla (puerto cerrado). Contra 8883 sin clave también falla.
4. El usuario `nodo-p1` puede publicar la telemetría del YL-83 en `pq/v1/ambiente/a1/telemetria`. La ACL bloquea su publicación en otros tópicos ambientales, por ejemplo `pq/v1/ambiente/a2/telemetria`.
5. `docker compose --profile herramientas run --rm pruebas` muestra las 16 verificaciones.
6. `docker compose logs mosquitto` muestra cada intento rechazado con hora, IP y client ID.

Mosquitto no registra en el nivel normal las publicaciones bloqueadas por la ACL. Para mostrarlas en vivo, agrega temporalmente `log_type debug` a `mosquitto.conf` y reinicia. Aparecerán líneas `Denied PUBLISH`. Quítalo después de la demo, porque es muy ruidoso.

## Cómo cubre el STRIDE

| Amenaza | Control en el broker | Evidencia |
| --- | --- | --- |
| Spoofing | Sin anónimos, clave aleatoria por cliente, client ID obligatorio | Pruebas 1 y 2 |
| Tampering | ACL: cada usuario solo escribe en sus tópicos; TLS evita modificar en tránsito | Pruebas 5 a 9 |
| Repudiation | Log con fecha, IP, client ID y usuario de cada conexión y rechazo | `log/mosquitto.log` |
| Information disclosure | TLS 1.2+, puerto plano cerrado, secretos fuera de Git, `ca.key` nunca sale del portátil | Pruebas 3 y 11, `.gitignore`, Wireshark |
| Denial of service | `max_packet_size 2048`, `max_connections 20`, límites de cola y keepalive | Prueba 16 |
| Elevation of privilege | Nadie escribe en `#`; Telegraf solo lee; los nodos no pueden enviar comandos ni alertas | Pruebas 8, 9 y 10 |

El usuario `nodo-p1` publica los eventos de ambos puestos y la salud y presencia de `nodo-p1-p2`. Conserva también los permisos del firmware anterior para el nodo `nodo-p1`.

## Problemas comunes

| Síntoma | Causa probable |
| --- | --- |
| `falta secrets/passwd` al arrancar | No se hicieron los pasos 2 y 3 |
| El ESP32 da `-0x2700` o `X509 verify failed` | `ca.crt` equivocado, o la IP con la que conecta no está en el certificado |
| El ESP32 conecta y se desconecta en bucle | Dos dispositivos con el mismo client ID, o clave errada |
| Publica pero nadie recibe | Tópico mal escrito (no da error) o ACL que lo bloquea; revisa letra por letra contra la especificación |
| Errores raros como `\r: not found` en scripts | Git convirtió los saltos de línea a CRLF; el repo trae `.gitattributes` para evitarlo |
| El ESP32 no llega al broker | El firewall de Windows bloquea el 8883: permitir Docker Desktop en redes privadas |

## Notas de versión

- 1.0 (2026-11-15). Configuración y pruebas verificadas con Mosquitto 2.0.18, cuyas opciones son compatibles con la 2.1.2 fijada en el compose. Antes de la demo, corre las pruebas con la imagen 2.1.2-alpine en el portátil.
