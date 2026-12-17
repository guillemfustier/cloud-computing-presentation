// Vista Entrenamientos: lanzar, seguir y controlar trabajos de entrenamiento (93-TRAINING).
// Puente: /api/trainings → simcloud-api /trainings (dueño) → orquestador /jobs (learner + N actores)
import { useCallback, useEffect, useState } from 'react'
import { BrainCircuit, Download, Gauge, Minus, Pause, Play, Plus, Square, Timer, Target } from 'lucide-react'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from './api'
import * as demo from './demo'
import { Card, Kpi } from './ui'
import { cls, pct, usePoll } from './util'

const LIVE = ['queued', 'running', 'evaluating', 'paused']
const STATUS = {
  queued: ['En cola', 'bg-slate-500/20 text-slate-300'], running: ['Entrenando', 'bg-emerald-500/20 text-emerald-300'],
  evaluating: ['Evaluando', 'bg-cyan-500/20 text-cyan-300'], paused: ['Pausado', 'bg-amber-500/20 text-amber-300'],
  completed: ['Terminado', 'bg-indigo-500/20 text-indigo-300'], stopped: ['Detenido', 'bg-slate-500/20 text-slate-400'],
  failed: ['Fallido', 'bg-rose-500/20 text-rose-300'], done: ['Terminado', 'bg-indigo-500/20 text-indigo-300'],
}
const STEPS = [1e6, 3e6, 5e6, 10e6]
const fmtSteps = (n) => (n >= 1e6 ? `${+(n / 1e6).toFixed(1)} M` : `${Math.round(n / 1e3)} k`)
const fmtTime = (s) => (s == null ? '—' : s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`)
const tip = { contentStyle: { background: '#0d1424', border: '1px solid #1c2740' } }

function Badge({ status }) {
  const [label, c] = STATUS[status] || [status, 'bg-slate-500/20 text-slate-300']
  return <span className={cls('rounded px-2 py-0.5 text-xs', c)}>{label}</span>
}

/* Formulario: entorno, actores y pasos. Los actores reservan 1 CPU cada uno; el learner, los suyos. */
function NewTraining({ envs, onStart, msg }) {
  const [envId, setEnvId] = useState('')
  const env = envs.find((e) => e.id === envId) || envs[0]
  const t = env?.training
  const [actors, setActors] = useState(t?.default_actors ?? 4)
  const [steps, setSteps] = useState(t?.default_steps ?? 3e6)
  const choose = (id) => {
    const nt = envs.find((e) => e.id === id)?.training
    setEnvId(id)
    if (nt) { setActors(nt.default_actors); setSteps(nt.default_steps) }
  }
  if (!env) return <Card className="text-sm text-slate-400">No hay entornos de entrenamiento en el servidor.</Card>
  const cpus = (t.learner?.cpus || 0) + actors * (env.resources?.cpus || 1)
  const ram = (t.learner?.memory_mb || 0) + actors * (env.resources?.memory_mb || 0)
  return (
    <Card>
      <div className="mb-3 flex items-center gap-2 font-medium"><BrainCircuit size={16} className="text-cyan-400" />Nuevo entrenamiento</div>
      <div className="grid gap-4 md:grid-cols-[1.4fr_1fr_1fr]">
        <div>
          <select value={env.id} onChange={(e) => choose(e.target.value)} className="mb-2 w-full rounded-lg border border-edge bg-ink px-3 py-2 text-sm outline-none focus:border-cyan-400">
            {envs.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </select>
          <p className="text-sm text-slate-400">{env.description}</p>
        </div>
        <div>
          <div className="mb-1 flex justify-between text-xs text-slate-400"><span>Actores (simuladores en paralelo)</span><span className="text-slate-200">{actors}</span></div>
          <input type="range" min="1" max={t.max_actors} value={actors} onChange={(e) => setActors(+e.target.value)} className="w-full accent-cyan-400" />
          <div className="mt-3 mb-1 text-xs text-slate-400">Pasos de experiencia</div>
          <div className="flex gap-1">{STEPS.filter((s) => s <= t.max_steps).map((s) => (
            <button key={s} onClick={() => setSteps(s)} className={cls('flex-1 rounded border px-2 py-1 text-xs', steps === s ? 'border-cyan-400 bg-cyan-500/20 text-cyan-200' : 'border-edge text-slate-400')}>{fmtSteps(s)}</button>))}</div>
        </div>
        <div className="flex flex-col justify-between">
          <div className="grid grid-cols-3 gap-2 text-center text-xs">
            {[['Algoritmo', t.algorithm], ['CPU', cpus], ['RAM GB', (ram / 1024).toFixed(1)]].map(([l, v]) => <div key={l} className="rounded bg-slate-800 p-2"><div className="text-base">{v}</div>{l}</div>)}
          </div>
          <button onClick={() => onStart(env.id, actors, steps)} className="mt-3 flex items-center justify-center gap-1 rounded-lg bg-gradient-to-r from-emerald-500 to-cyan-500 py-2 font-medium text-slate-900"><Play size={14} />Entrenar</button>
        </div>
      </div>
      {msg && <div className="mt-3 text-sm text-amber-300">{msg}</div>}
    </Card>
  )
}

/* Un entrenamiento: estado, controles, curva de aprendizaje, velocidad y resultado */
function Detail({ tr, demoMode, onAction, maxActors }) {
  const job = tr.job || {}
  const p = job.progress || {}
  const s = job.sessions || {}
  const hist = (job.history || []).map((h) => ({ ...h, pasos: +(h.env_steps / 1e6).toFixed(2), exito: h.success_rate == null ? null : Math.round(h.success_rate * 100) }))
  const live = LIVE.includes(tr.status)
  const total = job.total_steps || tr.steps
  const r = job.result
  const btn = 'flex items-center gap-1 rounded-lg border border-edge px-3 py-1.5 text-sm disabled:opacity-40'
  return (
    <div className="space-y-4">
      <Card className="flex flex-wrap items-center gap-2">
        <div className="mr-auto">
          <div className="flex items-center gap-2 font-medium">{tr.env} <Badge status={tr.status} /></div>
          <div className="text-xs text-slate-400">#{tr.id} · {tr.algorithm} · learner {s.learner || '—'} · {s.actors_running ?? 0} actores en marcha{s.actors_starting ? ` (+${s.actors_starting} arrancando)` : ''}</div>
          {tr.error && <div className="text-xs text-rose-400">{tr.error}</div>}
        </div>
        {live && tr.status !== 'paused' && tr.status !== 'evaluating' && (
          <div className="flex items-center gap-1 rounded-lg border border-edge px-2 py-1 text-sm">
            <button onClick={() => onAction('scale', Math.max(1, (tr.actors || 1) - 1))} disabled={(tr.actors || 1) <= 1} aria-label="Un actor menos" title="Un actor menos" className="disabled:opacity-40"><Minus size={14} /></button>
            <span className="w-24 text-center">{tr.actors} actores</span>
            <button onClick={() => onAction('scale', Math.min(maxActors, (tr.actors || 1) + 1))} disabled={(tr.actors || 1) >= maxActors} aria-label="Un actor más" title="Un actor más" className="disabled:opacity-40"><Plus size={14} /></button>
          </div>)}
        {(tr.status === 'running' || tr.status === 'queued') && <button onClick={() => onAction('pause')} className={btn}><Pause size={14} />Pausar</button>}
        {tr.status === 'paused' && <button onClick={() => onAction('resume')} className={btn}><Play size={14} />Reanudar</button>}
        {live && <button onClick={() => onAction('stop')} className="flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 text-sm"><Square size={14} />Detener</button>}
      </Card>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Kpi icon={Target} label="Éxito (entrenando)" value={p.success_rate == null ? '—' : `${Math.round(p.success_rate * 100)} %`} accent="bg-emerald-500/20 text-emerald-300" />
        <Kpi icon={Gauge} label="Pasos por segundo" value={p.steps_per_s == null ? '—' : Math.round(p.steps_per_s).toLocaleString()} accent="bg-cyan-500/20 text-cyan-300" />
        <Kpi icon={Timer} label="Tiempo entrenando" value={fmtTime(p.wall_s)} accent="bg-indigo-500/20 text-indigo-300" />
        <Kpi icon={BrainCircuit} label="Versión del modelo" value={p.version ?? '—'} accent="bg-amber-500/20 text-amber-300" />
      </div>

      <Card>
        <div className="mb-1 flex justify-between text-xs text-slate-400"><span>{fmtSteps(p.env_steps || 0)} de {fmtSteps(total)} pasos</span><span>{pct(p.env_steps || 0, total)} %</span></div>
        <div className="h-2 rounded bg-slate-800"><div className="h-2 rounded bg-gradient-to-r from-cyan-400 to-emerald-400 transition-all" style={{ width: `${pct(p.env_steps || 0, total)}%` }} /></div>
        {p.wait_s != null && (
          <div className="mt-3 text-xs text-slate-400">
            Cada iteración: <span className="text-cyan-300">{p.wait_s.toFixed(2)} s</span> esperando experiencia de los actores ·{' '}
            <span className="text-indigo-300">{p.train_s.toFixed(2)} s</span> entrenando en el learner
            {p.train_s > p.wait_s && ' — el learner ya es el cuello de botella: más actores apenas acelerarán'}
          </div>)}
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <div className="mb-2 text-sm font-medium">Curva de aprendizaje</div>
          <div className="h-56"><ResponsiveContainer>
            <LineChart data={hist}>
              <CartesianGrid stroke="#1c2740" strokeDasharray="3 3" />
              <XAxis dataKey="pasos" stroke="#64748b" fontSize={10} unit=" M" />
              <YAxis yAxisId="l" stroke="#34d399" fontSize={10} domain={[0, 100]} unit=" %" />
              <YAxis yAxisId="r" orientation="right" stroke="#818cf8" fontSize={10} />
              <Tooltip {...tip} /><Legend wrapperStyle={{ fontSize: 11 }} />
              <Line yAxisId="l" dataKey="exito" name="éxito %" stroke="#34d399" dot={false} isAnimationActive={false} />
              <Line yAxisId="r" dataKey="mean_return" name="recompensa" stroke="#818cf8" dot={false} isAnimationActive={false} />
            </LineChart></ResponsiveContainer></div>
        </Card>
        <Card>
          <div className="mb-2 text-sm font-medium">Velocidad y actores</div>
          <div className="h-56"><ResponsiveContainer>
            <LineChart data={hist}>
              <CartesianGrid stroke="#1c2740" strokeDasharray="3 3" />
              <XAxis dataKey="pasos" stroke="#64748b" fontSize={10} unit=" M" />
              <YAxis yAxisId="l" stroke="#22d3ee" fontSize={10} />
              <YAxis yAxisId="r" orientation="right" stroke="#fbbf24" fontSize={10} allowDecimals={false} />
              <Tooltip {...tip} /><Legend wrapperStyle={{ fontSize: 11 }} />
              <Line yAxisId="l" dataKey="steps_per_s" name="pasos/s" stroke="#22d3ee" dot={false} isAnimationActive={false} />
              <Line yAxisId="r" type="stepAfter" dataKey="actors" name="actores" stroke="#fbbf24" dot={false} isAnimationActive={false} />
            </LineChart></ResponsiveContainer></div>
        </Card>
      </div>

      {r && (
        <Card>
          <div className="mb-3 flex flex-wrap items-center gap-3">
            <div className="mr-auto font-medium">Resultado: modelo v{r.version} con {r.episodes} objetivos nuevos, sin ruido</div>
            {!demoMode && <a href={`/api/trainings/${tr.id}/model`} className="flex items-center gap-1 rounded-lg border border-edge px-3 py-1.5 text-sm"><Download size={14} />Descargar modelo</a>}
          </div>
          <div className="grid gap-4 md:grid-cols-[1fr_2fr]">
            <div className="grid grid-cols-2 gap-2 self-start text-center text-xs">
              <div className="rounded bg-slate-800 p-3"><div className="text-2xl text-emerald-300">{Math.round(r.success_rate * 100)} %</div>éxito</div>
              <div className="rounded bg-slate-800 p-3"><div className="text-2xl">{r.median_final_distance_m != null ? (r.median_final_distance_m * 100).toFixed(1) : '—'} cm</div>distancia final (mediana)</div>
            </div>
            {r.video && !demoMode ? <video src={`/api/trainings/${tr.id}/video`} controls loop className="w-full rounded-lg border border-edge bg-black" />
              : <div className="flex h-40 items-center justify-center rounded-lg border border-edge text-sm text-slate-500">{demoMode ? 'Vídeo del robot (Modo Demo)' : 'Sin vídeo'}</div>}
          </div>
        </Card>)}
      {tr.status === 'evaluating' && <Card className="text-sm text-cyan-300">Entrenamiento terminado: el learner está evaluando el modelo final y grabando el vídeo…</Card>}
    </div>
  )
}

export default function Training({ demoMode }) {
  const [liveEnvs, setLiveEnvs] = useState([])
  const [list, setList] = useState([])
  const [sel, setSel] = useState(null)
  const [detail, setDetail] = useState(null)
  const [msg, setMsg] = useState('')
  const [demoRun, setDemoRun] = useState(null) // {startedAt, actors}

  const envs = demoMode ? [demo.demoTrainingEnv] : liveEnvs
  useEffect(() => {
    if (demoMode) return
    api('/api/trainings/environments').then((r) => setLiveEnvs(r.environments || [])).catch((e) => setMsg(e.message))
  }, [demoMode])

  const load = useCallback(async () => {
    if (demoMode) {
      const d = demoRun ? demo.demoTraining(demoRun.startedAt, demoRun.actors) : null
      setList(d ? [d] : []); setDetail(d); return
    }
    let items = []
    try { items = (await api('/api/trainings')).items || [] } catch (e) { setMsg(e.message) }
    setList(items)
    const id = sel ?? items.slice().reverse().find((t) => LIVE.includes(t.status))?.id ?? items[items.length - 1]?.id
    if (id != null) { try { setDetail(await api(`/api/trainings/${id}`)) } catch { setDetail(null) } } else setDetail(null)
  }, [demoMode, demoRun, sel])
  usePoll(load, 3000)

  const start = async (environment_id, actors, steps) => {
    setMsg('')
    if (demoMode) return setDemoRun({ startedAt: Date.now(), actors })
    try { const t = await api('/api/trainings', { method: 'POST', body: { environment_id, actors, steps } }); setSel(t.id); load() } catch (e) { setMsg(e.message) }
  }
  const act = async (what, actors) => {
    setMsg('')
    if (demoMode) {
      if (what === 'scale') setDemoRun((d) => ({ ...d, actors }))
      if (what === 'stop') setDemoRun(null)
      return
    }
    const id = detail.id
    const req = { pause: [`/api/trainings/${id}/pause`, 'POST'], resume: [`/api/trainings/${id}/resume`, 'POST'], stop: [`/api/trainings/${id}`, 'DELETE'], scale: [`/api/trainings/${id}`, 'PATCH'] }[what]
    try { await api(req[0], { method: req[1], body: what === 'scale' ? { actors } : undefined }); load() } catch (e) { setMsg(e.message) }
  }

  const active = list.some((t) => LIVE.includes(t.status))
  const maxActors = envs.find((e) => e.id === detail?.env)?.training?.max_actors || 8
  return (
    <div className="space-y-4">
      {!active && <NewTraining envs={envs} onStart={start} msg={msg} />}
      {active && msg && <div className="text-sm text-amber-300">{msg}</div>}
      {detail ? <Detail tr={detail} demoMode={demoMode} onAction={act} maxActors={maxActors} />
        : <Card className="text-sm text-slate-400">Todavía no has entrenado nada. Elige actores y pasos y pulsa «Entrenar»: un learner y los actores se reparten el trabajo en el servidor.</Card>}
      {list.length > 0 && (
        <Card>
          <div className="mb-2 font-medium">Mis entrenamientos</div>
          <table className="w-full text-left text-sm"><thead className="text-xs text-slate-400"><tr><th className="py-1">#</th><th>Entorno</th><th>Estado</th><th>Pasos</th><th>Actores</th><th>Éxito</th><th>Inicio</th></tr></thead>
            <tbody>{list.slice().reverse().map((t) => (
              <tr key={t.id} onClick={() => setSel(t.id)} className={cls('cursor-pointer border-t border-edge hover:bg-slate-800/50', detail?.id === t.id && 'bg-slate-800/40')}>
                <td className="py-1 font-mono text-xs">{t.id}</td><td>{t.env}</td><td><Badge status={t.status} /></td><td>{fmtSteps(t.steps)}</td><td>{t.actors ?? '—'}</td>
                <td>{t.successRate == null ? '—' : `${Math.round(t.successRate * 100)} %`}</td><td>{t.createdAt ? new Date(t.createdAt).toLocaleString() : '—'}</td></tr>))}</tbody></table>
        </Card>)}
    </div>
  )
}
