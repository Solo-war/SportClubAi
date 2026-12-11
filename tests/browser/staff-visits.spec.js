import { expect, test } from '@playwright/test'

const client = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'

test('distinguishes inaccessible client from empty visits', async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))
  let accessible = false
  await page.route('**/api/v1/staff/training/clients/*/visits?*', route => accessible
    ? route.fulfill({ json: { items: [], has_more: false, last_visited_at: null } })
    : route.fulfill({ status: 404, json: { error: { code: 'NOT_FOUND', message: 'Клиент недоступен' } } }))
  await page.goto('/staff/training/visits')
  await page.getByLabel('UUID клиента').fill(client)
  await page.getByRole('button', { name: 'Найти посещения' }).click()
  await expect(page.getByRole('alert')).toContainText('Клиент недоступен')
  accessible = true
  await page.getByRole('button', { name: 'Найти посещения' }).click()
  await expect(page.getByText('У клиента пока нет подтверждённых посещений')).toBeVisible()
})

test('retries the same visit after 503 and blocks a second click', async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))
  const calls = []
  let visits = []
  await page.route('**/api/v1/staff/training/clients/*/visits?*', route => route.fulfill({ json: { items: visits, has_more: false, last_visited_at: visits[0]?.visited_at ?? null } }))
  await page.route('**/api/v1/staff/training/clients/*/visits', async route => {
    calls.push({ body: route.request().postDataJSON(), key: route.request().headers()['idempotency-key'] })
    if (calls.length === 1) return route.fulfill({ status: 503, json: { error: { code: 'TEMPORARY_FAILURE', message: 'Сервис временно недоступен' } } })
    visits = [{ visit_id: 'visit-1', client_id: client, visited_at: calls[0].body.visited_at, recorded_at: '2026-01-02T10:00:00+00:00' }]
    return route.fulfill({ status: 201, json: visits[0] })
  })
  await page.goto('/staff/training/visits')
  await page.getByLabel('UUID клиента').fill(client)
  await page.getByRole('button', { name: 'Найти посещения' }).click()
  await page.getByLabel('Дата и время посещения').fill('2026-01-02T10:00')
  await page.getByRole('button', { name: 'Подтвердить посещение' }).dblclick()
  await expect(page.getByRole('alert')).toContainText('Сервис временно недоступен')
  expect(calls).toHaveLength(1)
  await page.getByRole('button', { name: 'Повторить подтверждение' }).click()
  await expect(page.getByText('Последнее посещение')).toBeVisible()
  expect(calls).toHaveLength(2)
  expect(calls[0]).toEqual(calls[1])
})

test('keeps server ordering and pagination after a backdated visit', async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))
  const visits = Array.from({ length: 21 }, (_, index) => ({ visit_id: `visit-${index}`, client_id: client, visited_at: new Date(Date.UTC(2026, 0, 30 - index, 10)).toISOString(), recorded_at: '2026-02-01T10:00:00Z' }))
  const offsets = []
  await page.route('**/api/v1/staff/training/clients/*/visits?*', route => {
    const offset = Number(new URL(route.request().url()).searchParams.get('offset'))
    offsets.push(offset)
    return route.fulfill({ json: { items: visits.slice(offset, offset + 20), has_more: offset + 20 < visits.length, last_visited_at: visits[0].visited_at } })
  })
  await page.route('**/api/v1/staff/training/clients/*/visits', route => {
    const saved = { visit_id: 'backdated', client_id: client, visited_at: route.request().postDataJSON().visited_at, recorded_at: '2026-02-01T10:00:00Z' }
    visits.push(saved)
    return route.fulfill({ status: 201, json: saved })
  })
  await page.goto('/staff/training/visits')
  await page.getByLabel('UUID клиента').fill(client)
  await page.getByRole('button', { name: 'Найти посещения' }).click()
  await page.getByLabel('Дата и время посещения').fill('2025-12-01T10:00')
  await page.getByRole('button', { name: 'Подтвердить посещение' }).click()
  await page.getByRole('button', { name: 'Загрузить ещё' }).click()
  await expect(page.locator('section li')).toHaveCount(22)
  expect(offsets).toEqual([0, 0, 20])
})

test('changing the client UUID hides the previous confirmation and targets only the newly loaded client', async ({ page }) => {
  const other = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
  const posted = []
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))
  await page.route('**/api/v1/staff/training/clients/*/visits?*', route => route.fulfill({ json: { items: [], has_more: false, last_visited_at: null } }))
  await page.route('**/api/v1/staff/training/clients/*/visits', route => {
    posted.push(new URL(route.request().url()).pathname)
    return route.fulfill({ status: 201, json: { visit_id: 'visit-new', client_id: other, visited_at: route.request().postDataJSON().visited_at, recorded_at: '2026-01-02T10:00:00Z' } })
  })
  await page.goto('/staff/training/visits')
  await page.getByLabel('UUID клиента').fill(client)
  await page.getByRole('button', { name: 'Найти посещения' }).click()
  await expect(page.getByText(`Клиент: ${client}`)).toBeVisible()
  await page.getByLabel('UUID клиента').fill(other)
  await expect(page.getByRole('button', { name: 'Подтвердить посещение' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Найти посещения' }).click()
  await expect(page.getByText(`Клиент: ${other}`)).toBeVisible()
  await page.getByLabel('Дата и время посещения').fill('2026-01-02T10:00')
  await page.getByRole('button', { name: 'Подтвердить посещение' }).click()
  expect(posted).toEqual([`/api/v1/staff/training/clients/${other}/visits`])
})
