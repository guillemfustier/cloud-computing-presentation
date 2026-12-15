import { useCallback, useEffect, useRef, useState } from 'react'
import { Activity, Box, Server, HardDrive, LogOut, Play, RefreshCw, Search, Maximize2, ExternalLink, Clock, Square, Copy, Check, Trash2, Cloud, Cpu, Radio, X, Users as UsersIcon, KeyRound } from 'lucide-react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from './api'
import * as demo from './demo'

const cls = (...c) => c.filter(Boolean).join(' ')
const pick = (o, ...keys) => { for (const k of keys) if (o?.[k] != null) return o[k]; return undefined }
const pct = (a, b) => (b ? Math.min(100, Math.round((a / b) * 100)) : 0)

function Card({ className, children }) {
  return <div className={cls('rounded-xl border border-edge bg-panel p-4', className)}>{children}</div>
}
function Bar({ label, value, color = 'bg-cyan-400' }) {
  return (
    <div className="mb-2">
      <div className="mb-1 flex justify-between text-xs text-slate-400"><span>{label}</span><span>{value}%</span></div>
      <div className="h-2 rounded bg-slate-800"><div className={cls('h-2 rounded transition-all', color, value > 90 && '!bg-rose-500')} style={{ width: `${value}%` }} /></div>
    </div>
  )
}
function Kpi({ icon: Icon, label, value, accent }) {
  return (
    <Card className="flex items-center gap-3">
      <div className={cls('rounded-lg p-2', accent)}><Icon size={20} /></div>
      <div><div className="text-2xl font-semibold">{value ?? '—'}</div><div className="text-xs text-slate-400">{label}</div></div>
    </Card>
  )
}
function CopyBtn({ text }) {
  const [ok, setOk] = useState(false)
  return (
    <button onClick={() => { navigator.clipboard.writeText(text); setOk(true); setTimeout(() => setOk(false), 1500) }}
      className="flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-xs hover:bg-slate-700">
      {ok ? <Check size={14} className="text-emerald-400" /> : <Copy size={14} />}{ok ? 'Copiado' : 'Copiar'}
    </button>
  )
}

/* ---------------- Login / Registro ---------------- */
function Login({ onDone }) {
  const [tab, setTab] = useState('login')
  const [f, setF] = useState({ identifier: '', username: '', email: '', password: '', confirm: '', plan: 'free' })
  const [err, setErr] = useState('')
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })
  const inp = 'mb-3 w-full rounded-lg border border-edge bg-ink px-3 py-2 outline-none focus:border-cyan-400'
  const submit = async (e) => {
    e.preventDefault(); setErr('')
    if (tab === 'register' && f.password !== f.confirm) return setErr('Las contraseñas no coinciden')
    try {
      if (tab === 'login') await api('/api/login', { method: 'POST', body: { identifier: f.identifier, password: f.password } })
      else await api('/api/register', { method: 'POST', body: { username: f.username, email: f.email, password: f.password, plan: f.plan } })
      onDone()
    } catch (x) { setErr(x.message) }
  }
  return (
    <div className="flex h-full items-center justify-center bg-[radial-gradient(ellipse_at_top,#12304a,#070b14_60%)]">
      <form onSubmit={submit} className="w-96 rounded-2xl border border-edge bg-panel/90 p-8 shadow-2xl">
        <div className="mb-5 flex items-center gap-3"><Cloud className="text-cyan-400" size={32} /><div><div className="text-xl font-semibold">Sim Cloud Console</div><div className="text-xs text-slate-400">Simulación robótica y geoespacial en GPU</div></div></div>
        <div className="mb-4 flex rounded-lg bg-ink p-1 text-sm">
          {[['login', 'Iniciar sesión'], ['register', 'Crear cuenta']].map(([k, l]) => (
            <button type="button" key={k} onClick={() => { setTab(k); setErr('') }} className={cls('flex-1 rounded-md py-1.5', tab === k ? 'bg-cyan-500/20 text-cyan-200' : 'text-slate-400')}>{l}</button>))}
        </div>
        {tab === 'login' ? (
          <input autoFocus value={f.identifier} onChange={set('identifier')} placeholder="usuario o email" className={inp} />
        ) : (<>
          <input autoFocus value={f.username} onChange={set('username')} placeholder="usuario" className={inp} />
          <input type="email" value={f.email} onChange={set('email')} placeholder="email" className={inp} />
        </>)}
        <input type="password" value={f.password} onChange={set('password')} placeholder="contraseña" className={inp} />
        {tab === 'register' && (<>
          <input type="password" value={f.confirm} onChange={set('confirm')} placeholder="repite la contraseña" className={inp} />
          <select value={f.plan} onChange={set('plan')} className={inp}>
            <option value="free">Plan Free · 30 min</option><option value="pro">Plan Pro · 2 h + 5 GB</option><option value="enterprise">Plan Enterprise · 8 h + 20 GB</option>
          </select>
        </>)}
        {err && <div className="mb-3 text-sm text-rose-400">{err}</div>}
        <button className="w-full rounded-lg bg-gradient-to-r from-cyan-500 to-indigo-500 py-2 font-medium hover:opacity-90">{tab === 'login' ? 'Entrar' : 'Crear cuenta y entrar'}</button>
      </form>
    </div>
  )
}

