import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity, ArrowUpRight, CarFront, ChevronDown, Clock3, CloudOff, CloudRain, LayoutDashboard,
  ParkingSquare, Radio, Sun, TriangleAlert, Waves,
} from 'lucide-react'
import './styles.css'

type PuestoId = 'p1' | 'p2'
type Estado = 'libre' | 'ocupado' | 'falla' | 'desconocido'
type Puesto = { puesto_id: PuestoId; estado: Estado; ultimo_evento: string | null }
type Clima = { lluvia: boolean | null; ultimo_evento: string | null }
type Sesion = {
  id: number; puesto_id: PuestoId; contexto: 'seco' | 'lluvia'
  inicio: string; fin: string; duracion_s: number; completa: boolean
}
type Alerta = {
  fecha: string; puesto_id: PuestoId; contexto: 'seco' | 'lluvia'
  motivo: 'ocupacion_prolongada' | 'rafaga'; valor: number; umbral: number
}
type Historial = 'sesiones' | 'alertas'
type Vista = 'general' | Historial | 'graficos'
type Filtro = PuestoId | ''

const ids: PuestoId[] = ['p1', 'p2']
const etiquetas: Record<Estado, string> = {
  libre: 'Libre', ocupado: 'Ocupado', falla: 'Falla', desconocido: 'Sin confirmar',
}
const grafanaUrl = new URL(window.location.origin)
grafanaUrl.port = import.meta.env.VITE_GRAFANA_PORT || '3000'
const rutaDashboard = import.meta.env.VITE_GRAFANA_DASHBOARD_PATH
const dashboardUrl = new URL(grafanaUrl)
dashboardUrl.pathname = rutaDashboard || '/dashboards'
if (rutaDashboard) dashboardUrl.searchParams.set('kiosk', '1')
const hora = new Intl.DateTimeFormat('es-CO', {
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  timeZone: 'America/Bogota',
})
const fechaHora = new Intl.DateTimeFormat('es-CO', {
  day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit',
  second: '2-digit', hourCycle: 'h23', timeZone: 'America/Bogota',
})
const numero = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 2 })
const navegacion = [
  { id: 'general', texto: 'Vista general', Icono: LayoutDashboard },
  { id: 'sesiones', texto: 'Sesiones', Icono: Clock3 },
  { id: 'alertas', texto: 'Alertas', Icono: TriangleAlert },
  { id: 'graficos', texto: 'Gráficos', Icono: Activity },
] as const

async function leer<T>(url: string, signal: AbortSignal): Promise<T> {
  const respuesta = await fetch(url, { signal, headers: { Accept: 'application/json' } })
  if (!respuesta.ok) throw new Error(`HTTP ${respuesta.status}`)
  return respuesta.json() as Promise<T>
}

function usePuestos() {
  const [puestos, setPuestos] = useState<Puesto[]>([])
  const [clima, setClima] = useState<Clima>({ lluvia: null, ultimo_evento: null })
  const [conexion, setConexion] = useState<'conectando' | 'vivo' | 'reconectando'>('conectando')

  useEffect(() => {
    let activo = true
    let socket: WebSocket | undefined
    let espera: number | undefined
    let respaldo: AbortController | undefined

    function conectar() {
      const url = new URL('/ws/puestos', window.location.href)
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
      socket = new WebSocket(url)

      socket.onmessage = ({ data }) => {
        if (!activo) return
        const mensaje = JSON.parse(data) as { tipo: string; puestos: Puesto[]; clima?: Clima }
        if (mensaje.tipo === 'puestos' && Array.isArray(mensaje.puestos)) {
          respaldo?.abort()
          setPuestos(mensaje.puestos)
          if (mensaje.clima) setClima(mensaje.clima)
          setConexion('vivo')
        }
      }
      socket.onclose = () => {
        if (!activo) return
        setConexion('reconectando')
        respaldo?.abort()
        const intento = new AbortController()
        respaldo = intento
        void leer<Puesto[]>('/api/puestos', intento.signal).then((datos) => {
          if (activo && !intento.signal.aborted) setPuestos(datos)
        }).catch(() => {
          // Se conserva el último estado visible mientras se restablece la conexión.
        })
        void leer<Clima>('/api/clima', intento.signal).then((datos) => {
          if (activo && !intento.signal.aborted) setClima(datos)
        }).catch(() => {
          if (activo && !intento.signal.aborted) setClima({ lluvia: null, ultimo_evento: null })
        })
        espera = window.setTimeout(conectar, 1_500)
      }
    }

    conectar()
    return () => {
      activo = false
      window.clearTimeout(espera)
      respaldo?.abort()
      socket?.close()
    }
  }, [])

  return { puestos, conexion, clima }
}

