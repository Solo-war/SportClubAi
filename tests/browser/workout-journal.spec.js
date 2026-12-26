import { expect, test } from '@playwright/test'

const version = '11111111-1111-4111-8111-111111111111'
const session = '22222222-2222-4222-8222-222222222222'
const item = '33333333-3333-4333-8333-333333333333'

test('records the selected historical session and shows actual results in history', async ({ page }) => {
  const posts = []
  const records = []
  await page.route('**/api/v1/workouts/plan-sessions?*', route => route.fulfill({ json: { items: [{ plan_version_id: version, version_no: 2, published_at: '2026-01-01T10:00:00+00:00', plan_session_id: session, weekday: 1, positions: [{ item_id: item, exercise_iri: 'urn:exercise:squat', display_name: 'Приседание', prescription: { kind: 'reps', sets: 2, reps: 8 } }] }], has_more: false } }))
  await page.route('**/api/v1/workouts?*', route => route.fulfill({ json: { items: records, has_more: false } }))
  await page.route('**/api/v1/workouts', route => {
    const body = route.request().postDataJSON()
    posts.push(body)
    records.unshift({ ...body, workout_id: 'workout-1', recorded_at: '2026-01-02T10:00:00+00:00', version_no: 2, results: [{ ...body.results[0], exercise_iri: 'urn:exercise:squat', display_name: 'Приседание' }] })
    return route.fulfill({ status: 201, json: records[0] })
  })
  await page.goto('/app/workouts')
  await expect(page.getByText('Здесь появятся записи после первой тренировки')).toBeVisible()
  await page.getByLabel('Занятие плана').selectOption(session)
  await page.getByLabel('Начало тренировки').fill('2026-01-02T10:00')
  await page.getByLabel('RPE').fill('0')
  await page.getByLabel('Подходы — Приседание').fill('2')
  await page.getByLabel('Повторения — Приседание').fill('16')
  await page.getByRole('button', { name: 'Сохранить тренировку' }).click()
  await expect(page.getByText('Версия 2', { exact: false }).last()).toBeVisible()
  await page.getByRole('button', { name: 'Подробности тренировки' }).click()
  await expect(page.getByText('Приседание: 2 подхода, 16 повторений')).toBeVisible()
  expect(posts).toHaveLength(1)
  expect(posts[0]).toMatchObject({ plan_version_id: version, plan_session_id: session, rpe: 0, high_fatigue: null, results: [{ item_id: item, completed_sets: 2, reps: 16, duration_seconds: null }] })
  expect(posts[0].started_at).toMatch(/(?:Z|[+-]\d\d:\d\d)$/)
})

test('retries a lost workout response with the same body and key', async ({ page }) => {
  const calls = []
  await page.route('**/api/v1/workouts/plan-sessions?*', route => route.fulfill({ json: { items: [{ plan_version_id: version, version_no: 2, published_at: '2026-01-01T10:00:00+00:00', plan_session_id: session, weekday: 1, positions: [{ item_id: item, exercise_iri: 'urn:exercise:squat', display_name: 'Приседание', prescription: { kind: 'reps', sets: 2, reps: 8 } }] }], has_more: false } }))
  await page.route('**/api/v1/workouts?*', route => route.fulfill({ json: { items: [], has_more: false } }))
  await page.route('**/api/v1/workouts', route => {
    calls.push({ body: route.request().postDataJSON(), key: route.request().headers()['idempotency-key'] })
    if (calls.length === 1) return route.fulfill({ status: 503, json: { error: { code: 'TEMPORARY_FAILURE', message: 'Ответ потерян' } } })
    return route.fulfill({ status: 200, json: { ...calls[0].body, workout_id: 'workout-1', recorded_at: '2026-01-02T10:00:00+00:00', version_no: 2, results: [{ ...calls[0].body.results[0], display_name: 'Приседание', exercise_iri: 'urn:exercise:squat' }] } })
  })
  await page.goto('/app/workouts')
  await page.getByLabel('Занятие плана').selectOption(session)
  await page.getByLabel('Начало тренировки').fill('2026-01-02T10:00')
  await page.getByLabel('Сильная усталость').selectOption('false')
  await page.getByLabel('Подходы — Приседание').fill('2')
  await page.getByLabel('Повторения — Приседание').fill('16')
  await page.getByRole('button', { name: 'Сохранить тренировку' }).click()
  await expect(page.getByRole('alert')).toContainText('Ответ потерян')
  await page.getByRole('button', { name: 'Повторить отправку' }).click()
  await expect(page.getByText('Тренировка сохранена')).toBeVisible()
  expect(calls).toHaveLength(2)
  expect(calls[0]).toEqual(calls[1])
  expect(calls[0].body.high_fatigue).toBe(false)
})

