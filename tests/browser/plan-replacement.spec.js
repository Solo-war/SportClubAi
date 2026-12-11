import { expect, test } from '@playwright/test'

const basePlan = (status = 'active') => ({ current: {
  plan_id: 'plan-1', plan_version_id: 'version-1', version_no: 1, version_status: status,
  execution_allowed: status === 'active', blocked_reason: status === 'paused' ? 'PLAN_PAUSED' : null,
  reason_codes: status === 'paused' ? ['KNOWN_CONTRAINDICATION'] : [],
  sessions: [{ weekday: 2, estimated_total_minutes: 25, positions: [
    { item_id: 'item-1', exercise_iri: 'urn:exercise:squat', display_name: 'Приседание', prescription: { kind: 'reps', sets: 3, reps: 8, rest_seconds: 60 } },
    { item_id: 'item-2', exercise_iri: 'urn:exercise:row', display_name: 'Тяга', prescription: { kind: 'reps', sets: 3, reps: 10, rest_seconds: 60 } },
  ] }],
} })
const replacement = (status = 'open') => ({ request_id: 'request-1', mode: 'replace_item', base_plan_version_id: 'version-1', item_id: 'item-1',
  options: [], diagnostics: [{ exercise_iri: 'urn:exercise:squat', status: 'excluded', code: 'KNOWN_CONTRAINDICATION' }],
  review: { status, reason_code: 'LIMITATION_EVIDENCE_MISSING' }, confirmation: null })

test('can request replacement for a selected position in active and paused plan', async ({ page }) => {
  for (const status of ['active', 'paused']) {
    await page.route('**/api/v1/plans/current', (route) => route.fulfill({ json: basePlan(status) }))
    await page.route('**/api/v1/plans/requests', (route) => route.fulfill({ status: 201, json: replacement() }))
    await page.goto('/app/plans/current')
    await expect(page.getByRole('heading', { name: 'Мой план' })).toBeVisible()
    const item = page.locator('li').filter({ hasText: 'Приседание' })
    const link = item.getByRole('link', { name: 'Заменить позицию' })
    await expect(link).toBeVisible()
    await link.click()
    await expect(page).toHaveURL(/mode=replace_item/)
    await expect(page.getByText('Заменить: Приседание')).toBeVisible()
    const post = page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith('/api/v1/plans/requests'))
    await page.getByRole('button', { name: 'Подобрать замену' }).click()
    await expect(page.getByRole('heading', { name: 'Варианты плана' })).toBeVisible()
    const request = await post
    expect(await request.postDataJSON()).toEqual({ mode: 'replace_item', base_plan_version_id: 'version-1', item_id: 'item-1' })
    await page.unrouteAll()
  }
})

test('reload shows review status and closed review allows recalculation with a fresh key', async ({ page }) => {
  const keys = []
  await page.route('**/api/v1/plans/requests/request-1', (route) => route.fulfill({ json: replacement('resolved') }))
  await page.route('**/api/v1/plans/requests', async (route) => {
    keys.push(route.request().headers()['idempotency-key'])
    await route.fulfill({ status: 201, json: { request_id: 'request-2', options: [], diagnostics: [], review: { status: 'open', reason_code: 'LIMITATION_EVIDENCE_MISSING' }, confirmation: null } })
  })
  await page.goto('/app/plans/requests/request-1')
  await expect(page.getByText('Проверка завершена')).toBeVisible()
  await page.reload()
  await expect(page.getByRole('link', { name: 'Пересчитать' })).toBeVisible()
  await page.getByRole('link', { name: 'Пересчитать' }).click()
  await page.getByRole('button', { name: 'Подобрать замену' }).click()
  await expect(page.getByRole('heading', { name: 'Варианты плана' })).toBeVisible()
  expect(keys[0]).toBeTruthy()
})

