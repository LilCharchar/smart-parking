#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <MQTT.h>          // 256dpi/MQTT
#include <ArduinoJson.h>   // v7
#include <time.h>
#include <sys/time.h>
#include "secrets.h"

// ================= Modo de conexión =================
#define USAR_TLS 1          // 1 = 8883 con TLS | 0 = 1883 sin cifrar (solo demo del "antes")
#define TLS_VALIDAR_CERT 1  // 0 = setInsecure (solo para probar) | 1 = valida con CA_CERT (demo real)
#if USAR_TLS
  #define MQTT_PORT 8883
#else
  #define MQTT_PORT 1883
#endif

// ================= Identidad y tópicos (contrato v1.0) =================
const char* NODO_ID   = "nodo-p1";
const char* PUESTO_ID = "p1";

#define TOPIC_EVENTO    "pq/v1/puesto/p1/evento"
#define TOPIC_SALUD     "pq/v1/nodo/nodo-p1/salud"
#define TOPIC_PRESENCIA "pq/v1/nodo/nodo-p1/presencia"
#define TOPIC_CMD_LED   "pq/v1/puesto/p1/cmd/led"

const char* WILL_PAYLOAD =
  "{\"v\":1,\"nodo_id\":\"nodo-p1\",\"tipo_nodo\":\"puesto\",\"online\":false}";

// ================= Pines =================
#define TRIG 5
#define ECHO 18
#define R 25
#define G 26
#define B 27

// ================= Sensado =================
const bool ANODO_COMUN = true;
const float UMBRAL_OCUPADO = 15.0;
const float UMBRAL_LIBRE   = 20.0;
const int   CONFIRMACIONES = 3;
const int   CONFIRMACIONES_FALLA = 4;
const unsigned long INTERVALO_MUESTREO = 40;
const int TOTAL_MUESTRAS = 5;

// ================= Red y LED =================
const unsigned long WIFI_TIMEOUT_MS       = 30000;  // solo reintenta si lleva 30 s sin conectar
const unsigned long REINTENTO_MQTT_MS     = 5000;
const unsigned long INTERVALO_SALUD_MS    = 30000;
const unsigned long PARPADEO_ANOMALIA_MS  = 300;    // amarillo
const unsigned long PARPADEO_OFFLINE_MS   = 1000;   // sin conexión (lento)
const unsigned long ANOMALIA_LIBRE_MAX_MS = 10000;  // tope si el puesto está libre y no llega "normal"

enum Estado { LIBRE, OCUPADO, FALLA };
Estado estado = LIBRE;
Estado candidato = LIBRE;
int cuenta = 0;
unsigned long ultimaMuestra = 0;
float muestras[TOTAL_MUESTRAS];
int cantidadMuestras = 0;
int intentosMuestras = 0;
bool eventoInicialEncolado = false;

// LED
bool modoAnomalia = false;
unsigned long anomaliaDesde = 0;
unsigned long ultimoParpadeo = 0;
bool parpadeoEncendido = false;

// Red
#if USAR_TLS
  WiFiClientSecure net;
#else
  WiFiClient net;
#endif
MQTTClient mqtt(512);
unsigned long inicioWifi = 0;
unsigned long ultimoIntentoMqtt = 0;
unsigned long ultimaSalud = 0;
bool ntpIniciado = false;
bool ntpLogueado = false;
bool wifiAnterior = false;
bool mqttConectadoAnterior = false;

// Buffer de eventos pendientes (sobrevive a caídas de red, no a reinicios)
struct EventoPend {
  uint32_t seq;
  unsigned long ms;   // millis() al confirmar el cambio
  bool sync;          // ¿había hora NTP en ese momento?
  Estado estado;
  float dist;
};
const int BUF_MAX = 60;
EventoPend buf[BUF_MAX];
int bufIni = 0, bufLen = 0;
uint32_t perdidos = 0;
uint32_t seqEvento = 0;

