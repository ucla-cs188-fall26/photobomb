const SESSION_KEY = 'photobomb.session'
let sessionRequest

async function request(path, { method = 'GET', body } = {}) {
  const json = body !== undefined && !(body instanceof FormData)
  let response
  try {
    response = await fetch(path, {
      method,
      headers: json ? { 'Content-Type': 'application/json' } : undefined,
      body: json ? JSON.stringify(body) : body,
    })
  } catch (error) {
    throw new Error('Could not reach the photo server. Check that the backend is running.', { cause: error })
  }

  if (response.status === 204) return
  const data = await response.json().catch(() => null)
  if (!response.ok || data === null) {
    const message = typeof data?.detail === 'string' ? data.detail : 'The photo server could not complete the request.'
    throw Object.assign(new Error(message), { status: response.status })
  }
  return data
}

async function loadSession() {
  const savedId = localStorage.getItem(SESSION_KEY)
  if (savedId) {
    try {
      return await sessionApi(savedId)
    } catch (error) {
      if (error.status !== 404) throw error
    }
  }
  const session = await request('/api/sessions', { method: 'POST' })
  localStorage.setItem(SESSION_KEY, session.id)
  return session
}

export function getSession() {
  if (!sessionRequest) {
    sessionRequest = loadSession().finally(() => { sessionRequest = undefined })
  }
  return sessionRequest
}

export function sessionApi(sessionId, path = '', options) {
  return request(`/api/sessions/${encodeURIComponent(sessionId)}${path}`, options)
}
