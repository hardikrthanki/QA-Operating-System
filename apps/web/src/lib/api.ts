// On this PC the UI talks to the gateway directly. When opened through a link
// (tunnel), it uses /gateway on the same site, which Vite forwards to the gateway.
const onThisPc = typeof window === 'undefined' || ['127.0.0.1', 'localhost'].includes(window.location.hostname)
export const API = import.meta.env.VITE_API_URL || (onThisPc ? 'http://127.0.0.1:8000' : '/gateway')

function formatErrorDetail(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const msgs = detail.map(item => (item && typeof item === 'object' && 'msg' in item ? String((item as { msg: unknown }).msg) : JSON.stringify(item)))
    return msgs.join('; ') || fallback
  }
  if (detail && typeof detail === 'object') return JSON.stringify(detail)
  return fallback
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, init)
  const contentType = response.headers.get('content-type') || ''
  const data = contentType.includes('application/json') ? await response.json() : await response.text()
  if (!response.ok) throw new Error(typeof data === 'object' && data?.detail ? formatErrorDetail(data.detail, `Request failed (${response.status})`) : `Request failed (${response.status})`)
  return data as T
}

export async function downloadFile(path: string, fallbackName: string) {
  const response = await fetch(`${API}${path}`)
  if (!response.ok) {
    const contentType = response.headers.get('content-type') || ''
    const data = contentType.includes('application/json') ? await response.json() : await response.text()
    throw new Error(typeof data === 'object' && data?.detail ? data.detail : `Download failed (${response.status})`)
  }
  const blob = await response.blob()
  const header = response.headers.get('content-disposition') || ''
  const match = header.match(/filename="([^"]+)"/)
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = match?.[1] || fallbackName
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
