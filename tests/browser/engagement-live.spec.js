import { ownedLiveProject } from './live-project.js'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

const project = process.env.TEST_COMPOSE_PROJECT
const liveOrigin = process.env.LIVE_ENGAGEMENT_ORIGIN || process.env.TEST_ORIGIN
const mailpitOrigin = (process.env.MAILPIT_ORIGIN || 'http://127.0.0.1:8026').replace(/\/$/, '')
const api = '/api/v1'
const demoPassword = process.env.DEMO_PASSWORD || 'demo123'

if (process.env.LIVE_ENGAGEMENT_ORIGIN) {
  test.use({ baseURL: process.env.LIVE_ENGAGEMENT_ORIGIN })
}

test.skip(
  !(/^sportclubai-engagement-(test|fresh)$/.test(project || '') || Boolean(process.env.LIVE_ENGAGEMENT_ORIGIN) || ownedLiveProject()),
  'Нужен изолированный Compose-проект sportclubai-engagement-test',
)

function compose(...args) {
  return execFileSync('docker', ['compose', '-p', project || 'sportclubai-engagement-test', ...args], {
    encoding: 'utf8',
  }).trim()
}

function seedActors() {
  const client = { id: randomUUID(), role: 'client' }
  const staff = { id: randomUUID(), role: 'staff' }
  compose(
    'exec', '-T', '-e', `DEMO_PASSWORD=${demoPassword}`,
    'clients', 'python', '-c',
    `
import os, secrets, sys
from uuid import UUID
from backend.clients.auth import Client, StaffClientAccess, password_hash
from backend.clients.db import Session

client_id, staff_id = map(UUID, sys.argv[1:])
password = os.environ["DEMO_PASSWORD"]
with Session.begin() as db:
    for actor, role in [(client_id, "client"), (staff_id, "staff")]:
        salt = secrets.token_hex(16)
        digest = password_hash(password, salt)
        db.add(Client(id=actor, username=str(actor), role=role, password_hash=f"{salt}:{digest}"))
    db.flush()
    db.add(StaffClientAccess(staff_id=staff_id, client_id=client_id))
`,
    client.id,
    staff.id,
  )
  return { client, staff }
}

async function body(response, status) {
  const text = await response.text()
  expect(response.status(), text).toBe(status)
  return JSON.parse(text)
}

async function post(request, path, data, status = 201, key = randomUUID()) {
  return body(await request.post(api + path, { data, headers: { 'Idempotency-Key': key } }), status)
}

async function prepareClientPlan(request, clientId) {
  await post(request, '/auth/login', { username: clientId, password: demoPassword }, 200)
  await body(
    await request.put(`${api}/clients/me/questionnaire`, {
      data: {
        expected_revision_id: null,
        save_as: 'complete',
        answers: {
          goal_code: 'lower_body_strength',
          experience_level: 'beginner',
          sessions_per_week: 2,
          available_weekdays: [2, 5],
          max_session_minutes: 35,
          preferred_session_minutes: 25,
          available_equipment_ids: [],
          limitations_status: 'none_confirmed',
          limitation_iris: [],
        },
      },
    }),
    200,
  )
  const selection = await post(request, '/plans/requests', { mode: 'new_plan' }, 201)
  await post(
    request,
    `/plans/requests/${selection.request_id}/confirm`,
    { option_id: selection.options[0].option_id },
    201,
  )
}

async function toLocalInput(page, timestampMs) {
  return page.evaluate((ts) => {
    const date = new Date(ts)
    return new Date(ts - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 19)
  }, timestampMs)
}

async function mailpitMessagesFor(request, email) {
  const response = await request.get(`${mailpitOrigin}/api/v1/messages`)
  expect(response.status()).toBe(200)
  const data = await response.json()
  const target = email.toLowerCase()
  return (data.messages || []).filter((msg) =>
    (msg.To || []).some((entry) => (entry.Address || '').toLowerCase() === target),
  )
}

