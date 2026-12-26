import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'

const results = JSON.parse(readFileSync(new URL('../fixtures/plan-responses.json', import.meta.url)))
const path = '/api/v1/plans/requests'

test('выделяет выбранный вариант, сохраняет статус и складывает карточки на узком экране', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: results.options_ready }))
  await page.goto(`/app/plans/requests/${results.options_ready.request_id}`)
  const first = page.locator('article').filter({ has: page.getByRole('heading', { name: 'Вариант на 25 минут' }) })
  const second = page.locator('article').filter({ has: page.getByRole('heading', { name: 'Вариант на 35 минут' }) })
  await expect(first.getByRole('button', { name: 'Выбрать' })).toHaveAttribute('aria-pressed', 'false')
  await first.getByRole('button', { name: 'Выбрать' }).click()
  await expect(first.getByRole('button', { name: 'Выбрать' })).toHaveAttribute('aria-pressed', 'true')
  await expect(second.getByRole('button', { name: 'Выбрать' })).toHaveAttribute('aria-pressed', 'false')
  await expect(first.getByRole('status')).toHaveText('Вариант выбран')
  await expect(page.getByRole('button', { name: 'Подтвердить план' })).toBeVisible()
  const visual = await page.evaluate(() => {
    const cards = [...document.querySelectorAll('.result-grid article')]
    return cards.map((card) => ({
      x: card.getBoundingClientRect().x,
      y: card.getBoundingClientRect().y,
      background: getComputedStyle(card).backgroundColor,
      border: getComputedStyle(card).borderColor,
    }))
  })
  expect(visual[1].y).toBeGreaterThan(visual[0].y)
  expect(visual[0].background).not.toBe(visual[1].background)
  expect(visual[0].border).not.toBe(visual[1].border)
  expect(visual[0].background).toBe('rgb(32, 39, 36)')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('различает проверку и исключение, сохраняя длинные причины читаемыми', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const response = structuredClone(results.review_required)
  response.diagnostics[0].code = 'CATALOG_DATA_INCOMPLETE'
  response.diagnostics.push({ exercise_iri: 'urn:ai-trainer:fixture:exercise:long-identifier', status: 'excluded', code: 'KNOWN_CONTRAINDICATION', limitation_iri: 'https://example.test/very/long/limitation_identifier_that_should_wrap_on_a_mobile_screen' })
  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: response }))
  await page.goto(`/app/plans/requests/${response.request_id}`)
  await expect(page.getByText('Передано сотруднику для проверки')).toBeVisible()
  const diagnostics = page.locator('.diagnostics li')
  await expect(diagnostics).toHaveCount(2)
  const colors = await diagnostics.evaluateAll((items) => items.map((item) => getComputedStyle(item).borderColor))
  expect(colors[0]).not.toBe(colors[1])
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('переносит длинный IRI упражнения внутри карточки на мобильном экране', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const response = structuredClone(results.options_ready)
  const exerciseIri = `https://example.test/${'unbroken-exercise-identifier-'.repeat(5)}`
  response.options[0].sessions[0].positions[0].exercise_iri = exerciseIri
  response.options[0].sessions[0].positions[0].display_name = null
  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: response }))
  await page.goto(`/app/plans/requests/${response.request_id}`)
  await expect(page.getByText(exerciseIri)).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('показывает учебные варианты с различимым выбором на мобильном экране', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/app')
  const cards = page.locator('.plan-card')
  await cards.first().getByRole('button', { name: 'Выбрать вариант на 25 минут' }).click()
  await expect(cards.first().getByRole('button')).toHaveAttribute('aria-pressed', 'true')
  await expect(cards.nth(1).getByRole('button')).toHaveAttribute('aria-pressed', 'false')
  await expect(page.getByRole('status')).toContainText('Выбран вариант на 25 минут')
  const styles = await cards.evaluateAll((items) => items.map((item) => ({ y: item.getBoundingClientRect().y, background: getComputedStyle(item).backgroundColor })))
  expect(styles[1].y).toBeGreaterThan(styles[0].y)
  expect(styles[0].background).not.toBe(styles[1].background)
  expect(styles[0].background).toBe('rgb(32, 39, 36)')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('повторяет подбор с тем же ключом и восстанавливает варианты', async ({ page }) => {
  const keys = []
  await page.route('**/api/v1/plans/current', (route) => route.fulfill({ json: { current: null } }))
  await page.route('**/api/v1/clients/me/questionnaire', (route) => route.fulfill({
    json: { status: 'completed', profile: { training_level: 'beginner', explanation: 'По вашему опыту',
      answers: { goal_code: 'lower_body_strength', sessions_per_week: 2, available_weekdays: [2, 5],
        max_session_minutes: 35, available_equipment_ids: [], limitation_iris: [] } } },
  }))
  await page.route('**/api/v1/plans/requests', async (route) => {
    keys.push(route.request().headers()['idempotency-key'])
    if (keys.length === 1) {
      await route.fulfill({ status: 503, json: { error: { code: 'CATALOG_UNAVAILABLE', message: 'Каталог временно недоступен' } } })
    } else await route.fulfill({ status: 201, json: results.options_ready })
  })
  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: results.options_ready }))
  await page.goto('/app/profile')
  await page.getByRole('link', { name: 'Подобрать план' }).click()
  await page.getByRole('button', { name: 'Подобрать варианты' }).click()
  await expect(page.getByRole('alert')).toContainText('Каталог временно недоступен')
  await page.getByRole('button', { name: 'Повторить' }).click()
  await expect(page.getByRole('heading', { name: 'Вариант на 25 минут' })).toBeVisible()
  expect(keys[0]).toBeTruthy()
  expect(keys[0]).toBe(keys[1])
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Вариант на 35 минут' })).toBeVisible()
  expect(keys).toHaveLength(2)
})