// ================= Hora =================
bool relojSync() { return time(nullptr) > 1700000000; }

uint64_t epochMs() {
  struct timeval tv;
  gettimeofday(&tv, nullptr);
  return (uint64_t)tv.tv_sec * 1000ULL + tv.tv_usec / 1000;
}

// Convierte el millis() de un evento a epoch ms (si no hay hora, devuelve el millis)
uint64_t tsDesdeMs(unsigned long msEvento) {
  if (relojSync()) return epochMs() - (uint64_t)(millis() - msEvento);
  return msEvento;
}

uint64_t tsAhora() { return relojSync() ? epochMs() : (uint64_t)millis(); }

// ================= LED =================
void color(bool r, bool g, bool b) {
  digitalWrite(R, ANODO_COMUN ? !r : r);
  digitalWrite(G, ANODO_COMUN ? !g : g);
  digitalWrite(B, ANODO_COMUN ? !b : b);
}

void mostrar(Estado e) {
  if (e == LIBRE)        color(0, 1, 0);  // verde
  else if (e == OCUPADO) color(1, 0, 0);  // rojo
  else                   color(0, 0, 1);  // azul (falla)
}

// Prioridad: azul fijo > amarillo parpadeando > parpadeo lento sin red > color normal
void actualizarLED() {
  unsigned long ahora = millis();

  if (modoAnomalia && estado == LIBRE && ahora - anomaliaDesde > ANOMALIA_LIBRE_MAX_MS) {
    modoAnomalia = false;
  }

  if (estado == FALLA) { mostrar(FALLA); return; }

  if (modoAnomalia) {
    if (ahora - ultimoParpadeo >= PARPADEO_ANOMALIA_MS) {
      ultimoParpadeo = ahora;
      parpadeoEncendido = !parpadeoEncendido;
      if (parpadeoEncendido) color(1, 1, 0);
      else                   color(0, 0, 0);
    }
    return;
  }

  if (!mqtt.connected()) {
    if (ahora - ultimoParpadeo >= PARPADEO_OFFLINE_MS) {
      ultimoParpadeo = ahora;
      parpadeoEncendido = !parpadeoEncendido;
      if (parpadeoEncendido) mostrar(estado);
      else                   color(0, 0, 0);
    }
    return;
  }

  mostrar(estado);
}

// ================= Sensor =================
float leerUna() {
  digitalWrite(TRIG, LOW);  delayMicroseconds(2);
  digitalWrite(TRIG, HIGH); delayMicroseconds(10);
  digitalWrite(TRIG, LOW);
  unsigned long dur = pulseIn(ECHO, HIGH, 30000);
  if (dur == 0) return -1;
  return dur * 0.0343 / 2.0;
}

float medianaMuestras() {
  int n = cantidadMuestras;
  if (n < 3) return -1;
  for (int i = 0; i < n - 1; i++) {
    for (int j = i + 1; j < n; j++) {
      if (muestras[j] < muestras[i]) {
        float t = muestras[i]; muestras[i] = muestras[j]; muestras[j] = t;
      }
    }
  }
  return muestras[n / 2];
}

const char* nombreEstado(Estado e) {
  return e == LIBRE ? "libre" : e == OCUPADO ? "ocupado" : "falla";
}

// ================= Buffer y publicación =================
void encolar(Estado e, float dist) {
  if (bufLen == BUF_MAX) {          // buffer lleno: se descarta el más viejo
    bufIni = (bufIni + 1) % BUF_MAX;
    bufLen--;
    perdidos++;
  }
  EventoPend ev;
  ev.seq = ++seqEvento;
  ev.ms = millis();
  ev.sync = relojSync();
  ev.estado = e;
  ev.dist = dist;
  buf[(bufIni + bufLen) % BUF_MAX] = ev;
  bufLen++;
}