/* ---------------- Vista 1: Infraestructura ---------------- */
function Infra({ demoMode }) {
  const [nodes, setNodes] = useState([])
  const [cap, setCap] = useState({})
  const [series, setSeries] = useState([])
  const load = useCallback(async () => {
    let n = [], c = {}
    if (demoMode) { n = demo.demoNodes(); c = demo.demoCapacity } else {
      try { n = (await api('/api/nodes')).items || [] } catch { /* sin nodos */ }
      try { c = (await api('/api/environments')).capacity || {} } catch { /* sin capacidad */ }
    }
    setNodes(n); setCap(c)
    const used = n.reduce((s, x) => s + (x.vram_used_mb || 0), 0)
    const cpu = n.length ? Math.round(n.reduce((s, x) => s + (x.cpu_percent || 0), 0) / n.length) : 0
    setSeries((s) => [...s.slice(-29), { t: new Date().toLocaleTimeString(), vram: Math.round(used / 1024), cpu }])
  }, [demoMode])
  useEffect(() => { setSeries([]); load(); const i = setInterval(load, 3000); return () => clearInterval(i) }, [load])
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Kpi icon={Cpu} label="GPUs libres" value={pick(cap, 'gpus_free', 'free_gpus')} accent="bg-cyan-500/20 text-cyan-300" />
        <Kpi icon={Activity} label="Sesiones activas" value={pick(cap, 'sessions_active', 'active_sessions')} accent="bg-emerald-500/20 text-emerald-300" />
        <Kpi icon={Box} label="Slots disponibles" value={pick(cap, 'slots_available', 'available_slots')} accent="bg-indigo-500/20 text-indigo-300" />
        <Kpi icon={Radio} label="Admisión" value={String(pick(cap, 'admission', 'admission_status') ?? '—')} accent="bg-amber-500/20 text-amber-300" />
      </div>
      <Card>
        <div className="mb-2 text-sm font-medium">VRAM total en uso (GB) y CPU media (%) en tiempo real</div>
        <div className="h-56"><ResponsiveContainer>
          <AreaChart data={series}>
            <CartesianGrid stroke="#1c2740" strokeDasharray="3 3" /><XAxis dataKey="t" stroke="#64748b" fontSize={10} /><YAxis stroke="#64748b" fontSize={10} />
            <Tooltip contentStyle={{ background: '#0d1424', border: '1px solid #1c2740' }} />
            <Area dataKey="vram" stroke="#22d3ee" fill="#22d3ee33" isAnimationActive={false} />
            <Area dataKey="cpu" stroke="#818cf8" fill="#818cf833" isAnimationActive={false} />
          </AreaChart></ResponsiveContainer></div>
      </Card>
      {nodes.length === 0 && <Card className="text-sm text-slate-400">El servidor no ha devuelto nodos. Activa el Modo Demo para la presentación.</Card>}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {nodes.map((n) => (
          <Card key={n.id || n.name}>
            <div className="mb-3 flex items-center justify-between"><div className="flex items-center gap-2 font-medium"><Server size={16} className="text-cyan-400" />{n.name || n.id}</div>
              <span className="rounded bg-emerald-500/20 px-2 text-xs text-emerald-300">{n.status || 'ready'}</span></div>
            <Bar label="VRAM" value={pct(n.vram_used_mb, n.vram_total_mb)} />
            <Bar label="CPU" value={Math.round(n.cpu_percent || 0)} color="bg-indigo-400" />
            <Bar label="RAM" value={pct(n.ram_used_mb, n.ram_total_mb)} color="bg-emerald-400" />
            {n.gpus != null && <div className="mt-2 text-xs text-slate-400">GPUs libres: {n.gpus_free ?? '?'} / {n.gpus}</div>}
          </Card>
        ))}
      </div>
    </div>
  )
}