test('показывает причину пустого результата и предлагает завершить анкету при 409', async ({ page }) => {
  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: results.no_options }))
  await page.goto(`/app/plans/requests/${results.no_options.request_id}`)
  await expect(page.getByText('Варианты превышают лимит длительности занятия.')).toBeVisible()
  await expect(page.getByText('Передано сотруднику для проверки')).toBeVisible()
  await page.route('**/api/v1/plans/requests', (route) => route.fulfill({ status: 409, json: {
    error: { code: 'PROFILE_INCOMPLETE', message: 'Завершите или отмените черновик анкеты' },
  } }))
  await page.getByRole('link', { name: 'Новый подбор' }).click()
  await page.getByRole('button', { name: 'Подобрать варианты' }).click()
  await expect(page.getByRole('link', { name: 'Открыть анкету' })).toBeVisible()
})

test('поздний ответ подбора не прерывает переход к профилю', async ({ page }) => {
  let release
  const delayed = new Promise((resolve) => { release = resolve })
  await page.route('**/api/v1/clients/me/questionnaire', (route) => route.fulfill({ json: { status: 'missing' } }))
  await page.route('**/api/v1/plans/requests', async (route) => {
    await delayed
    await route.fulfill({ status: 201, json: results.options_ready })
  })
  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: results.options_ready }))
  await page.goto('/app/plans/new')
  const request = page.waitForRequest((request) => request.url().endsWith(path) && request.method() === 'POST')
  await page.getByRole('button', { name: 'Подобрать варианты' }).click()
  await request
  await page.getByRole('link', { name: 'Вернуться к профилю' }).click()
  const response = page.waitForResponse((response) => response.url().endsWith(path) && response.status() === 201)
  release()
  await response
  await expect(page.getByRole('heading', { name: 'Тренировочный профиль' })).toBeVisible()
  // The result view must not issue its GET after the abandoned POST completes.
  const navigation = page.waitForRequest((request) => request.url().includes(`${path}/`), { timeout: 500 })
  await expect(navigation).rejects.toThrow('Timeout')
  await expect(page).toHaveURL(/\/app\/profile$/)
})

