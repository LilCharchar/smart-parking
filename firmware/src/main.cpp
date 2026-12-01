#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <MQTT.h>          // 256dpi/MQTT
#include <ArduinoJson.h>   // v7
#include <time.h>
#include <math.h>
#include <string.h>
#include <sys/time.h>
#include <esp_system.h>
#include <esp_timer.h>
#include "secrets.h"

// ===== Red / contrato MQTT v1 (un nodo fisico, dos puestos) =====
#ifndef USAR_TLS
  #define USAR_TLS 0
#endif
#define TLS_VALIDAR_CERT 1
#if USAR_TLS
  #define MQTT_PORT 8883
  WiFiClientSecure net;
#else
  #define MQTT_PORT 1883
  WiFiClient net;
#endif
#ifndef NTP_HOST
  #define NTP_HOST "co.pool.ntp.org" // cambiar por servidor NTP local si no hay Internet
#endif
#define NODO_ID "nodo-p1-p2"
#define TOPIC_SALUD "pq/v1/nodo/" NODO_ID "/salud"
#define TOPIC_PRESENCIA "pq/v1/nodo/" NODO_ID "/presencia"
constexpr char TOPIC_LLUVIA[] = "pq/v1/ambiente/a1/telemetria";
MQTTClient mqtt(768);
char bootId[17];
char willPayload[256];

// ===== Sensado / LED =====
constexpr float UMBRAL_OCUPADO = 15.0f;
constexpr float UMBRAL_LIBRE = 20.0f;
constexpr int CONFIRMACIONES = 2;
constexpr int CONFIRMACIONES_FALLA = 4;
constexpr int TOTAL_MUESTRAS = 3;
constexpr unsigned long INTERVALO_DISPARO = 65;
constexpr unsigned long WIFI_TIMEOUT_MS = 30000;
constexpr unsigned long REINTENTO_MQTT_MS = 5000;
constexpr unsigned long INTERVALO_SALUD_MS = 30000;
constexpr unsigned long PARPADEO_ANOMALIA_MS = 300;
constexpr unsigned long PARPADEO_OFFLINE_MS = 1000;
constexpr unsigned long ANOMALIA_LIBRE_MAX_MS = 10000;
constexpr uint8_t RAIN_AO = 34;
constexpr uint8_t RAIN_DO = 35;
#ifndef RAIN_ACTIVE_LEVEL
  #define RAIN_ACTIVE_LEVEL LOW
#endif
constexpr unsigned long LLUVIA_MUESTREO_MS = 500;
constexpr unsigned long LLUVIA_TELEMETRIA_MS = 15000;
constexpr uint8_t LLUVIA_CONFIRMACIONES = 3;

enum Estado { DESCONOCIDO, LIBRE, OCUPADO, FALLA };
struct Puesto {
  const char* id;
  uint8_t trig, echo, r, g, b;
  bool anodoComun;
  const char* topicEvento;
  const char* topicCmd;
  Estado estado = DESCONOCIDO;
  Estado candidato = DESCONOCIDO;
  int cuenta = 0;
  float muestras[TOTAL_MUESTRAS] = {};
  int cantidadMuestras = 0;
  int intentosMuestras = 0;
  uint32_t seq = 0;
  uint32_t perdidos = 0;
  bool modoAnomalia = false;
  unsigned long anomaliaDesde = 0;

  Puesto(const char* id_, uint8_t trig_, uint8_t echo_, uint8_t r_, uint8_t g_, uint8_t b_,
         bool anodo_, const char* evento_, const char* cmd_)
    : id(id_), trig(trig_), echo(echo_), r(r_), g(g_), b(b_), anodoComun(anodo_),
      topicEvento(evento_), topicCmd(cmd_) {}
};
Puesto puestos[] = {
  {"p1", 5, 18, 25, 26, 27, true, "pq/v1/puesto/p1/evento", "pq/v1/puesto/p1/cmd/led"},
  {"p2", 19, 23, 21, 22, 32, true, "pq/v1/puesto/p2/evento", "pq/v1/puesto/p2/cmd/led"}
};
constexpr size_t NUM_PUESTOS = sizeof(puestos) / sizeof(puestos[0]);
size_t siguientePuesto = 0;
unsigned long ultimoDisparo = 0;
unsigned long inicioWifi = 0, ultimoIntentoMqtt = 0, ultimaSalud = 0;
bool ntpIniciado = false, ntpLogueado = false, wifiAnterior = false;
bool lluvia = false, lluviaCandidata = false, lluviaValida = false, lluviaPendiente = true;
uint8_t lluviaCoincidencias = 0;
int lluviaAnalogica = 0;
unsigned long ultimoMuestreoLluvia = 0, ultimaTelemetriaLluvia = 0;

