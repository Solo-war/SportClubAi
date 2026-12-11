import { expect, test } from '@playwright/test'

test('staff login uses session role and staff can resolve then request a recalculation', async ({ page }) => {
  const calls = []
  await page.route('**/api/v1/auth/login', (route) => route.fulfill({ json: { role: 'staff' } }))
  await page.route('**/api/v1/staff/training/reviews?*', (route) => route.fulfill({ json: { items: [{
    review_request_id: 'review-1', review_revision: 3, status: 'open', client_id: 'client-1', first_request_id: 'request-1', mode: 'replace_item',
    base_plan_version_id: 'version-1', item_id: 'item-1', reason_codes: ['LIMITATION_EVIDENCE_MISSING'], candidate_iris: ['urn:exercise:lunge'], limitation_iris: ['urn:limit:knee'],
  }], has_more: false } }))
  await page.route('**/api/v1/staff/training/reviews/review-1/resolve', async (route) => {
    calls.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() })
    await route.fulfill({ json: { review_request_id: 'review-1', review_revision: 4, status: 'resolved', outcome: 'candidate_evidence_confirmed', recalculation_required: true } })
  })
  await page.route('**/api/v1/staff/training/clients/client-1/plan-requests', async (route) => {
    calls.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() })
    await route.fulfill({ status: 201, json: { request_id: 'request-2', mode: 'replace_item', options: [], diagnostics: [], review: { status: 'resolved', reason_code: 'LIMITATION_EVIDENCE_MISSING' }, confirmation: null } })
  })
  await page.goto('/app/login')
  await page.getByLabel('Логин').fill('coach')
  await page.getByLabel('Пароль').fill('password')
  await page.getByRole('button', { name: 'Войти' }).click()
  await expect(page).toHaveURL(/\/staff\/training\/reviews$/)
  await expect(page.getByText('urn:exercise:lunge')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Сохранить решение' })).toBeDisabled()
  await page.getByLabel('Решение').selectOption('candidate_evidence_confirmed')
  await page.getByLabel('Подтверждённое упражнение').selectOption('urn:exercise:lunge')
  await page.getByLabel('Заметка для аудита').fill('Проверил ограничения клиента')
  await expect(page.getByRole('button', { name: 'Сохранить решение' })).toBeDisabled()
  await page.getByLabel('Подтверждённые ограничения').selectOption(['urn:limit:knee'])
  await page.getByRole('button', { name: 'Сохранить решение' }).click()
  await expect(page.getByRole('button', { name: 'Пересчитать для клиента' })).toBeVisible()
  await page.getByRole('button', { name: 'Пересчитать для клиента' }).click()
  await expect(page.getByRole('heading', { name: 'Варианты для клиента' })).toBeVisible()
  expect(page.getByRole('button', { name: 'Подтвердить план' })).toHaveCount(0)
  expect(calls[0].body).toMatchObject({ expected_review_revision: 3, outcome: 'candidate_evidence_confirmed', exercise_iri: 'urn:exercise:lunge', covered_limitation_iris: ['urn:limit:knee'] })
  expect(calls[1].body).toEqual({ mode: 'replace_item', base_plan_version_id: 'version-1', item_id: 'item-1' })
  await expect(page.getByText('/app/plans/requests/request-2')).toBeVisible()
})

test('staff review repeats same action key after 503 and prevents duplicate submission while waiting', async ({ page }) => {
  const keys = []
  await page.addInitScript(() => { sessionStorage.setItem('sportclubai.role', 'staff') })
  await page.route('**/api/v1/staff/training/reviews?*', (route) => route.fulfill({ json: { items: [{
    review_request_id: 'review-1', review_revision: 3, status: 'open', client_id: 'client-1', first_request_id: 'request-1', mode: 'new_plan',
    base_plan_version_id: null, item_id: null, reason_codes: ['CATALOG_NOT_VERIFIED'], candidate_iris: [], limitation_iris: [],
  }], has_more: false } }))
  await page.route('**/api/v1/staff/training/reviews/review-1/resolve', async (route) => {
    keys.push(route.request().headers()['idempotency-key'])
    if (keys.length === 1) await route.fulfill({ status: 503, json: { error: { code: 'TEMPORARY_FAILURE', message: 'Сервис временно недоступен' } } })
    else await route.fulfill({ json: { review_request_id: 'review-1', review_revision: 4, status: 'resolved', outcome: 'changes_required', recalculation_required: false } })
  })
  await page.goto('/staff/training/reviews')
  await page.getByLabel('Заметка для аудита').fill('Нужно уточнить анкету')
  await page.getByRole('button', { name: 'Сохранить решение' }).click()
  await expect(page.getByRole('alert')).toContainText('Сервис временно недоступен')
  expect(await page.evaluate(() => JSON.stringify({ ...sessionStorage }))).not.toContain('Нужно уточнить анкету')
  await page.getByRole('button', { name: 'Повторить действие' }).click()
  await expect.poll(() => keys.length).toBe(2)
  await expect(page.getByRole('button', { name: 'Сохранить решение' })).toHaveCount(0)
  expect(keys[0]).toBeTruthy()
  expect(keys[0]).toBe(keys[1])
})