bool publicarEvento(const EventoPend& e) {
  char p[256];
  unsigned long long ts = tsDesdeMs(e.ms);
  int n = snprintf(p, sizeof(p),
    "{\"v\":1,\"nodo_id\":\"%s\",\"puesto_id\":\"%s\",\"seq\":%lu,\"ts\":%llu,"
    "\"reloj_sync\":%s,\"estado\":\"%s\"",
    NODO_ID, PUESTO_ID, (unsigned long)e.seq, ts,
    e.sync ? "true" : "false", nombreEstado(e.estado));
  if (n < 0 || static_cast<size_t>(n) >= sizeof(p)) return false;

  if (e.estado != FALLA && e.dist > 0) {
    int extra = snprintf(
      p + n, sizeof(p) - static_cast<size_t>(n), ",\"distancia_cm\":%.1f", e.dist);
    if (extra < 0 || static_cast<size_t>(n) + static_cast<size_t>(extra) >= sizeof(p)) {
      return false;
    }
    n += extra;
  }
  int cierre = snprintf(p + n, sizeof(p) - static_cast<size_t>(n), "}");
  if (cierre < 0 || static_cast<size_t>(n) + static_cast<size_t>(cierre) >= sizeof(p)) {
    return false;
  }
  bool publicado = mqtt.publish(TOPIC_EVENTO, p, true, 1);   // retain, QoS 1
  if (!publicado) {
    Serial.print("Error publicando evento MQTT: error=");
    Serial.print(mqtt.lastError());
    Serial.print(" rc=");
    Serial.println(mqtt.returnCode());
  }
  return publicado;
}

// Envía un evento pendiente por vuelta de loop, en orden
void vaciarBuffer() {
  if (bufLen == 0 || !mqtt.connected()) return;
  if (publicarEvento(buf[bufIni])) {
    bufIni = (bufIni + 1) % BUF_MAX;
    bufLen--;
  }
}

void publicarSalud() {
  if (!mqtt.connected()) return;
  if (millis() - ultimaSalud < INTERVALO_SALUD_MS) return;
  ultimaSalud = millis();
  char p[256];
  snprintf(p, sizeof(p),
    "{\"v\":1,\"nodo_id\":\"%s\",\"tipo_nodo\":\"puesto\",\"ts\":%llu,"
    "\"rssi_dbm\":%d,\"heap_libre_bytes\":%u,\"buffer_len\":%d,\"perdidos\":%lu}",
    NODO_ID, (unsigned long long)tsAhora(), WiFi.RSSI(),
    (unsigned)ESP.getFreeHeap(), bufLen, (unsigned long)perdidos);
  mqtt.publish(TOPIC_SALUD, p, false, 0);          // sin retain, QoS 0
}

void publicarPresenciaOnline() {
  char p[200];
  snprintf(p, sizeof(p),
    "{\"v\":1,\"nodo_id\":\"%s\",\"tipo_nodo\":\"puesto\",\"online\":true,\"ts\":%llu}",
    NODO_ID, (unsigned long long)tsAhora());
  mqtt.publish(TOPIC_PRESENCIA, p, true, 1);       // retain, QoS 1
}

// ================= Comandos del detector =================
void alRecibir(String &, String &payload) {
  JsonDocument doc;
  if (deserializeJson(doc, payload)) {
    Serial.println("cmd/led descartado: JSON inválido");
    return;
  }
  if ((doc["v"] | 0) != 1 || !doc["modo"].is<const char*>() ||
      !doc["motivo"].is<const char*>() || doc["ts"].isNull()) {
    Serial.println("cmd/led descartado: campos faltantes o v distinto de 1");
    return;
  }
  const char* modo = doc["modo"].as<const char*>();
  if (strcmp(modo, "anomalia") == 0) {
    modoAnomalia = true;
    anomaliaDesde = millis();
    Serial.println("cmd/led -> ANOMALIA (amarillo parpadeando)");
  } else if (strcmp(modo, "normal") == 0) {
    modoAnomalia = false;
    Serial.println("cmd/led -> NORMAL");
  } else {
    Serial.println("cmd/led descartado: modo desconocido");
  }
}