/* ---------------- Vista 2: Catálogo ---------------- */
function Catalog({ demoMode, plans, plan, onLaunched }) {
  const [envs, setEnvs] = useState([])
  const [cat, setCat] = useState('all')
  const [q, setQ] = useState('')
  const [sel, setSel] = useState(null)
  const [lplan, setLplan] = useState(plan)
  const [msg, setMsg] = useState('')
  const load = useCallback(async () => {
    if (demoMode) return setEnvs(demo.demoEnvs)
    try { setEnvs((await api('/api/environments')).environments || []) } catch (e) { setMsg(e.message) }
  }, [demoMode])
  useEffect(() => { load() }, [load])
  const reload = async () => { try { await api('/api/environments/reload', { method: 'POST' }); setMsg('Catálogo recargado'); load() } catch (e) { setMsg(e.message) } }
  const shown = envs.filter((e) => (cat === 'all' || (cat === 'ros' ? e.ros : !e.ros)) &&
    (e.name + ' ' + e.id + ' ' + (e.tags || []).join(' ')).toLowerCase().includes(q.toLowerCase()))
  const launch = async () => {
    if (demoMode) { onLaunched(demo.demoSession(sel)); return setSel(null) }
    try { await api('/api/session', { method: 'POST', body: { environment_id: sel.id, plan: lplan } }); setSel(null); onLaunched() } catch (e) { setMsg(e.message) }
  }
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        {[['all', 'Todos'], ['ros', 'Robótica & ROS 2'], ['geo', 'Geoinformática']].map(([k, l]) => (
          <button key={k} onClick={() => setCat(k)} className={cls('rounded-full border px-3 py-1 text-sm', cat === k ? 'border-cyan-400 bg-cyan-500/20 text-cyan-200' : 'border-edge text-slate-400')}>{l}</button>))}
        <div className="relative ml-auto"><Search size={14} className="absolute left-2 top-2.5 text-slate-500" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Buscar nombre o tag" className="rounded-lg border border-edge bg-ink py-1.5 pl-7 pr-3 text-sm outline-none focus:border-cyan-400" /></div>
        <button onClick={reload} className="flex items-center gap-1 rounded-lg border border-edge px-3 py-1.5 text-sm hover:bg-slate-800"><RefreshCw size={14} />Recargar Catálogo</button>
      </div>
      {msg && <div className="text-sm text-amber-300">{msg}</div>}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {shown.map((e) => (
          <Card key={e.id} className="flex flex-col">
            <div className="mb-1 flex items-center gap-2 font-medium">{e.ros ? <Box size={16} className="text-indigo-400" /> : <Cloud size={16} className="text-emerald-400" />}{e.name || e.id}</div>
            <p className="mb-2 text-sm text-slate-400">{e.description}</p>
            <div className="mb-2 flex flex-wrap gap-1">{(e.tags || []).map((t) => <span key={t} className="rounded bg-slate-800 px-1.5 py-0.5 text-xs text-slate-300">{t}</span>)}</div>
            {e.ros ? <div className="mb-2 text-xs text-slate-400">ROS 2 {e.ros.distro} · {(e.ros.topics || []).map((t) => t.name).join(', ')}</div>
              : <div className="mb-2 text-xs text-slate-400">Stack: QGIS · GDAL · PyTorch · Jupyter</div>}
            <div className="mt-auto flex items-center justify-between text-xs text-slate-500">
              <span>{e.resources?.cpus} CPU · {Math.round((e.resources?.memory_mb || 0) / 1024)} GB · {Math.round((e.resources?.vram_mb || 0) / 1000)} GB VRAM</span>
              <button onClick={() => { setSel(e); setLplan(plan) }} className="flex items-center gap-1 rounded-lg bg-emerald-500 px-3 py-1 text-sm font-medium text-slate-900 hover:bg-emerald-400"><Play size={14} />Lanzar</button>
            </div>
          </Card>))}
      </div>
      {sel && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70">
          <Card className="w-[28rem]">
            <div className="mb-3 flex justify-between font-medium">Lanzar {sel.name || sel.id}<button onClick={() => setSel(null)}><X size={18} /></button></div>
            <div className="mb-3 grid grid-cols-3 gap-2 text-center text-xs">
              {[['CPU', sel.resources?.cpus], ['RAM MB', sel.resources?.memory_mb], ['VRAM MB', sel.resources?.vram_mb]].map(([l, v]) => <div key={l} className="rounded bg-slate-800 p-2"><div className="text-base">{v}</div>{l}</div>)}
            </div>
            <div className="mb-1 text-xs text-slate-400">Plan</div>
            <select value={lplan} onChange={(e) => setLplan(e.target.value)} className="mb-4 w-full rounded border border-edge bg-ink p-2 text-sm">
              {Object.entries(plans).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
            <button onClick={launch} className="w-full rounded-lg bg-gradient-to-r from-emerald-500 to-cyan-500 py-2 font-medium text-slate-900">Arrancar instancia</button>
          </Card>
        </div>)}
    </div>
  )
}

