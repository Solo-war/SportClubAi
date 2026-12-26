export async function api(path, { method = 'GET', body, headers } = {}) {
  const response = await fetch('/api/v1' + path, {
    method,
    headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
  }).catch(() => {
    throw new Error('Не удалось связаться с сервером. Проверьте соединение и повторите.')
  })
  const data = await response.json().catch(() => null)
  if (!response.ok || data === null) {
    const fallback = response.status === 429
      ? 'Слишком много попыток входа. Повторите позже.'
      : 'Сервис временно недоступен'
    throw Object.assign(new Error(data?.error?.message ?? fallback), {
      status: response.status,
      code: data?.error?.code,
      fields: data?.error?.field_errors ?? [],
    })
  }
  return data
}

export const questionnairePath = '/clients/me/questionnaire'

export function clearSessionState() {
  for (const key of Object.keys(sessionStorage)) {
    if (key.startsWith('sportclubai.')) sessionStorage.removeItem(key)
  }
}
