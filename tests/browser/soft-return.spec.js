import { expect, test } from '@playwright/test'

const activeCurrent = {
  current: {
    plan_id: 'plan-1',
    plan_version_id: 'version-1',
    version_no: 1,
    version_status: 'active',
    execution_allowed: true,
    blocked_reason: null,
    reason_codes: [],
    sessions: [
      {
        session_id: 'sess-1',
        weekday: 2,
        estimated_total_minutes: 30,
        positions: [
          {
            item_id: 'item-1',
            exercise_iri: 'urn:exercise:squat',
            display_name: 'Приседание',
            prescription: { kind: 'reps', sets: 3, reps: 10, rest_seconds: 60 },
          },
        ],
      },
    ],
  },
}

const softReturnReady = {
  request_id: 'req-soft-1',
  status: 'options_ready',
  mode: 'soft_return',
  base_plan_version_id: 'version-1',
  options: [
    {
      option_id: 'opt-soft-1',
      template_level: 'beginner',
      explanation: { preferred_session_minutes: null, total_preference_distance: 0 },
      sessions: [
        {
          weekday: 2,
          estimated_total_minutes: 25,
          positions: [
            {
              item_id: 'item-1',
              exercise_iri: 'urn:exercise:squat',
              display_name: 'Приседание',
              prescription: { kind: 'reps', sets: 3, reps: 7, rest_seconds: 60 },
            },
          ],
        },
      ],
    },
  ],
  diagnostics: [],
  review: null,
  confirmation: null,
  soft_return: {
    model_version: 'mamdani_v1_rule_based',
    base_version_no: 1,
    break_days: 10,
    break_days_source: 'explicit',
    rpe: 7,
    rpe_source: 'explicit',
    k_load: 0.72,
    activated_rules: [],
    reason_codes: ['SOFT_RETURN_APPLIED'],
    changes: [
      {
        item_id: 'item-1',
        exercise_iri: 'urn:exercise:squat',
        display_name: 'Приседание',
        before: { kind: 'reps', sets: 3, reps: 10, rest_seconds: 60 },
        after: { kind: 'reps', sets: 3, reps: 7, rest_seconds: 60 },
      },
    ],
  },
}

test('navigates from active current plan to soft_return, previews Mamdani k_load=0.72, and confirms plan', async ({
  page,
}) => {
  const posts = []
  await page.route('**/api/v1/plans/current', (route) => route.fulfill({ json: activeCurrent }))
  await page.route('**/api/v1/plans/requests', (route) => {
    posts.push(route.request().postDataJSON())
    return route.fulfill({ status: 201, json: softReturnReady })
  })
  await page.route('**/api/v1/plans/requests/req-soft-1', (route) =>
    route.fulfill({ json: softReturnReady }),
  )
  await page.route('**/api/v1/plans/requests/req-soft-1/confirm', (route) => {
    posts.push(route.request().postDataJSON())
    return route.fulfill({ json: { confirmation: { plan_version_id: 'version-2' } } })
  })

  await page.goto('/app/plans/current')
  const softReturnLink = page.getByRole('link', { name: 'Щадящий возврат после перерыва' })
  await expect(softReturnLink).toBeVisible()
  await softReturnLink.click()

  await expect(page).toHaveURL(/\/app\/plans\/new\?mode=soft_return&base_plan_version_id=version-1/)
  await page.getByLabel(/Длительность перерыва/).fill('10')
  await page.getByLabel(/RPE/).fill('7')
  await page.getByRole('button', { name: 'Рассчитать щадящий возврат' }).click()

  await expect(page).toHaveURL(/\/app\/plans\/requests\/req-soft-1$/)
  expect(posts[0]).toEqual({
    mode: 'soft_return',
    base_plan_version_id: 'version-1',
    break_days: 10,
    rpe: 7,
  })

  await expect(page.getByText('0.72')).toBeVisible()
  await expect(page.getByText('mamdani_v1_rule_based')).toBeVisible()
  await expect(
    page.getByText('Подобран щадящий вариант нагрузки после перерыва по модели Мамдани.'),
  ).toBeVisible()
  await expect(page.getByText('SOFT_RETURN_APPLIED')).toHaveCount(0)
  await expect(
    page.getByText('Приседание: 3 подхода · 10 повторений · отдых 60 секунд → 3 подхода · 7 повторений · отдых 60 секунд'),
  ).toBeVisible()

  await page.getByRole('button', { name: 'Выбрать' }).click()
  await page.getByRole('button', { name: 'Подтвердить план' }).click()

  expect(posts[1]).toEqual({
    option_id: 'opt-soft-1',
    base_plan_version_id: 'version-1',
  })
  await expect(page).toHaveURL(/\/app\/plans\/current$/)
})

