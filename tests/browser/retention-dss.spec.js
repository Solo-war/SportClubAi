import { expect, test } from '@playwright/test'

test('renders assigned clients with distinct status badges, risk score / Не задан, and early OWL signal', async ({
  page,
}) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))

  await page.route('**/api/v1/staff/engagement/campaigns', (route) =>
    route.fulfill({ json: { items: [] } }),
  )

  await page.route('**/api/v1/staff/engagement/clients', (route) =>
    route.fulfill({
      json: {
        items: [
          {
            client_id: '11111111-1111-4111-8111-111111111111',
            visit_status: 'has_visits',
            last_visited_at: '2026-12-12T10:00:00Z',
            days_absent: 3,
            current_status: 'active',
            previous_status: null,
            is_returning: false,
            returning_since: null,
            early_signal: false,
            risk_score: 0.25,
            risk_source: 'manual',
            risk_model_version: 'manual_prior_v1',
            risk_updated_at: '2026-12-12T10:05:00Z',
            enabled_channels: ['inbox'],
          },
          {
            client_id: '22222222-2222-4222-8222-222222222222',
            visit_status: 'has_visits',
            last_visited_at: '2026-11-29T10:00:00Z',
            days_absent: 16,
            current_status: 'sleeping',
            previous_status: 'active',
            is_returning: false,
            returning_since: null,
            early_signal: true,
            risk_score: 0.85,
            risk_source: 'manual',
            risk_model_version: 'manual_prior_v1',
            risk_updated_at: '2026-12-13T10:00:00Z',
            enabled_channels: ['inbox', 'email'],
          },
          {
            client_id: '33333333-3333-4333-8333-333333333333',
            visit_status: 'has_visits',
            last_visited_at: '2026-12-15T09:00:00Z',
            days_absent: 0,
            current_status: 'active',
            previous_status: 'sleeping',
            is_returning: true,
            returning_since: '2026-12-15T09:00:00Z',
            early_signal: false,
            risk_score: 0.5484,
            risk_source: 'return_visit_confirmed',
            risk_model_version: 'bayes_v1_reference',
            risk_updated_at: '2026-12-15T09:05:00Z',
            enabled_channels: ['inbox'],
          },
          {
            client_id: '44444444-4444-4444-8444-444444444444',
            visit_status: 'no_visits_yet',
            last_visited_at: null,
            days_absent: null,
            current_status: null,
            previous_status: null,
            is_returning: false,
            returning_since: null,
            early_signal: false,
            risk_score: null,
            risk_source: null,
            risk_model_version: null,
            risk_updated_at: null,
            enabled_channels: ['inbox'],
          },
        ],
      },
    }),
  )

  await page.goto('/staff/engagement/campaigns')

  const activeCard = page.locator('article').filter({ hasText: '11111111-1111-4111-8111-111111111111' })
  await expect(activeCard.getByText('Активен')).toBeVisible()
  await expect(activeCard.getByText('0.2500')).toBeVisible()

  const sleepingCard = page.locator('article').filter({ hasText: '22222222-2222-4222-8222-222222222222' })
  await expect(sleepingCard.getByText('Спящий')).toBeVisible()
  await expect(sleepingCard.getByText('Ранний OWL-сигнал')).toBeVisible()
  await expect(sleepingCard.getByText('0.8500')).toBeVisible()

  const returningCard = page.locator('article').filter({ hasText: '33333333-3333-4333-8333-333333333333' })
  await expect(returningCard.getByText('Вернулся после перерыва')).toBeVisible()
  await expect(returningCard.getByText('0.5484')).toBeVisible()

  const noVisitsCard = page.locator('article').filter({ hasText: '44444444-4444-4444-8444-444444444444' })
  await expect(noVisitsCard.getByText('Нет подтверждённых визитов')).toBeVisible()
  await expect(noVisitsCard.getByText('Не задан')).toBeVisible()
})

