import { expect, test } from '@playwright/test'

const workout = { workout_id: 'workout-1', plan_version_id: 'version-1', version_no: 1, started_at: '2026-12-10T10:00:00+07:00', rpe: 8, high_fatigue: false, results: [] }
const option = { option_id: 'option-1', template_level: 'beginner', explanation: { preferred_session_minutes: null, total_preference_distance: 0 }, sessions: [{ weekday: 2, estimated_total_minutes: 25, positions: [{ item_id: 'item-1', exercise_iri: 'urn:exercise:squat', display_name: 'Приседание', prescription: { kind: 'reps', sets: 2, reps: 6, rest_seconds: 60 } }] }] }
const adjustment = { request_id: 'request-1', status: 'options_ready', mode: 'adjust_load', base_plan_version_id: 'version-1', options: [option], diagnostics: [], review: null, confirmation: null, load_adjustment: { policy_version: 'demo-1', workout_id: workout.workout_id, base_version_no: 1, started_at: workout.started_at, rpe: 8, high_fatigue: false, reason_codes: ['HIGH_RPE'], changes: [{ item_id: 'item-1', exercise_iri: 'urn:exercise:squat', display_name: 'Приседание', before: { kind: 'reps', sets: 2, reps: 8, rest_seconds: 60 }, after: { kind: 'reps', sets: 2, reps: 6, rest_seconds: 60 } }] } }

async function journal(page, enabled = true, entry = workout) {
  await page.route('**/api/v1/workouts/plan-sessions?*', route => route.fulfill({ json: { items: [], has_more: false } }))
  await page.route('**/api/v1/workouts?*', route => route.fulfill({ json: { items: [entry], has_more: false, load_adjustment_enabled: enabled } }))
}

test('demo gate exposes review from journal and explains the change before separate confirmation', async ({ page }) => {
  const posts = []
  await journal(page)
  await page.route('**/api/v1/plans/requests', route => { posts.push(route.request().postDataJSON()); return route.fulfill({ status: 201, json: adjustment }) })
  await page.route('**/api/v1/plans/requests/request-1', route => route.fulfill({ json: adjustment }))
  await page.route('**/api/v1/plans/requests/request-1/confirm', route => { posts.push(route.request().postDataJSON()); return route.fulfill({ json: { confirmation: { plan_version_id: 'version-2' } } }) })
  await page.route('**/api/v1/plans/current', route => route.fulfill({ json: { current: null } }))
  await page.goto('/app/workouts')
  await page.getByRole('button', { name: 'Пересмотреть нагрузку' }).click()
  await expect(page).toHaveURL(/\/app\/plans\/requests\/request-1$/)
  expect(posts).toEqual([{ mode: 'adjust_load', workout_id: 'workout-1', base_plan_version_id: 'version-1' }])
  await expect(page.getByText('RPE 8', { exact: false })).toBeVisible()
  await expect(page.getByText('Версия плана 1', { exact: false })).toBeVisible()
  await expect(page.locator('time[datetime="2026-12-10T10:00:00+07:00"]')).toBeVisible()
  await expect(page.getByText('Высокая оценка усилия в записи тренировки.')).toBeVisible()
  await expect(page.getByText('Приседание: 2 подхода · 8 повторений · отдых 60 секунд → 2 подхода · 6 повторений · отдых 60 секунд')).toBeVisible()
  await expect(page.getByText('Учебная политика demo-1')).toBeVisible()
  await page.getByRole('button', { name: 'Выбрать' }).click()
  expect(posts).toHaveLength(1)
  await page.getByRole('button', { name: 'Подтвердить изменение нагрузки' }).click()
  expect(posts[1]).toEqual({ option_id: 'option-1', base_plan_version_id: 'version-1' })
})

test('no admissible adjustment explains the result without offering confirmation', async ({ page }) => {
  const unavailable = { ...adjustment, status: 'no_options', options: [], load_adjustment: { ...adjustment.load_adjustment, reason_codes: ['NO_ADJUSTABLE_LOAD'], changes: [] } }
  await page.route('**/api/v1/plans/requests/request-1', route => route.fulfill({ json: unavailable }))
  await page.goto('/app/plans/requests/request-1')
  await expect(page.getByRole('heading', { name: 'Нет допустимого изменения нагрузки' })).toBeVisible()
  await expect(page.getByText('Для этой записи не удалось подобрать допустимое изменение нагрузки.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подтвердить изменение нагрузки' })).toHaveCount(0)
})

test('a workout from an older plan is explained by the server result', async ({ page }) => {
  const unavailable = { ...adjustment, status: 'no_options', options: [], load_adjustment: { ...adjustment.load_adjustment, reason_codes: ['WORKOUT_NOT_CURRENT'], changes: [] } }
  await page.route('**/api/v1/plans/requests/request-1', route => route.fulfill({ json: unavailable }))
  await page.goto('/app/plans/requests/request-1')
  await expect(page.getByText('Запись относится к прежней версии плана. Выберите тренировку из актуальной версии.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подтвердить изменение нагрузки' })).toHaveCount(0)
})

test('Back from a generated adjustment returns to the journal without another POST', async ({ page }) => {
  let posts = 0
  await journal(page)
  await page.route('**/api/v1/plans/requests', route => { posts += 1; return route.fulfill({ status: 201, json: adjustment }) })
  await page.route('**/api/v1/plans/requests/request-1', route => route.fulfill({ json: adjustment }))
  await page.goto('/app/workouts')
  await page.getByRole('button', { name: 'Пересмотреть нагрузку' }).click()
  await expect(page).toHaveURL(/\/app\/plans\/requests\/request-1$/)
  await page.goBack()
  await expect(page).toHaveURL(/\/app\/workouts$/)
  expect(posts).toBe(1)
})