// Buffer compartido cronologico; 120 eventos totales, no persiste tras reinicio.
struct EventoPend {
  size_t puesto;
  uint32_t seq;
  uint64_t uptime;
  uint64_t epoch;
  Estado estado;
  float dist;
  bool inicial;
};
constexpr size_t BUF_MAX = 120;
EventoPend buf[BUF_MAX];
size_t bufIni = 0, bufLen = 0;
uint32_t perdidos = 0;

bool relojSync() { return time(nullptr) > 1700000000; }
uint64_t uptimeMs() { return (uint64_t)esp_timer_get_time() / 1000ULL; }
uint64_t epochMs() {
  struct timeval tv;
  gettimeofday(&tv, nullptr);
  return (uint64_t)tv.tv_sec * 1000ULL + tv.tv_usec / 1000;
}
uint64_t tsAhora() { return relojSync() ? epochMs() : uptimeMs(); }
const char* nombreEstado(Estado e) {
  switch (e) {
    case LIBRE: return "libre";
    case OCUPADO: return "ocupado";
    case FALLA: return "falla";
    default: return "desconocido";
  }
}

// ===== LED independiente por puesto =====
void color(const Puesto& p, bool r, bool g, bool b) {
  digitalWrite(p.r, p.anodoComun ? !r : r);
  digitalWrite(p.g, p.anodoComun ? !g : g);
  digitalWrite(p.b, p.anodoComun ? !b : b);
}
void mostrar(const Puesto& p) {
  switch (p.estado) {
    case LIBRE: color(p, 0, 1, 0); break;
    case OCUPADO: color(p, 1, 0, 0); break;
    case FALLA: color(p, 0, 0, 1); break;
    default: color(p, 0, 0, 0); break;
  }
}
void actualizarLED(Puesto& p) {
  unsigned long ahora = millis();
  if (p.modoAnomalia && p.estado == LIBRE && ahora - p.anomaliaDesde >= ANOMALIA_LIBRE_MAX_MS)
    p.modoAnomalia = false;
  // Prioridad original: falla > anomalia > offline > normal.
  if (p.estado == FALLA || p.estado == DESCONOCIDO) { mostrar(p); return; }
  if (p.modoAnomalia) {
    bool on = ((ahora - p.anomaliaDesde) / PARPADEO_ANOMALIA_MS) % 2 == 0;
    color(p, on, on, 0);
    return;
  }
  if (!mqtt.connected() || WiFi.status() != WL_CONNECTED) {
    if ((ahora / PARPADEO_OFFLINE_MS) % 2 == 0) mostrar(p);
    else color(p, 0, 0, 0);
    return;
  }
  mostrar(p);
}