test('applies Bayesian update and shows 409 DUPLICATE_RISK_SIGNAL alert on duplicate attempt', async ({
  page,
}) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))

  const clientId = '33333333-3333-4333-8333-333333333333'
  const posted = []
  let attempts = 0

  await page.route('**/api/v1/staff/engagement/campaigns', (route) =>
    route.fulfill({ json: { items: [] } }),
  )
  await page.route('**/api/v1/staff/engagement/clients', (route) =>
    route.fulfill({
      json: {
        items: [
          {
            client_id: clientId,
            visit_status: 'has_visits',
            last_visited_at: '2026-12-15T09:00:00Z',
            days_absent: 0,
            current_status: 'active',
            previous_status: 'sleeping',
            is_returning: true,
            returning_since: '2026-12-15T09:00:00Z',
            early_signal: false,
            risk_score: 0.85,
            risk_source: 'manual_prior',
            risk_model_version: 'manual_prior_v1',
            risk_updated_at: '2026-12-14T10:00:00Z',
            enabled_channels: ['inbox'],
          },
        ],
      },
    }),
  )
  await page.route(`**/api/v1/staff/engagement/clients/${clientId}/risk`, (route) => {
    attempts += 1
    posted.push(route.request().postDataJSON())
    if (attempts === 1) {
      return route.fulfill({
        json: {
          client_id: clientId,
          risk_score: 0.5484,
          risk_source: 'return_visit_confirmed',
          risk_model_version: 'bayes_v1_reference',
          risk_updated_at: '2026-12-15T09:10:00Z',
        },
      })
    }
    return route.fulfill({
      status: 409,
      json: {
        error: {
          code: 'DUPLICATE_RISK_SIGNAL',
          message: 'Этот сигнал уже учтён в оценке риска',
        },
      },
    })
  })

  await page.goto('/staff/engagement/campaigns')

  const card = page.locator('article').filter({ hasText: clientId })
  await expect(card.getByText('0.8500')).toBeVisible()
  await card.getByLabel('Сигнал обновления риска').selectOption('return_visit_confirmed')
  await card.getByRole('button', { name: 'Обновить риск (Байес)' }).click()

  expect(posted[0]).toMatchObject({
    operation: 'bayesian_update',
    preset: 'return_visit_confirmed',
  })
  await expect(card.getByText('0.5484')).toBeVisible()
  await expect(card.getByText('Вернулся после перерыва')).toBeVisible()

  await card.getByRole('button', { name: 'Обновить риск (Байес)' }).click()
  await expect(card.getByRole('alert')).toContainText('Этот сигнал уже учтён в оценке риска')
})

