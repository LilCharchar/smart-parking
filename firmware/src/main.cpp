#include <Arduino.h>

#define TRIG 5
#define ECHO 18
#define R 25
#define G 26
#define B 27

const bool ANODO_COMUN = true;
const float UMBRAL_OCUPADO = 15.0;  // cm: menos de esto = hay vehículo
const float UMBRAL_LIBRE   = 20.0;  // cm: más de esto = se fue (histéresis)
const int   CONFIRMACIONES = 3;     // lecturas seguidas para aceptar un cambio
const int   CONFIRMACIONES_FALLA = 4;
const unsigned long INTERVALO_MUESTREO = 40;
const int TOTAL_MUESTRAS = 5;

// --- Límites de anomalía (escala demo: 1 s = 1 min real) ---
const unsigned long DUR_CORTA_MS = 3000;    // ocupado menos de 3 s = suceso raro
const unsigned long DUR_LARGA_MS = 45000;   // ocupado más de 45 s = posible abuso
const unsigned long VENTANA_MS   = 15000;   // ventana para contar sucesos raros
const int SUCESOS_PARA_ANOMALIA  = 4;       // sucesos raros necesarios para alertar
const unsigned long ALERTA_MS    = 5000;    // cuánto parpadea tras la anomalía
const unsigned long PARPADEO_MS  = 300;

enum Estado { LIBRE, OCUPADO, FALLA };
Estado estado = LIBRE;
Estado candidato = LIBRE;
int cuenta = 0;
unsigned long inicioEstado = 0;
unsigned long ultimaMuestra = 0;
float muestras[TOTAL_MUESTRAS];
int cantidadMuestras = 0;
int intentosMuestras = 0;

// --- Estado de anomalías ---
bool anomaliaLargaActiva = false;
unsigned long alertaHasta = 0;
unsigned long tSucesos[SUCESOS_PARA_ANOMALIA];
int nSucesos = 0;
unsigned long ultimoParpadeo = 0;
bool parpadeoEncendido = false;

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

// LED: azul fijo si falla; amarillo parpadeando si hay anomalía; si no, color normal
void actualizarLED() {
  unsigned long ahora = millis();
  bool hayAnomalia = anomaliaLargaActiva || (ahora < alertaHasta);

  if (estado == FALLA) {
    mostrar(FALLA);
  } else if (hayAnomalia) {
    if (ahora - ultimoParpadeo >= PARPADEO_MS) {
      ultimoParpadeo = ahora;
      parpadeoEncendido = !parpadeoEncendido;
      if (parpadeoEncendido) color(1, 1, 0);  // amarillo
      else                   color(0, 0, 0);  // apagado
    }
  } else {
    mostrar(estado);
  }
}

void dispararAlerta(const char* motivo) {
  alertaHasta = millis() + ALERTA_MS;
  Serial.print(">>> ANOMALIA: ");
  Serial.println(motivo);
}

// Cuenta un suceso raro; al llegar a 4 dentro de la ventana, dispara la anomalía
void registrarSucesoRaro(unsigned long ahora) {
  // descartar sucesos que ya salieron de la ventana
  int k = 0;
  for (int i = 0; i < nSucesos; i++) {
    if (ahora - tSucesos[i] <= VENTANA_MS) tSucesos[k++] = tSucesos[i];
  }
  nSucesos = k;

  tSucesos[nSucesos++] = ahora;
  Serial.print("Suceso raro ");
  Serial.print(nSucesos);
  Serial.print("/");
  Serial.println(SUCESOS_PARA_ANOMALIA);

  if (nSucesos >= SUCESOS_PARA_ANOMALIA) {
    dispararAlerta("4 sucesos raros en la ventana");
    nSucesos = 0;   // reinicia el conteo
  }
}

// Una lectura en cm; devuelve -1 si no hay eco
float leerUna() {
  digitalWrite(TRIG, LOW);  delayMicroseconds(2);
  digitalWrite(TRIG, HIGH); delayMicroseconds(10);
  digitalWrite(TRIG, LOW);
  long dur = pulseIn(ECHO, HIGH, 30000);
  if (dur == 0) return -1;
  return dur * 0.0343 / 2.0;
}

// Mediana de las lecturas válidas; devuelve -1 si el sensor no responde.
float medianaMuestras() {
  int n = cantidadMuestras;
  if (n < 3) return -1;

  for (int i = 0; i < n - 1; i++) {
    for (int j = i + 1; j < n; j++) {
      if (muestras[j] < muestras[i]) {
        float temporal = muestras[i];
        muestras[i] = muestras[j];
        muestras[j] = temporal;
      }
    }
  }
  return muestras[n / 2];
}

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

  int confirmacionesNecesarias =
      (nuevo == FALLA) ? CONFIRMACIONES_FALLA : CONFIRMACIONES;

  if (cuenta >= confirmacionesNecesarias) {
    unsigned long ahora = millis();
    unsigned long durMs = ahora - inicioEstado;
    Estado anterior = estado;

    Serial.print("Cambio -> ");
    Serial.print(nuevo == LIBRE ? "LIBRE" : nuevo == OCUPADO ? "OCUPADO" : "FALLA");
    Serial.print(" | duración del estado anterior: ");
    Serial.print(durMs / 1000.0, 1);
    Serial.println(" s");

    estado = nuevo;
    inicioEstado = ahora;
    cuenta = 0;
    anomaliaLargaActiva = false;  // al cambiar de estado se termina la alerta larga

    // Suceso raro: estuvo ocupado muy poco tiempo y se fue
    if (anterior == OCUPADO && nuevo == LIBRE && durMs < DUR_CORTA_MS) {
      Serial.print("Ocupación de ");
      Serial.print(durMs / 1000.0, 1);
      Serial.println(" s (muy corta)");
      registrarSucesoRaro(ahora);
    }

    mostrar(estado);
  }

  Serial.print("dist: "); Serial.println(d);
}

void setup() {
  Serial.begin(115200);
  pinMode(TRIG, OUTPUT); pinMode(ECHO, INPUT);
  pinMode(R, OUTPUT); pinMode(G, OUTPUT); pinMode(B, OUTPUT);
  mostrar(LIBRE);
  inicioEstado = millis();
}

void loop() {
  unsigned long ahora = millis();

  // Anomalía larga: sigue ocupado pasado el límite
  if (estado == OCUPADO && !anomaliaLargaActiva && (ahora - inicioEstado) > DUR_LARGA_MS) {
    anomaliaLargaActiva = true;
    Serial.println(">>> ANOMALIA: ocupación MUY LARGA");
  }

  actualizarLED();  // va antes del return para que el parpadeo no se congele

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
    cantidadMuestras = 0;
    intentosMuestras = 0;
  }
}