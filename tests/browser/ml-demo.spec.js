import { expect, test } from '@playwright/test'

const asOf = '2026-12-15T10:00:00Z'

function prediction(value, status = 'ready') {
  return {
    status,
    value,
    model_version: status === 'ready' ? 'synthetic-v1' : null,
    as_of: asOf,
    data_source: 'synthetic_v1',
  }
}

function client(id, cluster, risk, saved = true) {
  return {
    client_id: `00000000-0000-4000-8000-${String(id).padStart(12, '0')}`,
    visit_status: 'has_visits',
    last_visited_at: '2026-12-12T10:00:00Z',
    days_absent: 3,
    current_status: 'active',
    previous_status: null,
    is_returning: false,
    returning_since: null,
    early_signal: false,
    risk_score: saved ? 0.25 : null,
    risk_source: saved ? 'manual_prior' : null,
    risk_model_version: saved ? 'manual_prior_v1' : null,
    risk_updated_at: saved ? '2026-12-12T10:05:00Z' : null,
    enabled_channels: ['inbox'],
    ml_prediction: { cluster, risk },
  }
}

async function openList(page, items) {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))
  await page.route('**/api/v1/staff/engagement/campaigns', (route) => route.fulfill({ json: { items: [] } }))
  await page.route('**/api/v1/staff/engagement/clients', (route) => route.fulfill({ json: { items } }))
  await page.goto('/staff/engagement/campaigns')
  return page.getByRole('article')
}

test('100 клиентов видят учебную группу и прогноз отдельно от сохранённой оценки', async ({ page }) => {
  const items = Array.from({ length: 100 }, (_, i) => client(i, prediction(i % 3), prediction(0.625)))
  const cards = await openList(page, items)
  await expect(cards).toHaveCount(100)
  for (const i of [0, 1, 2, 99]) {
    const card = cards.nth(i)
    await expect(card.getByText(`Группа ${i % 3 + 1}`, { exact: true })).toBeVisible()
    await expect(card).toContainText('Учебный прогноз ML')
    await expect(card).toContainText('синтетических данных')
    await expect(card).toContainText('30 дней')
    await expect(card).toContainText('62,5 %')
    await expect(card).toContainText('15.12.2026')
    await expect(card).toContainText('0.2500')
    await expect(card.getByLabel(/Начальный риск/)).toHaveValue('0.25')
  }
})

test('сбой одной модели сохраняет другой результат, при нехватке истории нет выдуманных чисел', async ({ page }) => {
  const missing = prediction(null, 'model_unavailable')
  const insufficient = prediction(null, 'insufficient_history')
  const offline = prediction(null, 'history_unavailable')
  const cards = await openList(page, [
    client(1, prediction(2), missing),
    client(2, missing, prediction(0)),
    client(3, insufficient, insufficient, false),
    client(4, offline, offline),
  ])
  await expect(cards.nth(0)).toContainText('Группа 3')
  await expect(cards.nth(0)).toContainText('Модель недоступна')
  await expect(cards.nth(0)).toContainText('Сохранённая оценка')
  await expect(cards.nth(0)).toContainText('0.2500')
  await expect(cards.nth(0)).toContainText('manual_prior')
  await expect(cards.nth(0)).toContainText('12.12.2026')
  await expect(cards.nth(1)).toContainText('Модель недоступна')
  await expect(cards.nth(1)).toContainText('0 %')
  await expect(cards.nth(2)).toContainText('Недостаточно истории')
  await expect(cards.nth(2)).toContainText('Оценка недоступна')
  await expect(cards.nth(2)).not.toContainText(/Группа [123]|%/)
  await expect(cards.nth(3)).toContainText('История временно недоступна')
  await expect(cards.nth(3)).toContainText('0.2500')
})

test('происхождение клиента отдельно от происхождения модели', async ({ page }) => {
  const synthetic = { ...client(1, prediction(0), prediction(0.5)), data_origin: 'synthetic_v1' }
  const unknown = client(2, prediction(1), prediction(0.5))
  const cards = await openList(page, [synthetic, unknown])
  await expect(cards.nth(0).getByText('Учебный клиент', { exact: true })).toBeVisible()
  await expect(cards.nth(1).getByText('Учебный клиент', { exact: true })).toHaveCount(0)
  await expect(cards.nth(1)).toContainText('Модели обучены на синтетических данных')
})