test('объяснение показывает источник ранжирования и учебную версию', async ({ page }) => {
  const response = structuredClone(results.options_ready)
  const [first, second] = response.options
  first.explanation = { ...first.explanation, ranking_source: 'ml', ml_model_version: 'replacement-synthetic-test', ml_data_source: 'synthetic_v1', ml_data_as_of: '2026-12-18T00:00:00Z' }
  second.explanation = { ...second.explanation, ranking_source: 'fallback' }
  await page.route('**/api/v1/plans/requests/*', route => route.fulfill({ json: response }))
  await page.goto(`/app/plans/requests/${response.request_id}`)
  await expect(page.getByText('Обученная модель ранжирования замен (ML)', { exact: false })).toBeVisible()
  await expect(page.getByText('replacement-synthetic-test', { exact: false })).toBeVisible()
  await expect(page.getByText('Обучение на синтетических данных', { exact: false })).toBeVisible()
  await expect(page.getByText('Резервная сортировка по длительности и уровню', { exact: false })).toBeVisible()
  delete first.explanation.ranking_source
  delete first.explanation.ml_model_version
  delete first.explanation.ml_data_source
  delete first.explanation.ml_data_as_of
  await page.reload()
  await expect(page.getByText('replacement-synthetic-test', { exact: false })).toHaveCount(0)
})

test('учебный OWL явно сообщает о необходимости проверки', async ({ page }) => {
  const response = structuredClone(results.review_required)
  response.input_versions.dataset_origin = 'educational_fixture'
  await page.route('**/api/v1/plans/requests/*', route => route.fulfill({ json: response }))
  await page.goto(`/app/plans/requests/${response.request_id}`)
  await expect(page.getByText('Учебные данные каталога: результат требует проверки специалистом.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подтвердить план' })).toHaveCount(0)
})

test('показывает объяснение СППР (МАИ + Парето), статус Парето, исключённые варианты и смену лидера', async ({ page }) => {
  const response = structuredClone(results.options_ready)
  const [first, second] = response.options
  first.explanation = {
    ...first.explanation,
    ranking_source: 'dss',
    decision: {
      policy_version: 'training-dss-ahp-v1',
      criteria: { duration_distance: 0, level_distance: 0 },
      weights: { duration_distance: 0.6667, level_distance: 0.3333 },
      contributions: { duration_distance: 0.6667, level_distance: 0.3333 },
      score: 1,
      pareto: true,
      alternate_score: 0.8,
      leader_changes: true,
      pareto_excluded_count: 2,
    },
  }
  second.explanation = {
    ...second.explanation,
    ranking_source: 'dss',
    decision: {
      policy_version: 'training-dss-ahp-v1',
      criteria: { duration_distance: 0.2857, level_distance: 0.5 },
      weights: { duration_distance: 0.6667, level_distance: 0.3333 },
      contributions: { duration_distance: 0.4762, level_distance: 0.1667 },
      score: 0.6429,
      pareto: false,
      alternate_score: 0.72,
      leader_changes: false,
      pareto_excluded_count: 2,
    },
  }

  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: response }))
  await page.goto(`/app/plans/requests/${response.request_id}`)

  const firstCard = page.locator('article').filter({ has: page.getByRole('heading', { name: 'Вариант на 25 минут' }) })
  const secondCard = page.locator('article').filter({ has: page.getByRole('heading', { name: 'Вариант на 35 минут' }) })

  await expect(firstCard.getByText('СППР (МАИ + Парето)', { exact: false })).toBeVisible()
  await expect(firstCard.getByText('Парето-оптимальный вариант')).toBeVisible()
  await expect(firstCard.getByText('Исключено доминируемых вариантов по Парето: 2')).toBeVisible()
  await expect(firstCard.getByText('При альтернативных весах лидер меняется.')).toBeVisible()

  await firstCard.getByText('Критерии сравнения и веса').click()
  await expect(firstCard.getByText('Политика training-dss-ahp-v1')).toBeVisible()
  await expect(firstCard.getByText('Отклонение длительности')).toBeVisible()
  await expect(firstCard.getByText('Расстояние уровня')).toBeVisible()
  await expect(firstCard.getByText(/Вес 66,7\s?%/)).toBeVisible()
  await expect(firstCard.getByText('Оценка 1 из 1', { exact: false })).toBeVisible()

  await expect(secondCard.getByText('СППР (МАИ + Парето)', { exact: false })).toBeVisible()
  await expect(secondCard.getByText('Доминируемый по Парето запасной вариант')).toBeVisible()
  await expect(secondCard.getByText('При альтернативных весах лидер меняется.')).toHaveCount(0)
})