/* ---------------- Vista 3: Estudio activo ---------------- */
function Studio({ demoMode, demoSess, envs, onEnded }) {
  const [sess, setSess] = useState(null)
  const [url, setUrl] = useState('')
  const [events, setEvents] = useState([])
  const [msg, setMsg] = useState('')
  const frame = useRef(null)
  const load = useCallback(async () => {
    if (demoMode) { setSess(demoSess); setEvents(demo.demoEvents()); return }
    try { setSess((await api('/api/session')).session) } catch { setSess(null) }
    try { setEvents((await api('/api/events')).events || []) } catch { /* sin eventos */ }
  }, [demoMode, demoSess])
  useEffect(() => { load(); const i = setInterval(load, 4000); return () => clearInterval(i) }, [load])
  const open = async () => {
    try { const r = await api('/api/session/desktop', { method: 'POST' }); setUrl(r.url || r.desktop_url || r.access_url || ''); setMsg(r.url ? '' : 'Respuesta sin URL: ' + JSON.stringify(r)) } catch (e) { setMsg(e.message) }
  }
  const extend = async () => { if (demoMode) return setMsg('+15 min (demo)'); try { await api('/api/session/extend', { method: 'POST' }); setMsg('Sesión ampliada 15 min') } catch (e) { setMsg(e.message) } }
  const stop = async () => { if (!demoMode) { try { await api('/api/session', { method: 'DELETE' }) } catch (e) { return setMsg(e.message) } } setUrl(''); setSess(null); onEnded() }
  if (!sess) return <Card className="text-sm text-slate-400">No hay ninguna sesión activa. Lanza un entorno desde el catálogo.</Card>
  const env = envs.find((e) => e.id === sess.environment_id)
  const isRos = sess.ros != null || env?.ros != null
  const z = sess.connections?.zenoh || {}, t = sess.connections?.tunnel || {}
  const zenoh = `ZENOH_CONFIG_OVERRIDE='connect/endpoints=["${z.endpoint || z.url || 'tcp/<host>:7447'}"]' ros2 topic list`
  const tunnel = `cloudflared access tcp --hostname ${t.hostname || '<hostname>'} --url localhost:7447`
  return (
    <div className="space-y-4">
      <Card className="flex flex-wrap items-center gap-2">
        <div className="mr-auto"><div className="font-medium">{sess.environment_id}</div><div className="text-xs text-slate-400">{sess.id} · <span className="text-emerald-400">{sess.status}</span></div></div>
        {!url && <button onClick={open} className="flex items-center gap-1 rounded-lg bg-cyan-500 px-3 py-1.5 text-sm font-medium text-slate-900"><Play size={14} />Abrir escritorio</button>}
        <button onClick={() => frame.current?.requestFullscreen?.()} disabled={!url} className="flex items-center gap-1 rounded-lg border border-edge px-3 py-1.5 text-sm disabled:opacity-40"><Maximize2 size={14} />Pantalla completa</button>
        <button onClick={() => url && window.open(url, '_blank')} disabled={!url} className="flex items-center gap-1 rounded-lg border border-edge px-3 py-1.5 text-sm disabled:opacity-40"><ExternalLink size={14} />Nueva pestaña</button>
        <button onClick={extend} className="flex items-center gap-1 rounded-lg border border-edge px-3 py-1.5 text-sm"><Clock size={14} />+15 min</button>
        <button onClick={stop} className="flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 text-sm"><Square size={14} />Terminar</button>
      </Card>
      {msg && <div className="text-sm text-amber-300">{msg}</div>}
      <div className="h-[28rem] overflow-hidden rounded-xl border border-edge bg-black">
        {url ? <iframe ref={frame} src={url} title="desktop" allow="fullscreen; clipboard-read; clipboard-write; autoplay" className="h-full w-full" />
          : <div className="flex h-full items-center justify-center text-slate-500">{demoMode ? 'Vista previa del escritorio remoto (Modo Demo)' : 'Pulsa «Abrir escritorio» para cargar el visor'}</div>}
      </div>
      {isRos && (
        <Card>
          <div className="mb-3 flex items-center gap-2 font-medium"><Radio size={16} className="text-indigo-400" />Conectividad ROS 2 · Zenoh &amp; Cloudflare Tunnel</div>
          {[['Zenoh', zenoh], ['Cloudflared', tunnel]].map(([l, c]) => (
            <div key={l} className="mb-2 flex items-center gap-2"><span className="w-24 text-xs text-slate-400">{l}</span>
              <code className="flex-1 overflow-x-auto whitespace-nowrap rounded bg-ink p-2 font-mono text-xs text-emerald-300">{c}</code><CopyBtn text={c} /></div>))}
        </Card>)}
      <Card>
        <div className="mb-2 font-medium">Consola de eventos</div>
        <div className="h-44 overflow-y-auto rounded bg-ink p-2 font-mono text-xs">
          {events.length === 0 ? <span className="text-slate-500">Sin eventos todavía…</span> : events.map((e, i) => (
            <div key={i}><span className="text-slate-500">{new Date((e.ts || 0) * 1000).toLocaleTimeString()}</span> <span className="text-cyan-300">{e.type || e.event}</span> <span className="text-slate-300">{e.message || ''}</span></div>))}
        </div>
      </Card>
    </div>
  )
}