// ===== Buffer / publicacion =====
void encolar(size_t i, Estado e, float d, bool inicial) {
  Puesto& p = puestos[i];
  if (bufLen == BUF_MAX) {
    ++puestos[buf[bufIni].puesto].perdidos;
    bufIni = (bufIni + 1) % BUF_MAX;
    --bufLen;
    ++perdidos;
  }
  EventoPend ev{};
  ev.puesto = i;
  ev.seq = ++p.seq;
  ev.uptime = uptimeMs();
  ev.epoch = relojSync() ? epochMs() : 0;
  ev.estado = e;
  ev.dist = d;
  ev.inicial = inicial;
  buf[(bufIni + bufLen) % BUF_MAX] = ev;
  ++bufLen;
}
// epoch original si existia; si no, reconstruirlo con la hora actual y uptime.
// reloj_sync indica si ts es epoch UTC; reloj_sync_evento indica NTP al capturar.
bool publicarEvento(const EventoPend& e) {
  const Puesto& p = puestos[e.puesto];
  uint64_t ts = e.epoch ? e.epoch : e.uptime;
  bool sync = e.epoch != 0;
  if (!sync && relojSync()) {
    uint64_t ahora = epochMs();
    uint64_t edad = uptimeMs() - e.uptime;
    if (ahora >= edad) { ts = ahora - edad; sync = true; }
  }
  JsonDocument doc;
  doc["v"] = 1;
  doc["nodo_id"] = NODO_ID;
  doc["puesto_id"] = p.id;
  doc["boot_id"] = bootId;
  doc["seq"] = e.seq;
  doc["ts"] = ts;
  doc["reloj_sync"] = sync;
  doc["reloj_sync_evento"] = e.epoch != 0;
  doc["estado"] = nombreEstado(e.estado);
  doc["inicial"] = e.inicial;
  if (e.estado != FALLA && e.dist > 0) doc["distancia_cm"] = roundf(e.dist * 10.0f) / 10.0f;
  char payload[384];
  if (measureJson(doc) >= sizeof(payload)) return false;
  serializeJson(doc, payload, sizeof(payload));
  bool ok = mqtt.publish(p.topicEvento, payload, true, 1); // retain y QoS 1 como antes
  if (!ok) Serial.printf("Error MQTT evento %s: %d / %d\n", p.id, (int)mqtt.lastError(), (int)mqtt.returnCode());
  return ok;
}
void vaciarBuffer() {
  if (!bufLen || !mqtt.connected()) return;
  if (publicarEvento(buf[bufIni])) {
    bufIni = (bufIni + 1) % BUF_MAX;
    --bufLen;
  }
}
void publicarSalud() {
  if (!mqtt.connected() || millis() - ultimaSalud < INTERVALO_SALUD_MS) return;
  ultimaSalud = millis();
  JsonDocument doc;
  doc["v"] = 1;
  doc["nodo_id"] = NODO_ID;
  doc["tipo_nodo"] = "puesto";
  doc["boot_id"] = bootId;
  doc["ts"] = tsAhora();
  doc["reloj_sync"] = relojSync();
  doc["rssi_dbm"] = WiFi.RSSI();
  doc["heap_libre_bytes"] = ESP.getFreeHeap();
  doc["buffer_len"] = bufLen;
  doc["perdidos"] = perdidos;
  JsonObject slots = doc["puestos"].to<JsonObject>();
  for (size_t i = 0; i < NUM_PUESTOS; ++i) {
    const Puesto& p = puestos[i];
    JsonObject s = slots[p.id].to<JsonObject>();
    s["estado"] = nombreEstado(p.estado);
    s["perdidos"] = p.perdidos;
    s["modo_anomalia"] = p.modoAnomalia;
  }
  char payload[512];
  if (measureJson(doc) >= sizeof(payload)) return;
  serializeJson(doc, payload, sizeof(payload));
  mqtt.publish(TOPIC_SALUD, payload, false, 0);
}
void muestrearLluvia() {
  const unsigned long ahora = millis();
  if (ahora - ultimoMuestreoLluvia < LLUVIA_MUESTREO_MS) return;
  ultimoMuestreoLluvia = ahora;
  lluviaAnalogica = analogRead(RAIN_AO);
  const bool lectura = digitalRead(RAIN_DO) == RAIN_ACTIVE_LEVEL;
  if (lluviaCoincidencias == 0 || lectura != lluviaCandidata) {
    lluviaCandidata = lectura;
    lluviaCoincidencias = 1;
  } else if (lluviaCoincidencias < LLUVIA_CONFIRMACIONES) {
    ++lluviaCoincidencias;
  }
  if (lluviaCoincidencias == LLUVIA_CONFIRMACIONES && (!lluviaValida || lectura != lluvia)) {
    lluviaValida = true;
    lluvia = lectura;
    lluviaPendiente = true;
    Serial.printf("[lluvia] %s (AO=%d)\n", lluvia ? "detectada" : "seco", lluviaAnalogica);
  }
}

void publicarLluvia() {
  const unsigned long ahora = millis();
  if (!lluviaValida || !mqtt.connected() ||
      (!lluviaPendiente && ahora - ultimaTelemetriaLluvia < LLUVIA_TELEMETRIA_MS)) return;
  JsonDocument doc;
  doc["v"] = 1;
  doc["nodo_id"] = NODO_ID;
  doc["lluvia"] = lluvia;
  doc["ao"] = lluviaAnalogica;
  doc["ts"] = tsAhora();
  doc["reloj_sync"] = relojSync();
  char payload[192];
  serializeJson(doc, payload, sizeof(payload));
  if (mqtt.publish(TOPIC_LLUVIA, payload, true, 1)) {
    ultimaTelemetriaLluvia = ahora;
    lluviaPendiente = false;
  }
}