test('устаревший снимок плана без decision отображается без ошибок и пустых меток', async ({ page }) => {
  const pageErrors = []
  page.on('pageerror', (err) => pageErrors.push(err))

  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: results.options_ready }))
  await page.goto(`/app/plans/requests/${results.options_ready.request_id}`)
  await expect(page.getByRole('heading', { name: 'Вариант на 25 минут' })).toBeVisible()
  await expect(page.locator('.decision-explanation')).toHaveCount(0)

  await page.route('**/api/v1/plans/current', (route) => route.fulfill({
    json: {
      current: {
        plan_id: 'plan-legacy',
        plan_version_id: 'version-legacy',
        version_no: 1,
        version_status: 'active',
        execution_allowed: true,
        blocked_reason: null,
        reason_codes: [],
        explanation: {
          preferred_session_minutes: 25,
          total_preference_distance: 0,
          template_level_distance: 0,
        },
        sessions: [
          {
            weekday: 2,
            estimated_total_minutes: 25,
            positions: [
              {
                item_id: 'item-1',
                exercise_iri: 'urn:exercise:squat',
                display_name: 'Приседание',
                prescription: { kind: 'reps', sets: 3, reps: 8, rest_seconds: 60 },
              },
            ],
          },
        ],
      },
    },
  }))
  await page.goto('/app/plans/current')
  await expect(page.getByRole('heading', { name: 'Мой план' })).toBeVisible()
  await expect(page.locator('.decision-explanation')).toHaveCount(0)
  expect(pageErrors).toEqual([])
})

test('текущий план показывает сохранённое объяснение СППР и подтягивает верхнюю навигацию в новой вкладке', async ({ page }) => {
  await page.route('**/api/v1/auth/session', (route) => route.fulfill({ json: { role: 'client' } }))
  await page.route('**/api/v1/plans/current', (route) => route.fulfill({
    json: {
      current: {
        plan_id: 'plan-dss',
        plan_version_id: 'version-dss',
        version_no: 2,
        version_status: 'active',
        execution_allowed: true,
        blocked_reason: null,
        reason_codes: [],
        explanation: {
          preferred_session_minutes: 25,
          total_preference_distance: 0,
          template_level_distance: 0,
          ranking_source: 'dss',
          decision: {
            policy_version: 'training-dss-ahp-v1',
            criteria: { duration_distance: 0, level_distance: 0 },
            weights: { duration_distance: 0.666667, level_distance: 0.333333 },
            contributions: { duration_distance: 0.666667, level_distance: 0.333333 },
            score: 1.0,
            pareto: true,
            alternate_score: 1.0,
            leader_changes: false,
            pareto_excluded_count: 0,
          },
        },
        sessions: [
          {
            weekday: 2,
            estimated_total_minutes: 25,
            positions: [
              {
                item_id: 'item-1',
                exercise_iri: 'urn:exercise:squat',
                display_name: 'Приседание',
                prescription: { kind: 'reps', sets: 3, reps: 8, rest_seconds: 60 },
              },
            ],
          },
        ],
      },
    },
  }))
  await page.goto('/app/plans/current')
  await expect(page.locator('.lab-nav')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Выйти' })).toBeVisible()
  await expect(page.locator('.decision-explanation')).toBeVisible()
  await expect(page.getByText('СППР (МАИ + Парето)')).toBeVisible()
})
