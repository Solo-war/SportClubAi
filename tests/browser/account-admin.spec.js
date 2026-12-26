import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'
import { ownedLiveProject } from './live-project.js'

const project = process.env.TEST_COMPOSE_PROJECT
const password = process.env.DEMO_PASSWORD

test('администратор управляет назначениями и отзываемой сессией', async ({ page, browser }) => {
  test.skip(!ownedLiveProject(), 'Нужен изолированный тестовый проект')
  const suffix = randomUUID().slice(0, 8)
  const admin = `admin-${suffix}`
  const staff = `staff-${suffix}`
  const client = `client-${suffix}`
  execFileSync('docker', ['compose', '-p', project, 'exec', '-T', '-e', `ADMIN_USERNAME=${admin}`, '-e', `ADMIN_PASSWORD=${password}`, 'clients', 'python', '-m', 'backend.clients.admin_api'])
  await page.goto('/app/login')
  await page.getByLabel('Логин').fill(admin)
  await page.getByLabel('Пароль').fill(password)
  await page.getByRole('button', { name: 'Войти' }).click()
  await expect(page).toHaveURL(/\/admin\/accounts$/)
  for (const [username, role] of [[staff, 'staff'], [client, 'client']]) {
    await page.getByLabel('Логин новой записи').fill(username)
    await page.getByLabel('Начальный пароль').fill(password)
    await page.getByLabel('Роль новой записи').selectOption(role)
    await page.getByRole('button', { name: 'Создать учётную запись' }).click()
    await expect(page.getByRole('heading', { name: username, exact: true })).toBeVisible()
  }
  const coach = page.getByRole('article').filter({ has: page.getByRole('heading', { name: staff, exact: true }) })
  await coach.getByLabel('Клиент для назначения').selectOption({ label: client })
  await coach.getByRole('button', { name: 'Назначить', exact: true }).click()
  await expect(coach.getByRole('button', { name: `Отозвать ${client}` })).toBeVisible()
  const staffContext = await browser.newContext({ baseURL: process.env.TEST_ORIGIN })
  try {
    expect((await staffContext.request.post('/api/v1/auth/login', { data: { username: staff, password } })).status()).toBe(200)
    expect((await staffContext.request.get('/api/v1/admin/accounts')).status()).toBe(403)
    await page.getByRole('link', { name: 'Общеклубные кампании' }).click()
    await expect(page).toHaveURL(/\/admin\/campaigns$/)
    const campaign = `Клубная ${suffix}`
    await page.getByLabel('Название кампании').fill(campaign)
    await page.getByLabel('Заголовок сообщения').fill('Учебное напоминание')
    await page.getByLabel('Текст сообщения').fill('Проверьте расписание.')
    const createdResponse = page.waitForResponse(response => response.request().method() === 'POST' && response.url().endsWith('/staff/engagement/campaigns'))
    await page.getByRole('button', { name: 'Создать кампанию' }).click()
    const created = await (await createdResponse).json()
    await expect(page.getByRole('article').filter({ hasText: campaign }).getByText('Весь клуб')).toBeVisible()
    const trainerCampaigns = await (await staffContext.request.get('/api/v1/staff/engagement/campaigns')).json()
    expect(trainerCampaigns.items.some(item => item.id === created.id)).toBe(false)
    expect((await staffContext.request.get(`/api/v1/staff/engagement/campaigns/${created.id}/audience`)).status()).toBe(404)
    expect((await staffContext.request.patch(`/api/v1/staff/engagement/campaigns/${created.id}`, { data: { status: 'paused' } })).status()).toBe(404)
    await page.getByRole('link', { name: 'Учётные записи' }).click()
    await coach.getByRole('button', { name: `Отозвать ${client}` }).click()
    await expect(coach.getByRole('button', { name: `Отозвать ${client}` })).toHaveCount(0)
    await coach.getByRole('button', { name: 'Заблокировать', exact: true }).click()
    await expect(coach.getByRole('button', { name: 'Разблокировать', exact: true })).toBeVisible()
    expect((await staffContext.request.get('/api/v1/auth/session')).status()).toBe(401)
  } finally {
    await staffContext.close()
  }
  await page.evaluate(() => sessionStorage.setItem('sportclubai.pending-plan-request:test', 'old'))
  await page.getByRole('button', { name: 'Выйти', exact: true }).click()
  await expect(page).toHaveURL(/\/app\/login$/)
  expect((await page.request.get('/api/v1/auth/session')).status()).toBe(401)
  expect(await page.evaluate(() => sessionStorage.getItem('sportclubai.pending-plan-request:test'))).toBeNull()
})