/* ---------------- Vista 4: Workspace & telemetría ---------------- */
function Workspace({ demoMode }) {
  const [data, setData] = useState({ ws: null, usage: {}, hist: [] })
  const [confirm, setConfirm] = useState(false)
  const [msg, setMsg] = useState('')
  const load = useCallback(async () => {
    if (demoMode) return setData({ ws: demo.demoSession({}).workspace, usage: demo.demoUsage, hist: demo.demoHistory })
    const get = async (p, f) => { try { return await api(p) } catch { return f } }
    const [s, u, h] = await Promise.all([get('/api/session', {}), get('/api/usage', {}), get('/api/sessions/history', {})])
    setData({ ws: s.workspace, usage: u.totals || u, hist: h.items || [] })
  }, [demoMode])
  useEffect(() => { load() }, [load])
  const wipe = async () => {
    try { if (!demoMode) await api('/api/workspace', { method: 'DELETE' }); setMsg('Workspace eliminado'); setConfirm(false); demoMode ? setData((d) => ({ ...d, ws: { used_mb: 0, quota_mb: 5120 } })) : load() } catch (e) { setMsg(e.message) }
  }
  const used = pick(data.ws, 'used_mb', 'size_mb') ?? 0, quota = pick(data.ws, 'quota_mb', 'workspace_quota_mb') ?? 0
  const u = data.usage || {}
  return (
    <div className="space-y-4">
      <Card>
        <div className="mb-2 flex items-center justify-between"><div className="flex items-center gap-2 font-medium"><HardDrive size={16} className="text-cyan-400" />Almacenamiento persistente</div>
          {!confirm ? <button onClick={() => setConfirm(true)} className="flex items-center gap-1 text-sm text-rose-400"><Trash2 size={14} />Limpiar datos</button>
            : <div className="flex items-center gap-2 text-sm">¿Seguro? Se borrará todo.<button onClick={wipe} className="rounded bg-rose-600 px-2 py-0.5">Sí, borrar</button><button onClick={() => setConfirm(false)} className="text-slate-400">Cancelar</button></div>}</div>
        {data.ws ? <Bar label={`${used} MB de ${quota} MB`} value={pct(used, quota)} /> : <div className="text-sm text-slate-400">Sin workspace guardado (plan Free o aún no creado).</div>}
        {msg && <div className="mt-2 text-sm text-amber-300">{msg}</div>}
      </Card>
      <div className="grid grid-cols-3 gap-4">
        <Kpi icon={Cpu} label="Horas de GPU" value={pick(u, 'gpu_hours')} accent="bg-cyan-500/20 text-cyan-300" />
        <Kpi icon={Activity} label="Horas de CPU" value={pick(u, 'cpu_hours')} accent="bg-indigo-500/20 text-indigo-300" />
        <Kpi icon={Box} label="Sesiones" value={pick(u, 'sessions', 'session_count')} accent="bg-emerald-500/20 text-emerald-300" />
      </div>
      <Card>
        <div className="mb-2 font-medium">Historial de sesiones</div>
        <table className="w-full text-left text-sm"><thead className="text-xs text-slate-400"><tr><th className="py-1">ID</th><th>Entorno</th><th>Estado</th><th>Inicio</th><th>Min</th></tr></thead>
          <tbody>{data.hist.length === 0 && <tr><td colSpan="5" className="py-3 text-slate-500">Sin sesiones terminadas.</td></tr>}
            {data.hist.map((s) => <tr key={s.id} className="border-t border-edge"><td className="py-1 font-mono text-xs">{s.id}</td><td>{s.environment_id}</td><td>{s.status}</td><td>{s.created_at || s.started_at || '—'}</td><td>{s.duration_minutes ?? '—'}</td></tr>)}</tbody></table>
      </Card>
    </div>
  )
}

