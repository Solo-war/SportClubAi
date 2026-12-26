import { expect, test } from '@playwright/test'

test('manages campaigns: empty state, create 14-day campaign, pause/resume, and audience preview', async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))
  await page.route('**/api/v1/staff/engagement/clients', route => route.fulfill({ json: { items: [] } }))

  let campaigns = []
  let audienceResponse = {
    items: [
      {
        client_id: '11111111-1111-4111-8111-111111111111',
        days_absent: 15,
        eligible: true,
        early_signal: true,
        reason_codes: ['ABSENCE_THRESHOLD_REACHED', 'EARLY_OWL_SIGNAL'],
      },
      {
        client_id: '22222222-2222-4222-8222-222222222222',
        days_absent: 8,
        eligible: false,
        early_signal: true,
        reason_codes: ['BELOW_THRESHOLD', 'EARLY_OWL_SIGNAL'],
      },
    ],
  }
  let releaseAudience
  const audienceGate = new Promise((resolve) => {
    releaseAudience = resolve
  })

  await page.route('**/api/v1/staff/engagement/campaigns', async (route) => {
    if (route.request().method() === 'GET') {
      return route.fulfill({ json: { items: campaigns } })
    }
    const body = route.request().postDataJSON()
    const created = {
      id: 'camp-14',
      ...body,
      created_at: '2026-12-14T10:00:00Z',
      updated_at: '2026-12-14T10:00:00Z',
    }
    campaigns = [created]
    return route.fulfill({ status: 201, json: created })
  })

  await page.route('**/api/v1/staff/engagement/campaigns/camp-14', async (route) => {
    const patch = route.request().postDataJSON()
    campaigns = campaigns.map((c) => (c.id === 'camp-14' ? { ...c, ...patch } : c))
    return route.fulfill({ json: campaigns[0] })
  })

  await page.route('**/api/v1/staff/engagement/campaigns/camp-14/audience', async (route) => {
    await audienceGate
    return route.fulfill({ json: audienceResponse })
  })

  await page.goto('/staff/engagement/campaigns')
  await expect(page.getByText('Кампаний пока нет')).toBeVisible()

  await page.getByLabel('Название кампании').fill('14 дней без визита')
  await page.getByLabel('Порог отсутствия (дней)').fill('14')
  await page.getByLabel('Email').check()
  await page.getByLabel('Заголовок сообщения').fill('Давно не виделись')
  await page.getByLabel('Текст сообщения').fill('Возвращайтесь на тренировку в клуб.')
  await page.getByRole('button', { name: 'Создать кампанию' }).click()

  const card = page.locator('article').filter({ hasText: '14 дней без визита' })
  await expect(card).toBeVisible()
  await expect(card.getByText('Активна')).toBeVisible()

  await card.getByRole('button', { name: 'Приостановить' }).click()
  await expect(card.getByText('Приостановлена')).toBeVisible()
  await card.getByRole('button', { name: 'Возобновить' }).click()
  await expect(card.getByText('Активна')).toBeVisible()

  await card.getByRole('button', { name: 'Посмотреть аудиторию' }).click()
  await expect(page.getByText('Рассчитываем аудиторию')).toBeVisible()
  releaseAudience()

  await expect(card.getByText('11111111-1111-4111-8111-111111111111')).toBeVisible()
  await expect(card.getByText('Достигнут порог отсутствия').first()).toBeVisible()
  await expect(card.getByText('Ранний OWL-сигнал').first()).toBeVisible()

  audienceResponse = { items: [] }
  await card.getByRole('button', { name: 'Обновить аудиторию' }).click()
  await expect(card.getByText('Подходящих получателей пока нет')).toBeVisible()
})