// ================= Red =================
// Comprueba DNS y TCP antes de intentar MQTT/TLS. Devuelve true si hay camino al broker.
bool probarCaminoAlBroker() {
  IPAddress ip;
  if (!WiFi.hostByName(MQTT_HOST, ip)) {
    Serial.print("DIAGNOSTICO: DNS FALLO para '");
    Serial.print(MQTT_HOST);
    Serial.println("'. Si es un nombre (.local, etc.), usa la IP del portatil en MQTT_HOST.");
    return false;
  }
#if USAR_TLS
  // No abrir un TCP plano contra el puerto TLS: generaría errores en el broker.
  // El handshake TLS y la validación del certificado se hacen en mqtt.connect().
  Serial.print("DIAGNOSTICO: ");
  Serial.print(MQTT_HOST); Serial.print(" -> "); Serial.print(ip);
  Serial.println(" (DNS OK; TLS se valida al conectar)");
  return true;
#else
  WiFiClient prueba;
  bool tcp = prueba.connect(ip, MQTT_PORT, 3000);
  prueba.stop();
  Serial.print("DIAGNOSTICO: ");
  Serial.print(MQTT_HOST); Serial.print(" -> "); Serial.print(ip);
  Serial.print(":"); Serial.print(MQTT_PORT);
  Serial.println(tcp ? " TCP OK" : " TCP FALLO (firewall, puerto no publicado, IP incorrecta o red con aislamiento)");
  return tcp;
#endif
}

void conectarMqtt() {
  Serial.print("Conectando a MQTT... ");
  unsigned long t0 = millis();
  if (mqtt.connect(NODO_ID, MQTT_USER, MQTT_PASS)) {
    Serial.print("OK (");
    Serial.print(millis() - t0);
    Serial.println(" ms)");
    mqtt.subscribe(TOPIC_CMD_LED, 1);
    publicarPresenciaOnline();
  } else {
    Serial.print("falló, error=");
    Serial.print(mqtt.lastError());
    Serial.print(" rc=");
    Serial.print(mqtt.returnCode());
    Serial.print(" (");
    Serial.print(millis() - t0);
    Serial.println(" ms)");
  }
}

void gestionarRed() {
  unsigned long ahora = millis();
  bool wifiOk = (WiFi.status() == WL_CONNECTED);

  if (wifiOk && !wifiAnterior) {
    Serial.print("WiFi OK a los "); Serial.print(ahora - inicioWifi);
    Serial.print(" ms | IP "); Serial.print(WiFi.localIP());
    Serial.print(" | RSSI "); Serial.print(WiFi.RSSI());
    Serial.print(" dBm | canal "); Serial.println(WiFi.channel());
  }
  if (!wifiOk && wifiAnterior) {
    Serial.println("WiFi caido");
    inicioWifi = ahora;
  }
  wifiAnterior = wifiOk;

  if (!wifiOk) {
    // Solo se reinicia el intento si lleva demasiado tiempo sin conectar
    if (ahora - inicioWifi > WIFI_TIMEOUT_MS) {
      inicioWifi = ahora;
      Serial.println("WiFi sin conectar tras 30 s, reintentando...");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASS);
    }
    return;
  }

  if (!ntpIniciado) {
    configTime(0, 0, "co.pool.ntp.org", "pool.ntp.org", "time.google.com");   // epoch es UTC
    ntpIniciado = true;
  }
  if (relojSync() && !ntpLogueado) {
    ntpLogueado = true;
    Serial.print("NTP sincronizado a los "); Serial.print(ahora);
    Serial.println(" ms desde el arranque");
  }

  if (!mqtt.connected()) {
#if USAR_TLS
    if (!relojSync()) return;   // sin hora, el certificado no se puede validar
#endif
    if (ahora - ultimoIntentoMqtt > REINTENTO_MQTT_MS) {
      ultimoIntentoMqtt = ahora;
      if (probarCaminoAlBroker()) {
        conectarMqtt();
      }
    }
  }
}

