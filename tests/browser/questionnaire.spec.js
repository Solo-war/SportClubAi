import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

test('мобильный каркас кабинета сохраняет фокус и помещается на экране', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/app/login')

  await expect(page.getByRole('heading', { name: 'Вход в кабинет' })).toBeVisible()
  await expect(page.locator('main.cabinet')).toBeVisible()
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(17, 20, 16)')

  await page.keyboard.press('Tab')
  await expect(page.getByLabel('Логин')).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByLabel('Пароль')).toBeFocused()
  await expect(page.getByRole('button', { name: 'Войти' })).toBeEnabled()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'Войти' })).toBeFocused()
  expect(await page.locator('body').evaluate((element) => element.scrollWidth)).toBeLessThanOrEqual(390)
})

test('сохраняет анкету и открывает профиль', async ({ page }) => {
  const username = `browser-${randomUUID()}`
  execFileSync('docker', [
    'compose', '-p', process.env.TEST_COMPOSE_PROJECT ?? 'sportclubai-questionnaire-test',
    'exec', '-T', '-e', 'DEMO_PASSWORD', '-e', `DEMO_USERNAME=${username}`,
    'clients', 'python', '-m', 'backend.clients.seed',
  ])
  await page.goto('/')
  await page.getByRole('link', { name: 'Войти в кабинет' }).click()
  await page.getByLabel('Логин').fill(username)
  await page.getByLabel('Пароль').fill(process.env.DEMO_PASSWORD)
  await page.getByRole('button', { name: 'Войти' }).click()
  await expect(page.getByRole('heading', { name: 'Анкета' })).toBeVisible()
  await page.getByLabel('Цель').selectOption('lower_body_strength')
  await page.getByLabel('Тренировочный опыт').selectOption('beginner')
  await page.getByLabel('Занятий в неделю').selectOption('2')
  await page.getByLabel('Вт', { exact: true }).check()
  await page.getByLabel('Пт', { exact: true }).check()
  await page.getByLabel('Максимум минут на занятие').fill('35')
  await page.getByLabel('Оборудования нет').check()
  await page.getByLabel('Известных ограничений нет').check()
  await page.getByRole('button', { name: 'Сохранить черновик' }).click()
  await expect(page.getByRole('status')).toHaveText('Черновик сохранён')
  await page.reload()
  await expect(page.getByLabel('Максимум минут на занятие')).toHaveValue('35')
  await page.getByRole('button', { name: 'Завершить анкету' }).click()
  await expect(page.getByRole('heading', { name: 'Тренировочный профиль' })).toBeVisible()
  await expect(page.getByText('Начальный', { exact: true })).toBeVisible()
  await expect(page.getByText('Оборудование: нет')).toBeVisible()
  await expect(page.getByText('Ограничения: не заявлены')).toBeVisible()
  await expect(page.getByText(/по вашему ответу о тренировочном опыте/)).toBeVisible()
  await page.goto('/app/profile')
  await expect(page.getByText('Начальный', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Редактировать анкету' }).click()
  await expect(page.getByLabel('Максимум минут на занятие')).toHaveValue('35')
  await page.getByLabel('Есть ограничения').check()
  await page.getByRole('button', { name: 'Завершить анкету' }).click()
  await expect(page.getByText('Укажите хотя бы одно ограничение')).toBeVisible()
  await expect(page.getByLabel('Максимум минут на занятие')).toHaveValue('35')

  await page.getByLabel('Известных ограничений нет').check()
  await page.route('**/api/v1/clients/me/questionnaire', async (route) => {
    if (route.request().method() === 'PUT') {
      await route.fulfill({ status: 503, json: { error: { message: 'Справочник временно недоступен' } } })
    } else await route.continue()
  }, { times: 1 })
  await page.getByRole('button', { name: 'Завершить анкету' }).click()
  await expect(page.getByRole('alert')).toHaveText('Справочник временно недоступен')
  await expect(page.getByLabel('Максимум минут на занятие')).toHaveValue('35')

  const path = '/api/v1/clients/me/questionnaire'
  const state = await (await page.request.get(path)).json()
  const competingSave = await page.request.put(path, { data: {
    expected_revision_id: state.revision_id, save_as: 'draft', answers: { ...state.answers, max_session_minutes: 40 },
  } })
  expect(competingSave.status()).toBe(200)
  await page.getByRole('button', { name: 'Сохранить черновик' }).click()
  await expect(page.getByRole('alert')).toContainText('Анкета изменилась')
  await page.getByRole('button', { name: 'Загрузить текущую анкету' }).click()
  await expect(page.getByLabel('Максимум минут на занятие')).toHaveValue('40')
  await page.getByRole('link', { name: 'Посмотреть профиль' }).click()
  await expect(page.getByText('Максимум на занятие: 35 минут')).toBeVisible()
  await expect(page.getByText(/Сейчас открыт черновик/)).toBeVisible()
})