test('keeps separate load errors and retries sessions and history independently', async ({ page }) => {
  let sessionCalls = 0
  let historyCalls = 0
  await page.route('**/api/v1/workouts/plan-sessions?*', route => {
    sessionCalls += 1
    return sessionCalls === 1
      ? route.fulfill({ status: 503, json: { error: { code: 'TEMPORARY_FAILURE', message: 'Не загрузились занятия' } } })
      : route.fulfill({ json: { items: [{ plan_version_id: version, version_no: 2, published_at: '2026-01-01T10:00:00Z', plan_session_id: session, weekday: 1, positions: [] }], has_more: false } })
  })
  await page.route('**/api/v1/workouts?*', route => {
    historyCalls += 1
    return historyCalls === 1
      ? route.fulfill({ status: 503, json: { error: { code: 'TEMPORARY_FAILURE', message: 'Не загрузилась история' } } })
      : route.fulfill({ json: { items: [], has_more: false } })
  })
  await page.goto('/app/workouts')
  await expect(page.getByRole('alert').filter({ hasText: 'Не загрузились занятия' })).toBeVisible()
  await expect(page.getByRole('alert').filter({ hasText: 'Не загрузилась история' })).toBeVisible()
  await expect(page.getByText('Здесь появятся записи после первой тренировки')).toHaveCount(0)
  await page.getByRole('button', { name: 'Повторить загрузку занятий' }).click()
  await expect(page.getByLabel('Занятие плана')).toContainText('Версия 2')
  await expect(page.getByRole('alert').filter({ hasText: 'Не загрузилась история' })).toBeVisible()
  await page.getByRole('button', { name: 'Повторить загрузку истории' }).click()
  await expect(page.getByText('Здесь появятся записи после первой тренировки')).toBeVisible()
  expect([sessionCalls, historyCalls]).toEqual([2, 2])
})

test('rejects a partially filled second exercise instead of dropping it', async ({ page }) => {
  let posts = 0
  await page.route('**/api/v1/workouts/plan-sessions?*', route => route.fulfill({ json: { items: [{ plan_version_id: version, version_no: 2, published_at: '2026-01-01T10:00:00Z', plan_session_id: session, weekday: 1, positions: [
    { item_id: item, exercise_iri: 'urn:exercise:squat', display_name: 'Приседание', prescription: { kind: 'reps', sets: 2, reps: 8 } },
    { item_id: '44444444-4444-4444-8444-444444444444', exercise_iri: 'urn:exercise:lunge', display_name: 'Выпад', prescription: { kind: 'reps', sets: 2, reps: 8 } },
  ] }], has_more: false } }))
  await page.route('**/api/v1/workouts?*', route => route.fulfill({ json: { items: [], has_more: false } }))
  await page.route('**/api/v1/workouts', route => { posts += 1; return route.fulfill({ status: 201, json: {} }) })
  await page.goto('/app/workouts')
  await page.getByLabel('Занятие плана').selectOption(session)
  await page.getByLabel('Начало тренировки').fill('2026-01-02T10:00')
  await page.getByLabel('Подходы — Приседание').fill('2')
  await page.getByLabel('Повторения — Приседание').fill('16')
  await page.getByLabel('Повторения — Выпад').fill('8')
  await page.getByRole('button', { name: 'Сохранить тренировку' }).click()
  await expect(page.getByRole('alert')).toContainText('Заполните подходы и результат')
  expect(posts).toBe(0)
  await expect(page.getByLabel('Повторения — Выпад')).toHaveValue('8')
})

for (const milliseconds of ['120', '123']) test(`default start time keeps seconds after publication (${milliseconds}ms)`, async ({ page }) => {
  await page.clock.install({ time: new Date(`2026-01-02T10:00:45.${milliseconds}Z`) })
  await page.clock.pauseAt(new Date(`2026-01-02T10:00:45.${milliseconds}Z`))
  const published = '2026-01-02T10:00:45.100Z'
  let body
  await page.route('**/api/v1/workouts/plan-sessions?*', route => route.fulfill({ json: { items: [{ plan_version_id: version, version_no: 2, published_at: published, plan_session_id: session, weekday: 1, positions: [{ item_id: item, exercise_iri: 'urn:exercise:squat', display_name: 'Приседание', prescription: { kind: 'reps', sets: 2, reps: 8 } }] }], has_more: false } }))
  await page.route('**/api/v1/workouts?*', route => route.fulfill({ json: { items: [], has_more: false } }))
  await page.route('**/api/v1/workouts', route => {
    body = route.request().postDataJSON()
    return route.fulfill({ status: 201, json: { ...body, workout_id: 'workout-1', recorded_at: '2026-01-02T10:00:45.123Z', version_no: 2, results: [] } })
  })
  await page.goto('/app/workouts')
  await page.getByLabel('Занятие плана').selectOption(session)
  const startValue = await page.getByLabel('Начало тренировки').inputValue()
  expect(new Date(startValue).getTime()).toBeGreaterThanOrEqual(Date.parse(published))
  await page.getByLabel('Подходы — Приседание').fill('2')
  await page.getByLabel('Повторения — Приседание').fill('16')
  await page.getByRole('button', { name: 'Сохранить тренировку' }).click()
  await expect.poll(() => body?.started_at).toBeTruthy()
  expect(Date.parse(body.started_at)).toBeGreaterThanOrEqual(Date.parse(published))
  expect(new Date(body.started_at).getUTCSeconds()).toBe(45)
  expect(new Date(body.started_at).getUTCMilliseconds()).toBe(Number(milliseconds))
})