bool publicarPresenciaOnline() {
  char payload[256];
  snprintf(payload, sizeof(payload),
    "{\"v\":1,\"nodo_id\":\"%s\",\"tipo_nodo\":\"puesto\",\"boot_id\":\"%s\",\"online\":true,\"ts\":%llu,\"reloj_sync\":%s}",
    NODO_ID, bootId, (unsigned long long)tsAhora(), relojSync() ? "true" : "false");
  return mqtt.publish(TOPIC_PRESENCIA, payload, true, 1);
}

// ===== Sensor / maquina de estados por puesto =====
float leerUna(const Puesto& p) {
  digitalWrite(p.trig, LOW); delayMicroseconds(2);
  digitalWrite(p.trig, HIGH); delayMicroseconds(10);
  digitalWrite(p.trig, LOW);
  unsigned long dur = pulseIn(p.echo, HIGH, 30000);
  return dur ? dur * 0.0343f / 2.0f : -1.0f;
}
float medianaMuestras(Puesto& p) {
  int n = p.cantidadMuestras;
  if (n < 3) return -1.0f;
  for (int i = 0; i < n - 1; ++i) {
    for (int j = i + 1; j < n; ++j) {
      if (p.muestras[j] < p.muestras[i]) {
        float t = p.muestras[i]; p.muestras[i] = p.muestras[j]; p.muestras[j] = t;
      }
    }
  }
  return n % 2 ? p.muestras[n / 2] : (p.muestras[n / 2 - 1] + p.muestras[n / 2]) / 2.0f;
}
void actualizarEstado(size_t i, float d) {
  Puesto& p = puestos[i];
  Estado nuevo;
  if (d < 0) nuevo = FALLA;
  else if (p.estado == OCUPADO) nuevo = d > UMBRAL_LIBRE ? LIBRE : OCUPADO;
  else nuevo = d < UMBRAL_OCUPADO ? OCUPADO : LIBRE;
  if (nuevo == p.estado) p.cuenta = 0;
  else if (nuevo == p.candidato) ++p.cuenta;
  else { p.candidato = nuevo; p.cuenta = 1; }
  int necesarias = nuevo == FALLA ? CONFIRMACIONES_FALLA : CONFIRMACIONES;
  if (p.cuenta >= necesarias) {
    bool inicial = p.estado == DESCONOCIDO;
    p.estado = nuevo;
    p.cuenta = 0;
    if (nuevo == LIBRE) p.modoAnomalia = false;
    encolar(i, nuevo, d, inicial);
    Serial.printf("[%s] Cambio -> %s%s\n", p.id, nombreEstado(nuevo), inicial ? " (inicial)" : "");
  }
  Serial.printf("[%s] dist: %.1f cm\n", p.id, d);
}
void muestrearPuestos() {
  unsigned long ahora = millis();
  if (ahora - ultimoDisparo < INTERVALO_DISPARO) return;
  ultimoDisparo = ahora;
  size_t i = siguientePuesto;
  siguientePuesto = (siguientePuesto + 1) % NUM_PUESTOS;
  Puesto& p = puestos[i];
  ++p.intentosMuestras;
  float d = leerUna(p);
  if (d > 2 && d < 400) p.muestras[p.cantidadMuestras++] = d;
  if (p.intentosMuestras >= TOTAL_MUESTRAS) {
    actualizarEstado(i, medianaMuestras(p));
    p.cantidadMuestras = 0;
    p.intentosMuestras = 0;
  }
}

// ===== Comandos del detector: solo afectan al puesto de su topico =====
void alRecibir(String& topic, String& payload) {
  Puesto* p = nullptr;
  for (size_t i = 0; i < NUM_PUESTOS; ++i) {
    if (topic == puestos[i].topicCmd) { p = &puestos[i]; break; }
  }
  if (!p) return;
  JsonDocument doc;
  if (deserializeJson(doc, payload) || (doc["v"] | 0) != 1 ||
      !doc["modo"].is<const char*>() || !doc["motivo"].is<const char*>() ||
      !doc["ts"].is<uint64_t>()) {
    Serial.printf("[%s] cmd/led invalido\n", p->id);
    return;
  }
  const char* modo = doc["modo"].as<const char*>();
  if (strcmp(modo, "anomalia") == 0) {
    p->modoAnomalia = true;
    p->anomaliaDesde = millis();
  } else if (strcmp(modo, "normal") == 0) {
    p->modoAnomalia = false;
  } else return;
  Serial.printf("[%s] cmd/led -> %s\n", p->id, modo);
}