test('handles needs_info BREAK_DAYS_REQUIRED and no_options KNOWN_CONTRAINDICATION without confirm button', async ({
  page,
}) => {
  const needsInfo = {
    ...softReturnReady,
    request_id: 'req-soft-info',
    status: 'needs_info',
    options: [],
    soft_return: {
      model_version: 'mamdani_v1_rule_based',
      base_version_no: 1,
      break_days: null,
      break_days_source: null,
      rpe: 5,
      rpe_source: 'default_neutral',
      k_load: null,
      activated_rules: [],
      reason_codes: ['BREAK_DAYS_REQUIRED'],
      changes: [],
    },
  }

  await page.route('**/api/v1/plans/requests/req-soft-info', (route) =>
    route.fulfill({ json: needsInfo }),
  )
  await page.goto('/app/plans/requests/req-soft-info')
  await expect(page.getByRole('heading', { name: 'Уточните длительность перерыва' })).toBeVisible()
  await expect(
    page.getByText('Не удалось автоматически определить длительность перерыва. Укажите количество дней перерыва вручную.'),
  ).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подтвердить план' })).toHaveCount(0)

  const noOptions = {
    ...softReturnReady,
    request_id: 'req-soft-blocked',
    status: 'no_options',
    options: [],
    soft_return: {
      model_version: 'mamdani_v1_rule_based',
      base_version_no: 1,
      break_days: 10,
      break_days_source: 'explicit',
      rpe: 7,
      rpe_source: 'explicit',
      k_load: 0.72,
      activated_rules: [],
      reason_codes: ['KNOWN_CONTRAINDICATION'],
      changes: [],
    },
  }
  await page.route('**/api/v1/plans/requests/req-soft-blocked', (route) =>
    route.fulfill({ json: noOptions }),
  )
  await page.goto('/app/plans/requests/req-soft-blocked')
  await expect(page.getByRole('heading', { name: 'Щадящий возврат недоступен' })).toBeVisible()
  await expect(page.getByText('Есть конфликт с указанным ограничением.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подтвердить план' })).toHaveCount(0)
})

test('hides soft_return link on paused plan and renders NO_SOFT_RETURN_REDUCTION_NEEDED & NO_ADJUSTABLE_LOAD labels', async ({
  page,
}) => {
  await page.route('**/api/v1/plans/current', (route) =>
    route.fulfill({
      json: {
        current: {
          ...activeCurrent.current,
          version_status: 'paused',
          execution_allowed: false,
          blocked_reason: 'PLAN_PAUSED',
          reason_codes: ['KNOWN_CONTRAINDICATION'],
        },
      },
    }),
  )
  await page.goto('/app/plans/current')
  await expect(page.getByRole('link', { name: 'Щадящий возврат после перерыва' })).toHaveCount(0)

  await page.route('**/api/v1/plans/requests/req-soft-no-red', (route) =>
    route.fulfill({
      json: {
        ...softReturnReady,
        request_id: 'req-soft-no-red',
        status: 'no_options',
        options: [],
        soft_return: {
          ...softReturnReady.soft_return,
          k_load: 1.0,
          reason_codes: ['NO_SOFT_RETURN_REDUCTION_NEEDED', 'NO_ADJUSTABLE_LOAD'],
          changes: [],
        },
      },
    }),
  )
  await page.goto('/app/plans/requests/req-soft-no-red')
  await expect(
    page.getByText('Снижение нагрузки по модели не требуется: коэффициент нагрузки не меньше 1.0.'),
  ).toBeVisible()
  await expect(
    page.getByText('Для позиций плана не удалось подобрать допустимое снижение нагрузки (уже минимальные значения).'),
  ).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подтвердить план' })).toHaveCount(0)
})
