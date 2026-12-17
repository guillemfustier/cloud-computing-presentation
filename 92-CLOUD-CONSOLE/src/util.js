// Utilidades comunes de la consola (App.jsx y Training.jsx)
import { useEffect } from 'react'

export const cls = (...c) => c.filter(Boolean).join(' ')
export const pick = (o, ...keys) => { for (const k of keys) if (o?.[k] != null) return o[k]; return undefined }
export const pct = (a, b) => (b ? Math.min(100, Math.round((a / b) * 100)) : 0)
// Repite load() cada `ms` desde que termina la anterior: con setInterval, si el servidor tarda más
// que el intervalo, las peticiones se acumulan
export function usePoll(load, ms) {
  useEffect(() => {
    let alive = true, timer
    const tick = async () => { await load(); if (alive) timer = setTimeout(tick, ms) }
    tick()
    return () => { alive = false; clearTimeout(timer) }
  }, [load, ms])
}
