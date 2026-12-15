import { expect, test } from '@playwright/test'

const defaultPrefs = {
  inbox_enabled: true,
  email_enabled: false,
  email_address: null,
}

test('shows distinct empty states for no history vs no unread messages', async ({ page }) => {
  await page.route('**/api/v1/messages/preferences', (route) => route.fulfill({ json: defaultPrefs }))
  await page.route('**/api/v1/messages', (route) =>
    route.fulfill({ json: { items: [], unread_count: 0, has_history: false } }),
  )

  await page.goto('/app/messages')
  await expect(page.getByText('У вас пока нет сообщений')).toBeVisible()

  await page.unroute('**/api/v1/messages')
  await page.route('**/api/v1/messages', (route) =>
    route.fulfill({
      json: {
        items: [
          {
            id: 'msg-old',
            campaign_id: 'camp-1',
            system_kind: null,
            channel: 'inbox',
            status: 'sent',
            subject: 'Старое напоминание',
            body: 'Мы скучаем по вашим тренировкам.',
            action_path: null,
            reason_code: 'ABSENCE_THRESHOLD_REACHED',
            read_at: '2026-12-01T10:00:00Z',
            sent_at: '2026-12-01T09:00:00Z',
            created_at: '2026-12-01T09:00:00Z',
          },
        ],
        unread_count: 0,
        has_history: true,
      },
    }),
  )

  await page.reload()
  await expect(page.getByText('Новых сообщений пока нет')).toBeVisible()
  await expect(page.getByText('Старое напоминание')).toBeVisible()
})

test('marks a message read on click and navigates via action_path', async ({ page }) => {
  const readCalls = []
  let message = {
    id: 'msg-return-1',
    campaign_id: null,
    system_kind: 'return_plan_review',
    channel: 'inbox',
    status: 'sent',
    subject: 'С возвращением в клуб',
    body: 'После перерыва стоит проверить актуальность вашего плана.',
    action_path: '/app/plans/current',
    reason_code: 'RETURN_AFTER_BREAK',
    read_at: null,
    sent_at: '2026-12-14T10:00:00Z',
    created_at: '2026-12-14T10:00:00Z',
  }

  await page.route('**/api/v1/messages/preferences', (route) => route.fulfill({ json: defaultPrefs }))
  await page.route('**/api/v1/messages', (route) =>
    route.fulfill({ json: { items: [message], unread_count: message.read_at ? 0 : 1, has_history: true } }),
  )
  await page.route('**/api/v1/messages/msg-return-1/read', (route) => {
    readCalls.push(route.request().method())
    message = { ...message, read_at: '2026-12-14T10:05:00Z' }
    return route.fulfill({ json: message })
  })
  await page.route('**/api/v1/plans/current', (route) => route.fulfill({ json: { current: null } }))

  await page.goto('/app/messages')
  const card = page.locator('article').filter({ hasText: 'С возвращением в клуб' })
  await expect(card.getByText('Новое')).toBeVisible()

  await card.getByRole('button', { name: /С возвращением в клуб/ }).click()
  expect(readCalls).toEqual(['POST'])
  await expect(card.getByText('Прочитано')).toBeVisible()
  await expect(page.getByText('Новых сообщений пока нет')).toBeVisible()

  await card.getByRole('link', { name: 'Пересмотреть план' }).click()
  await expect(page).toHaveURL(/\/app\/plans\/current$/)
})

test('updates delivery preferences, handles network retry, and redirects on 401', async ({ page }) => {
  let prefs = { ...defaultPrefs }
  let failOnce = true
  const putBodies = []

  await page.route('**/api/v1/messages', (route) => {
    if (failOnce) {
      failOnce = false
      return route.abort('failed')
    }
    return route.fulfill({ json: { items: [], unread_count: 0, has_history: false } })
  })
  await page.route('**/api/v1/messages/preferences', async (route) => {
    if (route.request().method() === 'GET') {
      return route.fulfill({ json: prefs })
    }
    const body = route.request().postDataJSON()
    putBodies.push(body)
    prefs = { ...body }
    return route.fulfill({ json: prefs })
  })

  await page.goto('/app/messages')
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Сохранить настройки' })).toHaveCount(0)
  await expect(page.getByLabel('Email для уведомлений')).toHaveCount(0)
  await page.getByRole('button', { name: 'Повторить' }).click()
  await expect(page.getByText('У вас пока нет сообщений')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Сохранить настройки' })).toBeVisible()

  await page.getByLabel('Дублировать на email').check()
  await page.getByLabel('Email для уведомлений').fill('client@example.test')
  await page.getByRole('button', { name: 'Сохранить настройки' }).click()

  expect(putBodies).toEqual([
    { inbox_enabled: true, email_enabled: true, email_address: 'client@example.test' },
  ])
  await expect(page.getByRole('status').filter({ hasText: 'Настройки доставки сохранены' })).toBeVisible()

  await page.unroute('**/api/v1/messages')
  await page.route('**/api/v1/messages', (route) =>
    route.fulfill({ status: 401, json: { error: { code: 'UNAUTHORIZED', message: 'Требуется вход' } } }),
  )
  await page.route('**/api/v1/clients/me/questionnaire', (route) =>
    route.fulfill({ status: 401, json: { error: { code: 'UNAUTHORIZED', message: 'Требуется вход' } } }),
  )

  await page.reload()
  await expect(page).toHaveURL(/\/app\/login$/)
})