test('disabled demo policy hides the review action; incomplete record is explained by server', async ({ page }) => {
  await journal(page, false)
  await page.goto('/app/workouts')
  await expect(page.getByRole('button', { name: 'Пересмотреть нагрузку' })).toHaveCount(0)
  await page.unrouteAll()
  await journal(page, true, { ...workout, rpe: null, high_fatigue: null })
  await page.route('**/api/v1/plans/requests', route => route.fulfill({ status: 201, json: { ...adjustment, status: 'needs_info', options: [], load_adjustment: { ...adjustment.load_adjustment, rpe: null, high_fatigue: null, reason_codes: ['LOAD_SIGNALS_UNKNOWN'], changes: [] } } }))
  await page.route('**/api/v1/plans/requests/request-1', route => route.fulfill({ json: { ...adjustment, status: 'needs_info', options: [], load_adjustment: { ...adjustment.load_adjustment, rpe: null, high_fatigue: null, reason_codes: ['LOAD_SIGNALS_UNKNOWN'], changes: [] } } }))
  await page.reload()
  await page.getByRole('button', { name: 'Пересмотреть нагрузку' }).click()
  await expect(page.getByText('Недостаточно сведений об усилии и усталости')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подтвердить изменение нагрузки' })).toHaveCount(0)
})

test('stale confirmation offers recalculation from fresh journal', async ({ page }) => {
  await page.route('**/api/v1/plans/requests/request-1', route => route.fulfill({ json: adjustment }))
  await page.route('**/api/v1/plans/requests/request-1/confirm', route => route.fulfill({ status: 409, json: { error: { code: 'STALE_OPTIONS', message: 'Запись или план изменились' } } }))
  await page.goto('/app/plans/requests/request-1')
  await page.getByRole('button', { name: 'Выбрать' }).click()
  await page.getByRole('button', { name: 'Подтвердить изменение нагрузки' }).click()
  await expect(page.getByRole('link', { name: 'Открыть журнал и пересчитать' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подтвердить изменение нагрузки' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Повторить подтверждение' })).toHaveCount(0)
})

for (const code of ['LOAD_ADJUSTMENT_DISABLED', 'OPTION_NOT_ELIGIBLE']) {
  test(`${code} blocks confirmation of the saved option`, async ({ page }) => {
    let attempts = 0
    await page.route('**/api/v1/plans/requests/request-1', route => route.fulfill({ json: adjustment }))
    await page.route('**/api/v1/plans/requests/request-1/confirm', route => {
      attempts += 1
      return route.fulfill({ status: 409, json: { error: { code, message: 'Вариант больше недоступен' } } })
    })
    await page.goto('/app/plans/requests/request-1')
    await page.getByRole('button', { name: 'Выбрать' }).click()
    await page.getByRole('button', { name: 'Подтвердить изменение нагрузки' }).click()
    await expect(page.getByRole('link', { name: 'Открыть журнал и пересчитать' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Подтвердить изменение нагрузки' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Повторить подтверждение' })).toHaveCount(0)
    expect(attempts).toBe(1)
  })
}

test('transient confirmation failure can retry with the same key', async ({ page }) => {
  const keys = []
  await page.route('**/api/v1/plans/requests/request-1', route => route.fulfill({ json: adjustment }))
  await page.route('**/api/v1/plans/requests/request-1/confirm', route => {
    keys.push(route.request().headers()['idempotency-key'])
    return keys.length === 1
      ? route.fulfill({ status: 503, json: { error: { code: 'CATALOG_UNAVAILABLE', message: 'Каталог недоступен' } } })
      : route.fulfill({ json: { confirmation: { plan_version_id: 'version-2' } } })
  })
  await page.route('**/api/v1/plans/current', route => route.fulfill({ json: { current: null } }))
  await page.goto('/app/plans/requests/request-1')
  await page.getByRole('button', { name: 'Выбрать' }).click()
  await page.getByRole('button', { name: 'Подтвердить изменение нагрузки' }).click()
  await expect(page.getByRole('button', { name: 'Повторить подтверждение' })).toBeVisible()
  await page.getByRole('button', { name: 'Повторить подтверждение' }).click()
  await expect(page).toHaveURL(/\/app\/plans\/current$/)
  expect(keys).toHaveLength(2)
  expect(keys[0]).toBe(keys[1])
})

test('503 retry keeps the original request body and key', async ({ page }) => {
  const calls = []
  await journal(page)
  await page.route('**/api/v1/plans/requests', route => {
    calls.push({ body: route.request().postDataJSON(), key: route.request().headers()['idempotency-key'] })
    return calls.length === 1 ? route.fulfill({ status: 503, json: { error: { code: 'CATALOG_UNAVAILABLE', message: 'Каталог недоступен' } } }) : route.fulfill({ status: 201, json: adjustment })
  })
  await page.route('**/api/v1/plans/requests/request-1', route => route.fulfill({ json: adjustment }))
  await page.goto('/app/workouts')
  await page.getByRole('button', { name: 'Пересмотреть нагрузку' }).click()
  await expect(page.getByRole('alert')).toContainText('Каталог недоступен')
  await page.getByRole('button', { name: 'Повторить' }).click()
  await expect(page).toHaveURL(/request-1$/)
  expect(calls).toHaveLength(2)
  expect(calls[0]).toEqual(calls[1])
})