test('resolved review can be recovered after a lost reply and page reload, then recalculated', async ({ page }) => {
  let resolved = false
  let calculations = 0
  await page.addInitScript(() => { sessionStorage.setItem('sportclubai.role', 'staff') })
  await page.route('**/api/v1/staff/training/reviews?*', (route) => {
    const status = new URL(route.request().url()).searchParams.get('status')
    const show = status === (resolved ? 'resolved' : 'open')
    return route.fulfill({ json: { items: show ? [{
      review_request_id: 'review-lost', review_revision: resolved ? 2 : 1, status: resolved ? 'resolved' : 'open',
      client_id: 'client-lost', first_request_id: 'request-old', mode: 'replace_item',
      base_plan_version_id: 'version-old', item_id: 'item-old', reason_codes: ['LIMITATION_EVIDENCE_MISSING'],
      candidate_iris: ['urn:exercise:lunge'], limitation_iris: ['urn:limit:knee'],
    }] : [], has_more: false } })
  })
  await page.route('**/api/v1/staff/training/reviews/review-lost/resolve', (route) => {
    resolved = true
    return route.fulfill({ status: 503, json: { error: { code: 'TEMPORARY_FAILURE', message: 'Ответ потерян' } } })
  })
  await page.route('**/api/v1/staff/training/clients/client-lost/plan-requests', (route) => {
    calculations += 1
    return route.fulfill({ status: 201, json: { request_id: 'request-recovered', mode: 'replace_item', options: [], diagnostics: [], review: null, confirmation: null } })
  })
  await page.goto('/staff/training/reviews')
  await page.getByLabel('Заметка для аудита').fill('Покрытие проверено')
  await page.getByRole('button', { name: 'Сохранить решение' }).click()
  await expect(page.getByRole('alert')).toContainText('Ответ потерян')
  await page.reload()
  await page.getByRole('button', { name: 'Завершённые' }).click()
  await expect(page.getByText('review-lost')).toBeVisible()
  await page.getByRole('button', { name: 'Пересчитать для клиента' }).click()
  await expect(page.getByText('Запрос request-recovered')).toBeVisible()
  expect(calculations).toBe(1)
})

test('staff recalculation retry keeps the request link and idempotency key after 503', async ({ page }) => {
  const keys = []
  await page.addInitScript(() => { sessionStorage.setItem('sportclubai.role', 'staff') })
  await page.route('**/api/v1/staff/training/reviews?*', (route) => route.fulfill({ json: { items: [{
    review_request_id: 'review-2', review_revision: 1, status: 'open', client_id: 'client-2', first_request_id: 'request-old', mode: 'replace_item',
    base_plan_version_id: 'version-2', item_id: 'item-4', reason_codes: ['LIMITATION_EVIDENCE_MISSING'], candidate_iris: [], limitation_iris: [],
  }], has_more: false } }))
  await page.route('**/api/v1/staff/training/reviews/review-2/resolve', (route) => route.fulfill({ json: {
    review_request_id: 'review-2', review_revision: 2, status: 'resolved', outcome: 'changes_required', recalculation_required: true,
  } }))
  await page.route('**/api/v1/staff/training/clients/client-2/plan-requests', async (route) => {
    keys.push(route.request().headers()['idempotency-key'])
    if (keys.length === 1) await route.fulfill({ status: 503, json: { error: { code: 'TEMPORARY_FAILURE', message: 'Расчёт временно недоступен' } } })
    else await route.fulfill({ status: 201, json: { request_id: 'request-new', mode: 'replace_item', options: [], diagnostics: [], review: { status: 'resolved', reason_code: 'LIMITATION_EVIDENCE_MISSING' }, confirmation: null } })
  })
  await page.goto('/staff/training/reviews')
  await page.getByLabel('Заметка для аудита').fill('Нужно уточнить анкету')
  await page.getByRole('button', { name: 'Сохранить решение' }).click()
  await page.getByRole('button', { name: 'Пересчитать для клиента' }).click()
  await expect(page.getByRole('alert')).toContainText('Расчёт временно недоступен')
  await expect(page.getByRole('button', { name: 'Сохранить решение' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Пересчитать для клиента' }).click()
  await expect(page.getByText('Запрос request-new')).toBeVisible()
  expect(keys[0]).toBeTruthy()
  expect(keys[0]).toBe(keys[1])
})