test('runs DSS under balanced, switches to retention_priority with close-call banner, and prefills campaign form', async ({
  page,
}) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))

  const clientId = '22222222-2222-4222-8222-222222222222'
  const dssRequests = []

  await page.route('**/api/v1/staff/engagement/campaigns', (route) =>
    route.fulfill({ json: { items: [] } }),
  )
  await page.route('**/api/v1/staff/engagement/clients', (route) =>
    route.fulfill({
      json: {
        items: [
          {
            client_id: clientId,
            visit_status: 'has_visits',
            last_visited_at: '2026-11-29T10:00:00Z',
            days_absent: 16,
            current_status: 'sleeping',
            previous_status: 'active',
            is_returning: false,
            returning_since: null,
            early_signal: true,
            risk_score: 0.85,
            risk_source: 'manual',
            risk_model_version: 'manual_prior_v1',
            risk_updated_at: '2026-12-13T10:00:00Z',
            enabled_channels: ['inbox', 'email'],
          },
        ],
      },
    }),
  )
  await page.route(`**/api/v1/staff/engagement/clients/${clientId}/recommend-strategy`, (route) => {
    const body = route.request().postDataJSON()
    dssRequests.push(body)
    if (body.weight_profile === 'balanced') {
      return route.fulfill({
        json: {
          decision_id: 'dec-1',
          recommended_strategy: 'Strat_SoftReturnLightPlan',
          close_call: false,
          leader_changes_under_alt_weights: true,
          pareto_ids: ['Strat_SoftReturnLightPlan', 'Strat_PersonalCheckIn'],
          ranked: [
            {
              strategy_id: 'Strat_SoftReturnLightPlan',
              title: 'Щадящий возврат с лёгким планом',
              score: 0.81,
              contributions: {
                c1_effect: 0.28,
                c2_profile_fit: 0.225,
                c3_cost_efficiency: 0.17,
                c4_low_annoyance: 0.135,
              },
              pareto: true,
            },
            {
              strategy_id: 'Strat_PersonalCheckIn',
              title: 'Персональная проверка тренера',
              score: 0.7125,
              contributions: {
                c1_effect: 0.3,
                c2_profile_fit: 0.2125,
                c3_cost_efficiency: 0.08,
                c4_low_annoyance: 0.12,
              },
              pareto: true,
            },
          ],
          excluded: [
            { strategy_id: 'MassPromoPush', reason_code: 'CHANNEL_UNAVAILABLE' },
          ],
          suggested_campaign_draft: {
            name: 'Щадящий возврат',
            subject_template: 'Мягкое возвращение к тренировкам',
            body_template: 'Снизьте нагрузку и вернитесь в привычный ритм.',
            channels: ['inbox', 'email'],
            action_path: '/app/plans/current',
          },
        },
      })
    }
    return route.fulfill({
      json: {
        decision_id: 'dec-2',
        recommended_strategy: 'Strat_PersonalCheckIn',
        close_call: true,
        leader_changes_under_alt_weights: true,
        pareto_ids: ['Strat_PersonalCheckIn', 'Strat_SoftReturnLightPlan'],
        ranked: [
          {
            strategy_id: 'Strat_PersonalCheckIn',
            title: 'Персональная проверка тренера',
            score: 0.75,
            contributions: {
              c1_effect: 0.5625,
              c2_profile_fit: 0.1275,
              c3_cost_efficiency: 0.02,
              c4_low_annoyance: 0.04,
            },
            pareto: true,
          },
          {
            strategy_id: 'Strat_SoftReturnLightPlan',
            title: 'Щадящий возврат с лёгким планом',
            score: 0.7475,
            contributions: {
              c1_effect: 0.525,
              c2_profile_fit: 0.135,
              c3_cost_efficiency: 0.0425,
              c4_low_annoyance: 0.045,
            },
            pareto: true,
          },
        ],
        excluded: [{ strategy_id: 'MassPromoPush', reason_code: 'CHANNEL_UNAVAILABLE' }],
        suggested_campaign_draft: {
          name: 'Персональная поддержка',
          subject_template: 'Тренер на связи: поможем вернуться',
          body_template: 'Подберём удобный темп после перерыва.',
          channels: ['inbox'],
          action_path: '/app/plans/current',
        },
      },
    })
  })

  await page.goto('/staff/engagement/campaigns')

  const card = page.locator('article').filter({ hasText: clientId })
  await card.getByRole('button', { name: 'Подобрать стратегию (СППР)' }).click()

  expect(dssRequests[0]).toMatchObject({ weight_profile: 'balanced' })
  await expect(card.getByText('Strat_SoftReturnLightPlan').first()).toBeVisible()
  await expect(card.getByText('0.8100')).toBeVisible()
  await expect(card.getByText('Канал доставки недоступен')).toBeVisible()
  await expect(card.locator('.close-call-banner')).toHaveCount(0)

  await card.getByLabel('Профиль весов СППР').selectOption('retention_priority')
  expect(dssRequests[1]).toMatchObject({ weight_profile: 'retention_priority' })

  const closeCallBanner = card.locator('.close-call-banner')
  await expect(closeCallBanner).toBeVisible()
  await expect(closeCallBanner).toContainText('Strat_PersonalCheckIn')
  await expect(closeCallBanner).toContainText('0.7500')
  await expect(closeCallBanner).toContainText('Strat_SoftReturnLightPlan')
  await expect(closeCallBanner).toContainText('0.7475')

  await card.getByRole('button', { name: 'Подставить в форму кампании' }).click()

  await expect(page.getByLabel('Название кампании')).toHaveValue('Персональная поддержка')
  await expect(page.getByLabel('Заголовок сообщения')).toHaveValue('Тренер на связи: поможем вернуться')
  await expect(page.getByLabel('Текст сообщения')).toHaveValue('Подберём удобный темп после перерыва.')
  await expect(page.getByLabel('Путь действия (необязательно)')).toHaveValue('/app/plans/current')
})
