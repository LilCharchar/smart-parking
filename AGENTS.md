# Instrucciones del proyecto — Parqueadero IoT

## Objetivo

Desarrollar una plataforma local de monitoreo y gestión de un parqueadero inteligente mediante IoT, con detección estadística de anomalías usando IQR y evaluación experimental de comunicaciones MQTT seguras e inseguras.

## Estado inicial

Actualmente existe un firmware funcional desarrollado en C++ mediante PlatformIO y Arduino para un ESP32 que controla dos puestos independientes.

Cada puesto dispone de un sensor HC-SR04 y un LED RGB de ánodo común.

Asignación de pines:

- Puesto 1: TRIG GPIO 5, ECHO GPIO 18, RGB GPIO 25, 26 y 27.
- Puesto 2: TRIG GPIO 19, ECHO GPIO 23, RGB GPIO 21, 22 y 32.

El firmware implementa histéresis, filtrado mediante mediana, confirmación de estados, muestreo alternado, MQTT, TLS, reconexión, sincronización NTP, buffer de eventos, presencia del nodo y recepción de comandos para los LED.

No reemplazar el firmware funcional sin una justificación técnica.

## Tecnologías obligatorias

- ESP32 y PlatformIO.
- Eclipse Mosquitto.
- Python y FastAPI.
- Paho MQTT.
- Pydantic.
- NumPy para IQR.
- InfluxDB OSS 2.
- SQLite para persistencia operativa.
- React con TypeScript y Vite.
- Tailwind CSS.
- Grafana OSS.
- Nginx.
- Docker Compose.
- Pytest y Git.

El proyecto debe funcionar localmente, sin depender de servicios comerciales o infraestructura en la nube.

## Arquitectura

El ESP32 publica eventos mediante MQTT. Mosquitto transporta los mensajes hacia el backend Python.

El backend valida los eventos, controla duplicados, administra los estados de los puestos, crea sesiones de ocupación, detecta anomalías y persiste los resultados.

InfluxDB almacena información histórica y series temporales. SQLite conserva los estados operativos, sesiones activas, configuraciones y eventos procesados.

FastAPI proporciona endpoints REST y WebSockets para el frontend.

React presenta el estado operativo de los puestos en tiempo real.

Grafana consulta InfluxDB y proporciona dashboards estadísticos integrados dentro de React mediante iframe.

Nginx centraliza el acceso web.

## Seguridad

Implementar dos modos de funcionamiento mutuamente excluyentes.

Modo inseguro:

- MQTT sin TLS.
- Puerto 1883.
- Limitado a la red de laboratorio.
- Autenticación y ACL configurables según el experimento.

Modo seguro:

- MQTT sobre TLS.
- Puerto 8883.
- Validación del certificado del servidor mediante CA.
- Autenticación obligatoria.
- ACL de mínimo privilegio.
- No permitir conexiones TLS sin validación.

Utilizar una única base de código y configuraciones independientes de Docker Compose y PlatformIO.

Mantener protegidos los servicios web y las bases de datos en ambos escenarios.

Registrar el modo de seguridad y el identificador de la prueba en las métricas experimentales.

No exponer públicamente el modo inseguro.

## Contrato MQTT

Conservar los siguientes tópicos:

- pq/v1/puesto/p1/evento
- pq/v1/puesto/p2/evento
- pq/v1/puesto/p1/cmd/led
- pq/v1/puesto/p2/cmd/led
- pq/v1/nodo/nodo-p1-p2/salud
- pq/v1/nodo/nodo-p1-p2/presencia

Revisar el firmware existente antes de modificar el contrato.

Implementar deduplicación considerando nodo, puesto, boot_id y secuencia.

Gestionar mensajes retenidos, pérdidas de conexión, reinicios, marcas temporales inválidas y eventos fuera de orden.

## Detección de anomalías

Implementar IQR como método para el ensayo estadístico. Usar los umbrales fijos como modo predeterminado de la demo.

Detectar ocupaciones anormalmente largas. Registrar también la duración de las sesiones cortas como parte del historial operativo.

Evaluar periódicamente las sesiones activas para detectar ocupaciones prolongadas sin esperar la salida del vehículo.

Utilizar inicialmente un factor IQR de 1.5, una ventana histórica de 100 sesiones y un mínimo experimental de 20 sesiones válidas.

Estos parámetros deben ser configurables.

Mantener referencias estadísticas independientes por puesto y escenario experimental.

Gestionar correctamente casos de IQR igual a cero, historiales insuficientes y sesiones incompletas.

Publicar comandos MQTT independientes para activar y desactivar la señalización de anomalías de cada puesto.

Diferenciar las anomalías estadísticas de las fallas técnicas y los incidentes de seguridad.

### Valores predeterminados del prototipo

La escala en segundos es el comportamiento predeterminado del prototipo. Los valores iniciales son configurables para ajustar el ensayo con el ESP32.

- **Ocupación prolongada.** Generar una alerta mientras el puesto sigue ocupado al alcanzar 20 segundos en seco o 35 segundos con lluvia.
- **Ráfaga de cambios.** Generar una alerta al detectar 6 transiciones confirmadas entre libre y ocupado en una ventana de 15 segundos para el mismo puesto.

Para el ensayo estadístico, activar `DETECCION_MODO=iqr`. En ese modo, usar los umbrales fijos mientras falte una referencia válida para el puesto y el contexto. Con al menos 20 sesiones válidas y una referencia IQR utilizable, aplicar los límites calculados para ese puesto y contexto. Mantener el historial en segundos y separado por condición seca o lluvia. La regla de ráfagas conserva su ventana fija y configurable.

## Frontend

Implementar una aplicación responsive con las siguientes secciones:

1. Dashboard principal con puestos libres, ocupados, desconectados, anomalías y fallas.
2. Historial de sesiones y eventos.
3. Registro de anomalías.
4. Monitoreo mediante Grafana integrado.
5. Estado y evaluación de seguridad.
6. Configuración del detector.

Los cambios de estado deben recibirse mediante WebSocket.

El modo de seguridad mostrado debe corresponder al despliegue real y no a un estado visual arbitrario.

No almacenar tokens administrativos de InfluxDB, credenciales MQTT ni claves privadas en el frontend.

## Calidad de código

Utilizar una arquitectura monolítica modular con responsabilidades claramente separadas.

Evitar sobreingeniería, microservicios innecesarios, Kafka, Redis u otras dependencias sin justificación.

Utilizar tipado, validación de entradas, manejo de excepciones, logs y variables de entorno.

No incluir credenciales, certificados privados, archivos .env ni secrets.h dentro del repositorio.

Mantener ejemplos de configuración sin secretos.

Implementar pruebas unitarias y de integración.

## Forma de trabajo

Antes de escribir código, inspeccionar la estructura y los archivos existentes.

Desarrollar el proyecto por fases pequeñas y verificables.

No generar toda la aplicación de una sola vez.

Para cada fase:

1. Explicar brevemente qué se implementará.
2. Identificar los archivos que se modificarán.
3. Implementar únicamente los cambios necesarios.
4. Ejecutar las pruebas disponibles.
5. Informar de los errores, limitaciones y decisiones técnicas.
6. Actualizar la documentación correspondiente.

No afirmar que el código funciona si no se ha compilado o probado.

Preservar las funcionalidades existentes y evitar modificaciones arbitrarias del firmware, contratos MQTT y configuraciones de seguridad.

Comenzar por la infraestructura Docker con Mosquitto, InfluxDB OSS 2 y Grafana OSS. Verificar la comunicación real con el ESP32 antes de desarrollar el backend y el frontend.