test('filters deliveries by campaign and status, opens attempt details, and shows empty state', async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))

  const queried = []
  const deliveries = [
    {
      id: 'deliv-1',
      client_id: '11111111-1111-4111-8111-111111111111',
      campaign_id: 'camp-14',
      system_kind: null,
      channel: 'email',
      status: 'uncertain',
      subject: 'Давно не виделись',
      reason_code: 'ABSENCE_THRESHOLD_REACHED',
      cancel_reason: null,
      sent_at: null,
      created_at: '2026-12-14T10:00:00Z',
      attempts: [
        {
          id: 'att-1',
          channel: 'email',
          status: 'uncertain',
          error_message: 'SMTPServerDisconnected after DATA',
          attempted_at: '2026-12-14T10:01:00Z',
        },
      ],
    },
    {
      id: 'deliv-2',
      client_id: '22222222-2222-4222-8222-222222222222',
      campaign_id: 'camp-14',
      system_kind: null,
      channel: 'inbox',
      status: 'cancelled',
      subject: 'Давно не виделись',
      reason_code: 'ABSENCE_THRESHOLD_REACHED',
      cancel_reason: 'RETURN_VISIT_CONFIRMED',
      sent_at: null,
      created_at: '2026-12-14T09:00:00Z',
      attempts: [],
    },
  ]

  await page.route('**/api/v1/staff/engagement/campaigns', (route) =>
    route.fulfill({
      json: {
        items: [
          {
            id: 'camp-14',
            name: '14 дней без визита',
            status: 'active',
            absence_days_threshold: 14,
            channels: ['inbox', 'email'],
            subject_template: 'Давно не виделись',
            body_template: 'Текст',
            action_path: null,
          },
        ],
      },
    }),
  )

  await page.route('**/api/v1/staff/engagement/deliveries*', (route) => {
    const url = new URL(route.request().url())
    const campaignId = url.searchParams.get('campaign_id') ?? ''
    const status = url.searchParams.get('status') ?? ''
    queried.push({ campaignId, status })
    const filtered = deliveries.filter(
      (item) => (!campaignId || item.campaign_id === campaignId) && (!status || item.status === status),
    )
    return route.fulfill({ json: { items: filtered } })
  })

  await page.goto('/staff/engagement/deliveries')
  await expect(page.getByText('11111111-1111-4111-8111-111111111111')).toBeVisible()
  await expect(page.getByText('22222222-2222-4222-8222-222222222222')).toBeVisible()

  await page.getByLabel('Кампания').selectOption('camp-14')
  await page.getByLabel('Статус').selectOption('uncertain')
  await expect(page.getByText('22222222-2222-4222-8222-222222222222')).toHaveCount(0)

  const row = page.locator('article').filter({ hasText: '11111111-1111-4111-8111-111111111111' })
  await row.getByRole('button', { name: 'Подробности' }).click()
  await expect(row.getByText('SMTPServerDisconnected after DATA')).toBeVisible()

  await page.getByLabel('Статус').selectOption('failed')
  await expect(page.getByText('По выбранным условиям отправок нет')).toBeVisible()
  expect(queried.some((q) => q.campaignId === 'camp-14' && q.status === 'uncertain')).toBe(true)
  expect(queried.some((q) => q.status === 'failed')).toBe(true)
})

test('staff audience avoids contradictory badge for already-notified clients and deliveries paginate via has_more', async ({
  page,
}) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))

  await page.route('**/api/v1/staff/engagement/clients', route => route.fulfill({ json: { items: [] } }))
  await page.route('**/api/v1/staff/engagement/campaigns', (route) =>
    route.fulfill({
      json: {
        items: [
          {
            id: 'camp-14',
            name: 'Возвращение 14 дней',
            status: 'active',
            absence_days_threshold: 14,
            channels: ['inbox'],
            subject_template: 'Давно не виделись',
            body_template: 'Текст',
            action_path: null,
          },
        ],
      },
    }),
  )
  await page.route('**/api/v1/staff/engagement/campaigns/camp-14/audience', (route) =>
    route.fulfill({
      json: {
        items: [
          {
            client_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
            days_absent: 16,
            eligible: false,
            early_signal: false,
            reason_codes: ['ABSENCE_THRESHOLD_REACHED', 'ALREADY_NOTIFIED'],
          },
        ],
      },
    }),
  )

  await page.goto('/staff/engagement/campaigns')
  await page.getByRole('button', { name: 'Посмотреть аудиторию' }).click()
  await expect(page.getByText('Не отправляется')).toBeVisible()
  await expect(page.getByText('Порог не достигнут')).toHaveCount(0)

  const offsets = []
  await page.route('**/api/v1/staff/engagement/deliveries*', (route) => {
    const url = new URL(route.request().url())
    const offset = Number(url.searchParams.get('offset') ?? '0')
    offsets.push(offset)
    if (offset === 0) {
      return route.fulfill({
        json: {
          has_more: true,
          items: [
            {
              id: 'del-page-1',
              client_id: '11111111-1111-4111-8111-111111111111',
              campaign_id: 'camp-14',
              campaign_name: 'Возвращение 14 дней',
              channel: 'inbox',
              status: 'sent',
              subject: 'Страница 1',
              created_at: '2026-12-14T10:00:00Z',
              sent_at: '2026-12-14T10:01:00Z',
              attempts: [],
            },
          ],
        },
      })
    }
    return route.fulfill({
      json: {
        has_more: false,
        items: [
          {
            id: 'del-page-2',
            client_id: '22222222-2222-4222-8222-222222222222',
            campaign_id: 'camp-14',
            campaign_name: 'Возвращение 14 дней',
            channel: 'email',
            status: 'sent',
            subject: 'Страница 2',
            created_at: '2026-12-14T09:00:00Z',
            sent_at: '2026-12-14T09:01:00Z',
            attempts: [],
          },
        ],
      },
    })
  })

  await page.goto('/staff/engagement/deliveries')
  await expect(page.getByText('Страница 1')).toBeVisible()
  const loadMore = page.getByRole('button', { name: 'Загрузить ещё' })
  await expect(loadMore).toBeVisible()
  await loadMore.click()
  await expect(page.getByText('Страница 2')).toBeVisible()
  await expect(loadMore).toHaveCount(0)
  expect(offsets).toEqual([0, 1])
})