/* ---------------- Perfil ---------------- */
function Profile({ me, plan, onClose }) {
  const [p, setP] = useState({ current: '', next: '', again: '' })
  const [msg, setMsg] = useState('')
  const inp = 'mb-2 w-full rounded border border-edge bg-ink px-3 py-1.5 text-sm outline-none focus:border-cyan-400'
  const save = async () => {
    if (p.next !== p.again) return setMsg('Las contraseñas nuevas no coinciden')
    try {
      await api('/api/me/password', { method: 'PATCH', body: { current_password: p.current, new_password: p.next } })
      setMsg('Contraseña actualizada'); setP({ current: '', next: '', again: '' })
    } catch (e) { setMsg(e.message) }
  }
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70">
      <Card className="w-[26rem]">
        <div className="mb-3 flex justify-between font-medium">Mi perfil<button onClick={onClose}><X size={18} /></button></div>
        <dl className="mb-4 grid grid-cols-[6rem_1fr] gap-y-1 text-sm">
          <dt className="text-slate-400">Usuario</dt><dd>{me.username}</dd>
          <dt className="text-slate-400">Email</dt><dd>{me.email}</dd>
          <dt className="text-slate-400">Rol</dt><dd><span className={cls('rounded px-2 text-xs', me.role === 'admin' ? 'bg-indigo-500/20 text-indigo-300' : 'bg-slate-800')}>{me.role}</span></dd>
          <dt className="text-slate-400">Plan</dt><dd>{me.plans[plan] || plan}</dd>
        </dl>
        <div className="mb-2 flex items-center gap-2 text-sm font-medium"><KeyRound size={14} className="text-cyan-400" />Cambiar contraseña</div>
        <input type="password" placeholder="contraseña actual" value={p.current} onChange={(e) => setP({ ...p, current: e.target.value })} className={inp} />
        <input type="password" placeholder="nueva contraseña (mín. 8)" value={p.next} onChange={(e) => setP({ ...p, next: e.target.value })} className={inp} />
        <input type="password" placeholder="repite la nueva" value={p.again} onChange={(e) => setP({ ...p, again: e.target.value })} className={inp} />
        {msg && <div className="mb-2 text-sm text-amber-300">{msg}</div>}
        <button onClick={save} className="w-full rounded-lg bg-cyan-500 py-1.5 text-sm font-medium text-slate-900">Guardar contraseña</button>
      </Card>
    </div>
  )
}

