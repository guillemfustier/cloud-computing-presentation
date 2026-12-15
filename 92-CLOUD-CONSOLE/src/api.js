// Cliente mínimo del puente FastAPI. Siempre envía la cookie poc_user.
export const BASE = '' // mismo origen: Vite hace de proxy hacia el puente

export async function api(path, { method = 'GET', body } = {}) {
  const res = await fetch(BASE + path, {
    method,
    credentials: 'include',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    let msg = res.statusText
    try { const j = await res.json(); msg = j.detail || j.message || msg } catch { /* sin cuerpo */ }
    const err = new Error(msg)
    err.status = res.status
    throw err
  }
  const text = await res.text()
  return text ? JSON.parse(text) : {}
}