function useHistorial(tipo: Historial, puesto: Filtro) {
  const clave = `${tipo}:${puesto}`
  const [resultado, setResultado] = useState<{ clave: string; filas: Sesion[] | Alerta[] }>({
    clave: '', filas: [],
  })
  const [fallo, setFallo] = useState('')
  useEffect(() => {
    const parametros = new URLSearchParams({ limite: '30' })
    if (puesto) parametros.set('puesto_id', puesto)
    if (tipo === 'alertas') parametros.set('horas', '24')
    const cancelar = new AbortController()
    let espera: number | undefined

    async function actualizar() {
      try {
        const filas = await leer<Sesion[] | Alerta[]>(`/api/${tipo}?${parametros}`, cancelar.signal)
        if (!cancelar.signal.aborted) {
          setResultado({ clave, filas })
          setFallo('')
        }
      } catch {
        if (!cancelar.signal.aborted) setFallo(clave)
      } finally {
        if (!cancelar.signal.aborted) espera = window.setTimeout(actualizar, 5_000)
      }
    }
    void actualizar()
    return () => {
      cancelar.abort()
      window.clearTimeout(espera)
    }
  }, [clave, puesto, tipo])

  return {
    filas: resultado.clave === clave ? resultado.filas : [],
    cargando: resultado.clave !== clave && fallo !== clave,
    error: fallo === clave,
  }
}

function TarjetaPuesto({ puesto }: { puesto: Puesto }) {
  const { puesto_id, estado, ultimo_evento } = puesto
  return (
    <article className={`puesto ${estado}`}>
      <div className="puesto-cabecera">
        <span className="puesto-icono"><ParkingSquare size={20} aria-hidden /></span>
        <div><span className="tipo-puesto">Puesto</span><h3>{puesto_id.toUpperCase()}</h3></div>
        <span className="pildora estado"><i />{etiquetas[estado]}</span>
      </div>
      <div className="plano" aria-hidden="true">
        <div className="via"><span /><span /><span /><span /><span /></div>
        <div className="bahia">
          {estado === 'ocupado'
            ? <CarFront size={44} strokeWidth={1.2} />
            : <span className="bahia-letra">{estado === 'falla' ? '!' : 'P'}</span>}
        </div>
        <div className="via"><span /><span /><span /><span /><span /></div>
      </div>
      <div className="puesto-pie">
        <span><Clock3 size={13} aria-hidden /> Último cambio</span>
        <strong>{ultimo_evento ? hora.format(new Date(ultimo_evento)) : 'Sin registro'}</strong>
      </div>
    </article>
  )
}

function ClimaRegistro({ contexto }: { contexto: Sesion['contexto'] }) {
  const Icono = contexto === 'lluvia' ? CloudRain : Sun
  return (
    <span className={`clima-registro ${contexto}`}>
      <Icono size={14} aria-hidden />
      {contexto === 'lluvia' ? 'Lluvia' : 'Seco'}
    </span>
  )
}