test('retention paging and search use server-authorized pages', async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))
  await page.route('**/api/v1/staff/engagement/campaigns', route => route.fulfill({ json: { items: [] } }))
  const calls = []
  await page.route(/\/api\/v1\/staff\/engagement\/clients(?:\?.*)?$/, route => {
    const query = new URL(route.request().url()).searchParams
    calls.push(query)
    const items = query.get('q') ? [] : [{ client_id: query.get('offset') === '50' ? 'second' : 'first', username: query.get('offset') === '50' ? 'Второй клиент' : 'Первый клиент', current_status: null }]
    return route.fulfill({ json: { items, total: query.get('q') ? 0 : 51, has_more: !query.get('q') && !query.get('offset') } })
  })
  await page.goto('/staff/engagement/campaigns')
  await expect(page.getByRole('heading', { name: 'Первый клиент' })).toBeVisible()
  await page.getByRole('button', { name: 'Следующая' }).click()
  await expect(page.getByRole('heading', { name: 'Второй клиент' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Первый клиент' })).toHaveCount(0)
  expect(calls.at(-1).get('limit')).toBe('50')
  await page.getByLabel('Поиск по клиентам').fill('чужой')
  await page.getByRole('button', { name: 'Найти', exact: true }).click()
  await expect(page.getByText('По запросу клиенты не найдены')).toBeVisible()
  expect(calls.at(-1).get('offset')).toBe('0')
  expect(calls.at(-1).get('q')).toBe('чужой')
})

test('staff campaigns and retention tables stay within 390px mobile viewport without horizontal overflow', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.addInitScript(() => sessionStorage.setItem('sportclubai.role', 'staff'))
  await page.route('**/api/v1/staff/engagement/campaigns', (route) => route.fulfill({
    json: {
      items: [{
        id: 'camp-mobile',
        name: 'Мобильная кампания',
        owner_id: 'staff-1',
        scope: 'assigned',
        status: 'active',
        absence_days_threshold: 14,
        channels: ['inbox', 'email'],
        subject_template: 'Возвращайтесь',
        body_template: 'Текст напоминания',
        action_path: '/app/plans/current',
      }],
    },
  }))
  await page.route('**/api/v1/staff/engagement/campaigns/camp-mobile/audience', (route) => route.fulfill({
    json: {
      items: [{
        client_id: '11111111-1111-1111-1111-111111111111',
        days_absent: 15,
        eligible: true,
        early_signal: true,
        already_notified: false,
        reasons: [],
      }],
    },
  }))
  await page.route('**/api/v1/staff/engagement/clients*', (route) => route.fulfill({
    json: {
      total: 1,
      has_more: false,
      items: [{
        client_id: '11111111-1111-1111-1111-111111111111',
        username: 'Клиент Мобильный',
        visit_status: 'has_visits',
        days_absent: 15,
        current_status: 'sleeping',
        is_returning: false,
        early_signal: true,
        risk_score: 0.62,
        risk_source: 'manual',
        risk_model_version: 'manual_prior_v1',
        enabled_channels: ['inbox'],
      }],
    },
  }))
  await page.goto('/staff/engagement/campaigns')
  await page.getByRole('button', { name: 'Посмотреть аудиторию' }).click()
  await expect(page.locator('.audience-table')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})