/* ---------------- Vista admin: usuarios ---------------- */
function UsersAdmin({ me }) {
  const [users, setUsers] = useState([])
  const [msg, setMsg] = useState('')
  const load = useCallback(async () => {
    try { setUsers((await api('/api/admin/users')).users || []) } catch (e) { setMsg(e.message) }
  }, [])
  useEffect(() => { load() }, [load])
  const patch = async (u, body) => {
    try { await api('/api/admin/users/' + u.user_id, { method: 'PATCH', body }); setMsg(''); load() } catch (e) { setMsg(e.message) }
  }
  const sel = 'rounded border border-edge bg-ink px-2 py-1 text-xs'
  return (
    <Card>
      <div className="mb-3 flex items-center gap-2 font-medium"><UsersIcon size={16} className="text-cyan-400" />Usuarios registrados ({users.length})</div>
      {msg && <div className="mb-2 text-sm text-amber-300">{msg}</div>}
      <div className="overflow-x-auto"><table className="w-full text-left text-sm">
        <thead className="text-xs text-slate-400"><tr><th className="py-1">Usuario</th><th>Email</th><th>Plan</th><th>Rol</th><th>Alta</th><th /></tr></thead>
        <tbody>{users.map((u) => (
          <tr key={u.user_id} className="border-t border-edge">
            <td className="py-1.5">{u.username}<div className="font-mono text-[10px] text-slate-500">{u.user_id}</div></td>
            <td>{u.email}</td>
            <td><select value={u.plan} onChange={(e) => patch(u, { plan: e.target.value })} className={sel}>{Object.keys(me.plans).map((k) => <option key={k}>{k}</option>)}</select></td>
            <td><select value={u.role} disabled={u.user_id === me.user_id} onChange={(e) => patch(u, { role: e.target.value })} className={sel}><option>user</option><option>admin</option></select></td>
            <td className="text-xs text-slate-400">{u.created_at}</td>
            <td>{u.user_id !== me.user_id && <button onClick={() => window.confirm(`¿Eliminar a ${u.username}?`) && patch(u, { delete: true })} className="text-rose-400"><Trash2 size={14} /></button>}</td>
          </tr>))}</tbody></table></div>
    </Card>
  )
}