// ================= Máquina de estados =================
void actualizarEstado(float d) {
  Estado nuevo;
  if (d < 0) nuevo = FALLA;
  else if (estado == OCUPADO) nuevo = (d > UMBRAL_LIBRE) ? LIBRE : OCUPADO;
  else nuevo = (d < UMBRAL_OCUPADO) ? OCUPADO : LIBRE;

  if (nuevo == estado) {
    cuenta = 0;
  } else if (nuevo == candidato) {
    cuenta++;
  } else {
    candidato = nuevo;
    cuenta = 1;
  }

  int necesarias = (nuevo == FALLA) ? CONFIRMACIONES_FALLA : CONFIRMACIONES;

  if (cuenta >= necesarias) {
    Serial.print("Cambio -> ");
    Serial.println(nombreEstado(nuevo));

    estado = nuevo;
    cuenta = 0;
    if (nuevo == LIBRE) modoAnomalia = false;  // el ESP32 vuelve a normal solo al quedar libre
    encolar(nuevo, d);                         // se publica cuando haya red
  }

  Serial.print("dist: "); Serial.println(d);
}

// ================= Arduino =================
void setup() {
  Serial.begin(115200);
  pinMode(TRIG, OUTPUT); pinMode(ECHO, INPUT);
  pinMode(R, OUTPUT); pinMode(G, OUTPUT); pinMode(B, OUTPUT);
  mostrar(LIBRE);

  WiFi.persistent(false);        // no escribe credenciales en flash en cada begin
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);          // sin ahorro de energía: conecta y responde más rápido
  WiFi.setAutoReconnect(true);   // la librería reconecta sola si se cae
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  inicioWifi = millis();

#if USAR_TLS
  #if TLS_VALIDAR_CERT
    net.setCACert(CA_CERT);
  #else
    net.setInsecure();           // temporal: no valida el certificado del broker
  #endif
  net.setHandshakeTimeout(5);
#endif
  net.setTimeout(3);   // segundos: limita cuánto se bloquea un intento de conexión

  mqtt.begin(MQTT_HOST, MQTT_PORT, net);
  mqtt.onMessage(alRecibir);
  mqtt.setOptions(30, true, 3000);   // keepalive s, clean session, timeout ms
  mqtt.setWill(TOPIC_PRESENCIA, WILL_PAYLOAD, true, 1);
}

void loop() {
  mqtt.loop();
  bool mqttConectado = mqtt.connected();
  if (mqttConectadoAnterior && !mqttConectado) {
    Serial.print("MQTT desconectado: error=");
    Serial.print(mqtt.lastError());
    Serial.print(" rc=");
    Serial.println(mqtt.returnCode());
  }
  mqttConectadoAnterior = mqttConectado;

  gestionarRed();
  vaciarBuffer();
  publicarSalud();
  actualizarLED();   // antes del return para que el parpadeo no se congele

  unsigned long ahora = millis();
  if (ahora - ultimaMuestra < INTERVALO_MUESTREO) return;
  ultimaMuestra = ahora;
  intentosMuestras++;

  float distancia = leerUna();
  if (distancia > 2 && distancia < 400) {
    muestras[cantidadMuestras++] = distancia;
  }

  if (intentosMuestras == TOTAL_MUESTRAS) {
    float mediana = medianaMuestras();
    actualizarEstado(mediana);
    if (!eventoInicialEncolado) {      // estado inicial para que el detector no arranque a ciegas
      encolar(estado, mediana);
      eventoInicialEncolado = true;
    }
    cantidadMuestras = 0;
    intentosMuestras = 0;
  }
}