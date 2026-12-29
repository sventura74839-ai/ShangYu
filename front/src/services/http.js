const BASE = '/api'

export async function request(method, path, body = null) {
  const options = {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : {}
  }
  if (body) options.body = JSON.stringify(body)

  const response = await fetch(`${BASE}${path}`, options)
  if (!response.ok) {
    const text = await response.text().catch(() => '')
    let message = text || `HTTP ${response.status}`
    try {
      const payload = JSON.parse(text)
      if (typeof payload.detail === 'string') message = payload.detail
      else if (typeof payload.message === 'string') message = payload.message
    } catch {}
    const error = new Error(message)
    error.status = response.status
    throw error
  }

  const contentType = response.headers.get('content-type') || ''
  return contentType.includes('application/json') ? response.json() : response.text()
}
