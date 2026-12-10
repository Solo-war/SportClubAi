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
    throw Object.assign(new Error(data?.error?.message ?? 'Сервис временно недоступен'), {
      status: response.status,
      code: data?.error?.code,
      fields: data?.error?.field_errors ?? [],
    })
  }
  return data
}

export const questionnairePath = '/clients/me/questionnaire'