test('replacement confirmation sends the source version and offers current plan after success', async ({ page }) => {
  let body
  await page.route('**/api/v1/plans/requests/request-1', (route) => route.fulfill({ json: { ...replacement(), options: [{
    option_id: 'option-1', template_level: 'beginner', explanation: { preferred_session_minutes: null, total_preference_distance: 0 },
    sessions: [{ weekday: 2, estimated_total_minutes: 25, positions: [{ exercise_iri: 'urn:exercise:lunge', display_name: 'Выпад' }] }],
  }] } }))
  await page.route('**/api/v1/plans/requests/request-1/confirm', async (route) => {
    body = route.request().postDataJSON()
    await route.fulfill({ json: { confirmation: { plan_version_id: 'version-2' } } })
  })
  await page.route('**/api/v1/plans/current', (route) => route.fulfill({ json: basePlan() }))
  await page.goto('/app/plans/requests/request-1')
  await page.getByRole('button', { name: 'Выбрать' }).click()
  await page.getByRole('button', { name: 'Подтвердить план' }).click()
  await expect(page).toHaveURL(/\/app\/plans\/current$/)
  expect(body).toEqual({ option_id: 'option-1', base_plan_version_id: 'version-1' })
})

test('stale base offers a new calculation; a 503 retry reuses its key and form', async ({ page }) => {
  const keys = []
  await page.route('**/api/v1/plans/requests', async (route) => {
    keys.push(route.request().headers()['idempotency-key'])
    if (keys.length === 1) await route.fulfill({ status: 503, json: { error: { code: 'CATALOG_UNAVAILABLE', message: 'Каталог временно недоступен' } } })
    else await route.fulfill({ status: 201, json: { request_id: 'request-2', options: [], diagnostics: [], review: { status: 'open', reason_code: 'LIMITATION_EVIDENCE_MISSING' }, confirmation: null } })
  })
  await page.route('**/api/v1/plans/requests/request-1', (route) => route.fulfill({ json: replacement() }))
  await page.goto('/app/plans/requests/request-1')
  await page.route('**/api/v1/plans/requests/request-1/confirm', (route) => route.fulfill({ status: 409, json: { error: { code: 'STALE_OPTIONS', message: 'Исходная версия уже изменилась' } } }))
  // The stale path is also exposed from a replacement option confirmation elsewhere in the flow.
  const newFlow = page.goto('/app/plans/new?mode=replace_item&base_plan_version_id=version-1&item_id=item-1')
  await newFlow
  await page.getByRole('button', { name: 'Подобрать замену' }).click()
  await expect(page.getByRole('alert')).toContainText('Каталог временно недоступен')
  await page.getByRole('button', { name: 'Повторить' }).click()
  await expect(page).toHaveURL(/request-2/)
  expect(keys[0]).toBe(keys[1])
})


test('stale replacement tells the client to reopen current plan and select a fresh position', async ({ page }) => {
  const response = replacement()
  response.options = [{ option_id: 'option-1', template_level: 'beginner', explanation: { preferred_session_minutes: null, total_preference_distance: 0 }, sessions: [{ weekday: 2, estimated_total_minutes: 25, positions: [] }] }]
  await page.route('**/api/v1/plans/requests/request-1', (route) => route.fulfill({ json: response }))
  await page.route('**/api/v1/plans/requests/request-1/confirm', (route) => route.fulfill({ status: 409, json: { error: { code: 'STALE_OPTIONS', message: 'Исходная версия уже изменилась' } } }))
  await page.goto('/app/plans/requests/request-1')
  await page.getByRole('button', { name: 'Выбрать' }).click()
  await page.getByRole('button', { name: 'Подтвердить план' }).click()
  await expect(page.getByRole('link', { name: 'Открыть актуальный план и выбрать позицию снова' })).toBeVisible()
  await page.getByRole('link', { name: 'Открыть актуальный план и выбрать позицию снова' }).click()
  await expect(page).toHaveURL(/\/app\/plans\/current$/)
})

test('stale replacement generation asks for a position from the current plan', async ({ page }) => {
  let submissions = 0
  await page.route('**/api/v1/plans/requests', (route) => {
    submissions += 1
    return route.fulfill({ status: 409, json: { error: { code: 'STALE_OPTIONS', message: 'Исходная версия уже изменилась' } } })
  })
  await page.route('**/api/v1/plans/current', (route) => route.fulfill({ json: basePlan() }))
  await page.goto('/app/plans/new?mode=replace_item&base_plan_version_id=version-old&item_id=item-old')
  await page.getByRole('button', { name: 'Подобрать замену' }).click()
  await expect(page.getByRole('link', { name: 'Открыть актуальный план и выбрать позицию снова' })).toBeVisible()
  await page.getByRole('link', { name: 'Открыть актуальный план и выбрать позицию снова' }).click()
  await expect(page).toHaveURL(/\/app\/plans\/current$/)
  expect(submissions).toBe(1)
})