test('сквозной браузерный сценарий: кампания, посещение, сообщения, Mailpit и история отправок', async ({ browser }) => {
  test.setTimeout(60_000)
  const { client, staff } = seedActors()
  const uid = randomUUID().slice(0, 8)
  const campaignName = `Live кампания ${uid}`
  const subject = `Тренировка ждёт ${uid}`
  const emailAddress = `browser-${uid}@example.test`

  const setupContext = await browser.newContext(liveOrigin ? { baseURL: liveOrigin } : undefined)
  const staffContext = await browser.newContext(liveOrigin ? { baseURL: liveOrigin } : undefined)
  const clientContext = await browser.newContext(liveOrigin ? { baseURL: liveOrigin } : undefined)
  const staffPage = await staffContext.newPage()
  const clientPage = await clientContext.newPage()
  let createdCampaignId = null

  try {
    await prepareClientPlan(setupContext.request, client.id)
    await setupContext.close()

    // 1. Staff logs in and creates campaign on /staff/engagement/campaigns
    await staffPage.goto('/app/login')
    await staffPage.getByLabel('Логин').fill(staff.id)
    await staffPage.getByLabel('Пароль').fill(demoPassword)
    await staffPage.getByRole('button', { name: 'Войти' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/training\/reviews$/)

    await staffPage.getByRole('navigation', { name: 'Разделы сотрудника' }).getByRole('link', { name: 'Кампании' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/engagement\/campaigns$/)

    await staffPage.getByLabel('Название кампании').fill(campaignName)
    await staffPage.getByLabel('Порог отсутствия (дней)').fill('14')
    await staffPage.getByLabel('Email').check()
    await staffPage.getByLabel('Заголовок сообщения').fill(subject)
    await staffPage.getByLabel('Текст сообщения').fill('Давно не видели вас в зале, загляните в план.')
    await staffPage.getByLabel('Путь действия (необязательно)').fill('/app/plans/current')
    // Start paused so Beat cannot dispatch inbox before the client enables email preferences.
    await staffPage.getByLabel('Начальный статус').selectOption('paused')

    const createRespPromise = staffPage.waitForResponse(
      (resp) => resp.request().method() === 'POST' && resp.url().endsWith('/api/v1/staff/engagement/campaigns'),
    )
    await staffPage.getByRole('button', { name: 'Создать кампанию' }).click()
    const createdCampaign = await body(await createRespPromise, 201)
    createdCampaignId = createdCampaign.id

    const campaignCard = staffPage.locator('article').filter({ hasText: campaignName })
    await expect(campaignCard).toBeVisible()
    await expect(campaignCard.getByText('Приостановлена')).toBeVisible()

    // 2. Staff confirms a visit dated 15 days ago on /staff/training/visits
    await staffPage.getByRole('link', { name: 'Подтверждённые посещения' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/training\/visits$/)
    await staffPage.getByLabel('UUID клиента').fill(client.id)
    await staffPage.getByRole('button', { name: 'Найти посещения' }).click()
    await expect(staffPage.getByText('У клиента пока нет подтверждённых посещений')).toBeVisible()

    const local15d = await toLocalInput(staffPage, Date.now() - 15 * 24 * 60 * 60 * 1000)
    await staffPage.getByLabel('Дата и время посещения').fill(local15d)
    await staffPage.getByRole('button', { name: 'Подтвердить посещение' }).click()
    await expect(staffPage.getByText('Посещение подтверждено')).toBeVisible()

    // Wait for outbox relay delivery by checking audience preview on /staff/engagement/campaigns
    await staffPage.getByRole('navigation', { name: 'Разделы сотрудника' }).getByRole('link', { name: 'Кампании' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/engagement\/campaigns$/)
    const activeCard = staffPage.locator('article').filter({ hasText: campaignName })
    await expect(async () => {
      const btn = activeCard.getByRole('button', { name: /Посмотреть аудиторию|Обновить аудиторию/ })
      await btn.click()
      await expect(activeCard.getByText(client.id)).toBeVisible({ timeout: 2000 })
    }).toPass({ timeout: 15_000, intervals: [500] })
    const candidateRow = activeCard.locator('.audience-table tbody tr').filter({ hasText: client.id })
    await expect(candidateRow).toContainText('15')
    await expect(candidateRow.getByText('Подходит под порог')).toBeVisible()

    // 3. Client logs in and enables email on /app/messages
    await clientPage.goto('/app/login')
    await clientPage.getByLabel('Логин').fill(client.id)
    await clientPage.getByLabel('Пароль').fill(demoPassword)
    await clientPage.getByRole('button', { name: 'Войти' }).click()
    await expect(clientPage).toHaveURL(/\/app\/plans\/current$/)

    await clientPage.getByRole('navigation', { name: 'Основная навигация' }).getByRole('link', { name: 'Сообщения' }).click()
    await expect(clientPage).toHaveURL(/\/app\/messages$/)
    await expect(clientPage.getByText('У вас пока нет сообщений')).toBeVisible()

    await clientPage.getByLabel('Дублировать на email').check()
    await clientPage.getByLabel('Email для уведомлений').fill(emailAddress)
    await clientPage.getByRole('button', { name: 'Сохранить настройки' }).click()
    await expect(clientPage.getByRole('status').filter({ hasText: 'Настройки доставки сохранены' })).toBeVisible()

    // 4. Staff activates campaign and Celery dispatches inbox + Mailpit email
    await activeCard.getByRole('button', { name: 'Возобновить' }).click()
    await expect(activeCard.getByText('Активна')).toBeVisible()

    compose(
      'exec', '-T', 'celery-worker',
      'python', '-c',
      'from backend.engagement.tasks import dispatch_due_campaigns; dispatch_due_campaigns()',
    )

    await expect.poll(async () => (await mailpitMessagesFor(staffPage.request, emailAddress)).length, {
      timeout: 15_000,
    }).toBe(1)

    // 5. Client reads campaign message on /app/messages
    await expect(async () => {
      await clientPage.reload()
      await expect(clientPage.getByText(subject)).toBeVisible({ timeout: 2000 })
    }).toPass({ timeout: 15_000, intervals: [500] })

    const campaignMsgCard = clientPage.locator('article').filter({ hasText: subject })
    await expect(campaignMsgCard.getByText('Новое')).toBeVisible()
    await campaignMsgCard.getByRole('button', { name: new RegExp(subject) }).click()
    await expect(campaignMsgCard.getByText('Прочитано')).toBeVisible()
    await expect(clientPage.getByText('Новых сообщений пока нет')).toBeVisible()

    // 6. Staff confirms fresh visit today -> return-after-break prompt arrives
    await staffPage.getByRole('link', { name: 'Подтверждённые посещения' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/training\/visits$/)
    await staffPage.getByLabel('UUID клиента').fill(client.id)
    await staffPage.getByRole('button', { name: 'Найти посещения' }).click()
    const localToday = await toLocalInput(staffPage, Date.now() - 10_000)
    await staffPage.getByLabel('Дата и время посещения').fill(localToday)
    await staffPage.getByRole('button', { name: 'Подтвердить посещение' }).click()
    await expect(staffPage.getByText('Посещение подтверждено')).toBeVisible()

    // 7. Client reads return prompt on /app/messages and follows «Пересмотреть план» -> /app/plans/current
    await expect(async () => {
      await clientPage.reload()
      await expect(clientPage.getByText('С возвращением! Проверьте текущий план')).toBeVisible({ timeout: 2000 })
    }).toPass({ timeout: 15_000, intervals: [500] })

    const returnCard = clientPage.locator('article').filter({ hasText: 'С возвращением! Проверьте текущий план' })
    await returnCard.getByRole('button', { name: /С возвращением! Проверьте текущий план/ }).click()
    await expect(returnCard.getByText('Прочитано')).toBeVisible()
    await returnCard.getByRole('link', { name: 'Пересмотреть план' }).click()
    await expect(clientPage).toHaveURL(/\/app\/plans\/current$/)
    await expect(clientPage.getByRole('heading', { name: 'Мой план' })).toBeVisible()
    await expect(clientPage.getByText('План доступен к выполнению')).toBeVisible()

    // 8. Staff verifies delivery statuses on /staff/engagement/deliveries
    await staffPage.getByRole('link', { name: 'История отправок' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/engagement\/deliveries$/)
    await staffPage.getByLabel('UUID клиента').fill(client.id)
    await staffPage.getByRole('button', { name: 'Применить' }).click()

    const deliveryCards = staffPage.locator('article.delivery-card')
    await expect(deliveryCards).toHaveCount(3)
    const emailRow = deliveryCards.filter({ hasText: subject }).filter({ hasText: 'Канал: Email' })
    await expect(emailRow.getByText('Отправлено', { exact: true })).toBeVisible()
    await emailRow.getByRole('button', { name: 'Подробности' }).click()
    await expect(emailRow.getByText('Успешно')).toBeVisible()

    const returnRow = deliveryCards.filter({ hasText: 'С возвращением! Проверьте текущий план' })
    await expect(returnRow.getByText('Отправлено', { exact: true })).toBeVisible()
  } finally {
    if (createdCampaignId) {
      await staffPage.request.patch(`${api}/staff/engagement/campaigns/${createdCampaignId}`, {
        data: { status: 'paused' },
      }).catch(() => {})
    }
    await setupContext.close().catch(() => {})
    await staffContext.close().catch(() => {})
    await clientContext.close().catch(() => {})
  }
})