function HistorialPanel({ tipo, alCambiar, resumen }: {
  tipo: Historial; alCambiar: (tipo: Historial) => void; resumen: boolean
}) {
  const [puesto, setPuesto] = useState<Filtro>('')
  const { filas, cargando, error } = useHistorial(tipo, puesto)
  const sesiones = tipo === 'sesiones'
  return (
    <section className="historial" aria-labelledby="titulo-historial">
      <header className="historial-cabecera">
        <div>
          <h2 id="titulo-historial">{resumen ? 'Actividad reciente' : sesiones ? 'Historial de sesiones' : 'Registro de alertas'}</h2>
          <p>{sesiones ? 'Entradas, salidas y duración por puesto.' : 'Ocupaciones prolongadas y ráfagas de las últimas 24 horas.'}</p>
        </div>
        <label className="selector">
          <span className="sr-only">Filtrar por puesto</span>
          <select value={puesto} onChange={(evento) => setPuesto(evento.target.value as Filtro)}>
            <option value="">Todos los puestos</option>
            <option value="p1">Puesto P1</option>
            <option value="p2">Puesto P2</option>
          </select>
          <ChevronDown size={14} aria-hidden />
        </label>
      </header>

      {resumen && (
        <div className="pestanas" aria-label="Tipo de actividad">
          <button type="button" aria-pressed={sesiones} onClick={() => alCambiar('sesiones')}>
            <Clock3 size={15} aria-hidden /> Sesiones
          </button>
          <button type="button" aria-pressed={!sesiones} onClick={() => alCambiar('alertas')}>
            <TriangleAlert size={15} aria-hidden /> Alertas
          </button>
        </div>
      )}

      {error && <p className="mensaje error" role="status">No se pudo actualizar el historial. Se reintentará automáticamente.</p>}
      {cargando ? <p className="mensaje" role="status">Cargando historial…</p>
        : filas.length === 0 ? (!error && <p className="mensaje">No hay {tipo} para este filtro.</p>)
        : <div className="tabla-scroll">
          <table>
            <caption className="sr-only">{sesiones ? 'Sesiones de ocupación' : 'Alertas registradas'}</caption>
            {sesiones ? <>
              <thead><tr><th>Puesto</th><th>Entrada</th><th>Salida</th><th>Duración</th><th>Clima</th><th>Estado</th></tr></thead>
              <tbody>{(filas as Sesion[]).map((fila) => <tr key={fila.id}>
                <td><span className={`identificador ${fila.puesto_id}`}>{fila.puesto_id.toUpperCase()}</span></td>
                <td><time dateTime={fila.inicio}>{fechaHora.format(new Date(fila.inicio))}</time></td>
                <td><time dateTime={fila.fin}>{fechaHora.format(new Date(fila.fin))}</time></td>
                <td className="valor">{numero.format(fila.duracion_s)} s</td>
                <td><ClimaRegistro contexto={fila.contexto} /></td>
                <td><span className={`pildora sesion ${fila.completa ? 'completa' : 'interrumpida'}`}><i />
                  {fila.completa ? 'Completa' : 'Interrumpida'}
                </span></td>
              </tr>)}</tbody>
            </> : <>
              <thead><tr><th>Puesto</th><th>Hora</th><th>Motivo</th><th>Clima</th><th>Valor</th><th>Umbral</th></tr></thead>
              <tbody>{(filas as Alerta[]).map((fila) => {
                const rafaga = fila.motivo === 'rafaga'
                const unidad = rafaga ? ' cambios' : ' s'
                return <tr key={`${fila.puesto_id}-${fila.fecha}-${fila.motivo}`}>
                  <td><span className={`identificador ${fila.puesto_id}`}>{fila.puesto_id.toUpperCase()}</span></td>
                  <td><time dateTime={fila.fecha}>{fechaHora.format(new Date(fila.fecha))}</time></td>
                  <td><span className="motivo">{rafaga ? 'Ráfaga de cambios' : 'Ocupación prolongada'}</span></td>
                  <td><ClimaRegistro contexto={fila.contexto} /></td>
                  <td className="valor">{numero.format(fila.valor)}{unidad}</td>
                  <td>{numero.format(fila.umbral)}{unidad}</td>
                </tr>
              })}</tbody>
            </>}
          </table>
        </div>}
    </section>
  )
}