/* ---------------- Shell ---------------- */
const NAV = [['infra', Server, 'Infraestructura'], ['catalog', Box, 'Catálogo'], ['studio', Activity, 'Estudio activo'], ['ws', HardDrive, 'Workspace']]

export default function App() {
  const [me, setMe] = useState(undefined)
  const [view, setView] = useState('infra')
  const [demoMode, setDemoMode] = useState(false)
  const [demoPlan, setDemoPlan] = useState(null)
  const [profile, setProfile] = useState(false)
  const [demoSess, setDemoSess] = useState(null)
  const check = useCallback(async () => { try { setMe(await api('/api/me')) } catch (e) { setMe(e.status === 401 ? null : { error: e.message }) } }, [])
  useEffect(() => { check() }, [check])
  if (me === undefined) return <div className="p-8 text-slate-400">Cargando…</div>
  if (me === null) return <Login onDone={check} />
  if (me.error) return <div className="p-8 text-rose-400">No se puede contactar con el puente: {me.error}</div>
  const plan = demoMode && demoPlan ? demoPlan : me.plan
  const changePlan = async (p) => {
    if (demoMode) return setDemoPlan(p)  // en demo no se toca la base de datos
    try { await api('/api/me/plan', { method: 'PATCH', body: { plan: p } }); setMe({ ...me, plan: p }) } catch (e) { alert(e.message) }
  }
  const logout = async () => { await api('/api/logout', { method: 'POST' }); setView('infra'); setMe(null) }
  const envs = demoMode ? demo.demoEnvs : []
  const nav = me.role === 'admin' ? [...NAV, ['users', UsersIcon, 'Usuarios']] : NAV
  return (
    <div className="flex h-full">
      <aside className="w-56 shrink-0 border-r border-edge bg-panel p-3">
        <div className="mb-6 flex items-center gap-2 px-2 text-lg font-semibold"><Cloud className="text-cyan-400" />SimCloud</div>
        {nav.map(([k, Icon, l]) => (
          <button key={k} onClick={() => setView(k)} className={cls('mb-1 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm', view === k ? 'bg-cyan-500/15 text-cyan-200' : 'text-slate-400 hover:bg-slate-800')}><Icon size={16} />{l}</button>))}
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-edge bg-panel px-4 py-2">
          <button onClick={() => setDemoMode((d) => !d)} className={cls('rounded-full px-3 py-1 text-xs font-semibold', demoMode ? 'bg-amber-400 text-slate-900' : 'bg-emerald-500/20 text-emerald-300')}>
            {demoMode ? 'MODO DEMO PRESENTACIÓN' : 'MODO LIVE'}</button>
          <div className="ml-auto flex items-center gap-3 text-sm">
            <select value={plan} onChange={(e) => changePlan(e.target.value)} className="rounded border border-edge bg-ink px-2 py-1">{Object.keys(me.plans).map((k) => <option key={k}>{k}</option>)}</select>
            <button onClick={() => setProfile(true)} className="flex items-center gap-1 text-slate-300 hover:text-cyan-300">
              {me.username}{me.role === 'admin' && <span className="rounded bg-indigo-500/20 px-1.5 text-[10px] text-indigo-300">admin</span>}</button>
            <button onClick={logout} title="Cerrar sesión"><LogOut size={16} className="text-slate-400 hover:text-white" /></button>
          </div>
        </header>
        <main className="flex-1 overflow-y-auto p-5">
          {view === 'infra' && <Infra demoMode={demoMode} />}
          {view === 'catalog' && <Catalog demoMode={demoMode} plans={me.plans} plan={plan} onLaunched={(s) => { if (s) setDemoSess(s); setView('studio') }} />}
          {view === 'studio' && <Studio demoMode={demoMode} demoSess={demoSess} envs={envs} onEnded={() => setDemoSess(null)} />}
          {view === 'ws' && <Workspace demoMode={demoMode} />}
          {view === 'users' && me.role === 'admin' && <UsersAdmin me={me} />}
        </main>
      </div>
      {profile && <Profile me={me} plan={plan} onClose={() => setProfile(false)} />}
    </div>
  )
}
