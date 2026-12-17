// Componentes comunes de la consola (App.jsx y Training.jsx)
import { useState } from 'react'
import { Check, Copy } from 'lucide-react'
import { cls } from './util'

export function Card({ className, children }) {
  return <div className={cls('rounded-xl border border-edge bg-panel p-4', className)}>{children}</div>
}
export function Bar({ label, value, color = 'bg-cyan-400' }) {
  return (
    <div className="mb-2">
      <div className="mb-1 flex justify-between text-xs text-slate-400"><span>{label}</span><span>{value}%</span></div>
      <div className="h-2 rounded bg-slate-800"><div className={cls('h-2 rounded transition-all', color, value > 90 && '!bg-rose-500')} style={{ width: `${value}%` }} /></div>
    </div>
  )
}
export function Kpi({ icon: Icon, label, value, accent }) {
  return (
    <Card className="flex items-center gap-3">
      <div className={cls('rounded-lg p-2', accent)}><Icon size={20} /></div>
      <div><div className="text-2xl font-semibold">{value ?? '—'}</div><div className="text-xs text-slate-400">{label}</div></div>
    </Card>
  )
}
export function CopyBtn({ text }) {
  const [ok, setOk] = useState(false)
  return (
    <button onClick={() => { navigator.clipboard.writeText(text); setOk(true); setTimeout(() => setOk(false), 1500) }}
      className="flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-xs hover:bg-slate-700">
      {ok ? <Check size={14} className="text-emerald-400" /> : <Copy size={14} />}{ok ? 'Copiado' : 'Copiar'}
    </button>
  )
}