// ===== Red =====
bool probarCaminoAlBroker() {
  IPAddress ip;
  if (!WiFi.hostByName(MQTT_HOST, ip)) {
    Serial.printf("DNS fallo para %s\n", MQTT_HOST);
    return false;
  }
  Serial.print("Broker: "); Serial.println(ip);
  return true; // el TCP/TLS se verifica en mqtt.connect()
}
void conectarMqtt() {
#if USAR_TLS
  const bool conectado = mqtt.connect(NODO_ID, MQTT_USER, MQTT_PASS);
#else
  const bool conectado = mqtt.connect(NODO_ID);
#endif
  if (!conectado) {
    Serial.printf("MQTT fallo: %d / %d\n", (int)mqtt.lastError(), (int)mqtt.returnCode());
    return;
  }
  for (size_t i = 0; i < NUM_PUESTOS; ++i) {
    if (!mqtt.subscribe(puestos[i].topicCmd, 1)) {
      Serial.printf("Suscripcion fallo: %s\n", puestos[i].topicCmd);
      mqtt.disconnect();
      return;
    }
  }
  if (!publicarPresenciaOnline()) {
    mqtt.disconnect();
    return;
  }
  Serial.println("MQTT conectado; p1 y p2 suscritos");
  ultimaSalud = millis() - INTERVALO_SALUD_MS;
  lluviaPendiente = true;
}
void gestionarRed() {
  unsigned long ahora = millis();
  bool wifiOk = WiFi.status() == WL_CONNECTED;
  if (wifiOk && !wifiAnterior) {
    Serial.print("WiFi OK: "); Serial.println(WiFi.localIP());
  }
  if (!wifiOk && wifiAnterior) { inicioWifi = ahora; Serial.println("WiFi caido"); }
  wifiAnterior = wifiOk;
  if (!wifiOk) {
    if (ahora - inicioWifi >= WIFI_TIMEOUT_MS) {
      inicioWifi = ahora;
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASS);
    }
    return;
  }
  if (!ntpIniciado) {
    configTime(0, 0, NTP_HOST);
    ntpIniciado = true;
  }
  if (relojSync() && !ntpLogueado) { ntpLogueado = true; Serial.println("NTP sincronizado"); }
  if (!mqtt.connected()) {
#if USAR_TLS && TLS_VALIDAR_CERT
    if (!relojSync()) return;
#endif
    if (ahora - ultimoIntentoMqtt >= REINTENTO_MQTT_MS) {
      ultimoIntentoMqtt = ahora;
      if (probarCaminoAlBroker()) conectarMqtt();
    }
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(RAIN_AO, INPUT);
  pinMode(RAIN_DO, INPUT);
  for (size_t i = 0; i < NUM_PUESTOS; ++i) {
    Puesto& p = puestos[i];
    pinMode(p.trig, OUTPUT); digitalWrite(p.trig, LOW);
    pinMode(p.echo, INPUT);
    pinMode(p.r, OUTPUT); pinMode(p.g, OUTPUT); pinMode(p.b, OUTPUT);
    mostrar(p); // apagado hasta confirmar el estado inicial
  }
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  inicioWifi = millis();
  snprintf(bootId, sizeof(bootId), "%08lx%08lx", (unsigned long)esp_random(), (unsigned long)esp_random());
  snprintf(willPayload, sizeof(willPayload),
    "{\"v\":1,\"nodo_id\":\"%s\",\"tipo_nodo\":\"puesto\",\"boot_id\":\"%s\",\"online\":false}", NODO_ID, bootId);
#if USAR_TLS
  #if TLS_VALIDAR_CERT
    net.setCACert(CA_CERT);
  #else
    net.setInsecure();
  #endif
  net.setHandshakeTimeout(5);
#endif
  net.setTimeout(3);
  mqtt.begin(MQTT_HOST, MQTT_PORT, net);
  mqtt.onMessage(alRecibir);
  mqtt.setOptions(30, true, 3000);
  mqtt.setWill(TOPIC_PRESENCIA, willPayload, true, 1);
  ultimoIntentoMqtt = millis() - REINTENTO_MQTT_MS;
}
void loop() {
  mqtt.loop();
  muestrearPuestos();
  muestrearLluvia();
  for (size_t i = 0; i < NUM_PUESTOS; ++i) actualizarLED(puestos[i]);
  gestionarRed();
  if (WiFi.status() == WL_CONNECTED) {
    publicarLluvia();
    vaciarBuffer();
    publicarSalud();
  }
}