function App() {
  const [vista, setVista] = useState<Vista>('general')
  const [historial, setHistorial] = useState<Historial>('sesiones')
  const { puestos, conexion, clima } = usePuestos()
  const ClimaIcono = clima.lluvia === null ? CloudOff : clima.lluvia ? CloudRain : Sun
  const general = vista === 'general'
  const graficos = vista === 'graficos'
  const libres = puestos.filter((puesto) => puesto.estado === 'libre').length
  const ocupados = puestos.filter((puesto) => puesto.estado === 'ocupado').length
  return (
    <div className="aplicacion">
      <aside className="sidebar">
        <a href="/" className="marca">
          <span className="marca-icono"><ParkingSquare size={25} strokeWidth={2.3} aria-hidden /></span>
          <span><strong>Parqueadero</strong><small>Panel operativo</small></span>
        </a>
        <nav aria-label="Secciones" className="menu">
          {navegacion.map(({ id, Icono, texto }) => (
            <button type="button" key={id} aria-current={vista === id ? 'page' : undefined} onClick={() => setVista(id)}>
              <Icono size={17} aria-hidden />{texto}
            </button>
          ))}
        </nav>
        <a className="grafana" href={grafanaUrl.href} target="_blank" rel="noreferrer">
          <Activity size={17} aria-hidden /><span>Grafana</span><ArrowUpRight size={15} aria-hidden />
        </a>
      </aside>

      <main className={`contenido${graficos ? " contenido-graficos" : ""}`}>
        <header className="cabecera">
          <div>
            <h1>{navegacion.find(({ id }) => id === vista)?.texto}</h1>
            <p>{general ? 'Ocupación y actividad del parqueadero en tiempo real.'
              : vista === 'sesiones' ? 'Consulta la duración de las ocupaciones por puesto.'
                : graficos ? 'Ocupación, duración de las sesiones y alertas por puesto.'
                  : 'Revisa las anomalías detectadas por el sistema.'}</p>
          </div>
          <div className="indicadores">
            <span className={`clima ${clima.lluvia === true ? 'lloviendo' : ''}`} role="status"
              title={clima.ultimo_evento ? `Última lectura: ${hora.format(new Date(clima.ultimo_evento))}` : undefined}>
              <ClimaIcono size={15} aria-hidden />
              {clima.lluvia === null ? 'Lluvia · Sin señal' : clima.lluvia ? 'Lloviendo' : 'Seco'}
            </span>
            <span className={`conexion ${conexion}`} role="status">
              <Radio size={14} aria-hidden />
              {conexion === 'vivo' ? 'En vivo' : conexion === 'conectando' ? 'Conectando…' : 'Reconectando…'}
            </span>
          </div>
        </header>

        {general && <section className="ocupacion" aria-labelledby="titulo-puestos">
          <div className="seccion-cabecera">
            <h2 id="titulo-puestos">Puestos</h2>
            <div className="totales">
              <span><i className="punto-libre" /> {libres} libres</span>
              <span><i className="punto-ocupado" /> {ocupados} ocupados</span>
            </div>
          </div>
          <div className="puestos">
            {ids.map((puesto_id) => <TarjetaPuesto key={puesto_id}
              puesto={puestos.find((puesto) => puesto.puesto_id === puesto_id)
                ?? { puesto_id, estado: 'desconocido', ultimo_evento: null }} />)}
          </div>
        </section>}

        {graficos ? (
          <iframe className="dashboard-grafana" title="Gráficos del parqueadero" src={dashboardUrl.href} allowFullScreen />
        ) : (
          <HistorialPanel key={vista} tipo={general ? historial : vista} alCambiar={setHistorial} resumen={general} />
        )}
        <footer><Waves size={15} aria-hidden /> Parqueadero inteligente</footer>
      </main>
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
