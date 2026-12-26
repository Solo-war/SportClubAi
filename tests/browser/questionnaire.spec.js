import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

test('мобильный каркас кабинета сохраняет фокус и помещается на экране', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/api/v1/auth/session', (route) => route.fulfill({ status: 401, json: { error: { code: 'UNAUTHORIZED', message: 'Войдите в кабинет' } } }))
  await page.goto('/app/login')

  await expect(page.getByRole('heading', { name: 'Вход в кабинет' })).toBeVisible()
  await expect(page.locator('main.cabinet')).toBeVisible()
  await expect(page.locator('.auth-panel')).toBeVisible()
  await expect(page.locator('.auth-panel')).toHaveCSS('background-color', 'rgb(23, 28, 26)')
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(15, 18, 17)')

  await page.keyboard.press('Tab')
  await expect(page.getByLabel('Логин')).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByLabel('Пароль')).toBeFocused()
  await expect(page.getByRole('button', { name: 'Войти' })).toBeEnabled()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'Войти' })).toBeFocused()
  expect(await page.locator('body').evaluate((element) => element.scrollWidth)).toBeLessThanOrEqual(390)
})

test('сохраняет анкету с целью кардио и открывает профиль', async ({ page }) => {
  const username = `browser-${randomUUID()}`
  execFileSync('docker', [
    'compose', '-p', process.env.TEST_COMPOSE_PROJECT ?? 'sportclubai-questionnaire-test',
    'exec', '-T', '-e', 'DEMO_PASSWORD', '-e', `DEMO_USERNAME=${username}`,
    'clients', 'python', '-m', 'backend.clients.seed',
  ])
  await page.goto('/')
  await expect(page.locator('.welcome-panel')).toBeVisible()
  await page.getByRole('link', { name: 'Войти в кабинет' }).click()
  await page.setViewportSize({ width: 1280, height: 900 })
  await expect(page.locator('.auth-panel')).toBeVisible()
  await page.getByLabel('Логин').fill(username)
  await page.getByLabel('Пароль').fill(process.env.DEMO_PASSWORD)
  await page.getByRole('button', { name: 'Войти' }).click()
  await expect(page.getByRole('heading', { name: 'Анкета' })).toBeVisible()
  await expect(page.locator('.questionnaire-section')).toHaveCount(3)
  const goal = page.getByLabel('Цель')
  await expect(goal.getByRole('option', { name: 'Сила нижней части тела' })).toHaveCount(1)
  await expect(goal.getByRole('option', { name: 'Кардиовыносливость' })).toHaveCount(1)
  await goal.selectOption('cardio_endurance')
  await page.getByLabel('Тренировочный опыт').selectOption('beginner')
  const frequency = page.getByLabel('Занятий в неделю')
  for (const value of ['1', '2', '3']) {
    await expect(frequency.locator(`option[value="${value}"]`)).toHaveCount(1)
  }
  await frequency.selectOption('2')
  await page.getByLabel('Вт', { exact: true }).check()
  await page.getByLabel('Пт', { exact: true }).check()
  await page.getByLabel('Максимум минут на занятие').fill('35')
  await page.getByLabel('Оборудования нет').check()
  await page.getByLabel('Известных ограничений нет').check()
  await expect(page.getByLabel('Известных ограничений нет').locator('..')).toHaveCSS('background-color', 'rgb(38, 51, 26)')
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.locator('body').evaluate((element) => element.scrollWidth)).toBeLessThanOrEqual(390)
  await expect(page.getByRole('button', { name: 'Завершить анкету' })).toBeVisible()
  let releaseSave
  const saveGate = new Promise((resolve) => { releaseSave = resolve })
  await page.route('**/api/v1/clients/me/questionnaire', async (route) => {
    if (route.request().method() === 'PUT') await saveGate
    await route.continue()
  }, { times: 1 })
  const saveClick = page.getByRole('button', { name: 'Сохранить черновик' }).click()
  await expect(page.getByRole('button', { name: 'Завершить анкету' })).toBeDisabled()
  releaseSave()
  await saveClick
  await expect(page.getByRole('status')).toHaveText('Черновик сохранён')
  await page.reload()
  await expect(page.getByLabel('Максимум минут на занятие')).toHaveValue('35')
  await page.getByRole('button', { name: 'Завершить анкету' }).click()
  await expect(page.getByRole('heading', { name: 'Тренировочный профиль' })).toBeVisible()
  await expect(page.getByText('Кардиовыносливость', { exact: true })).toBeVisible()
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
  await expect(page.getByRole('alert')).toHaveCSS('background-color', 'rgb(53, 25, 25)')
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

test('переносит длинный IRI ограничения и различает контур поля ввода', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const questionnaire = '/api/v1/clients/me/questionnaire'
  const limitationIri = 'https://example.test/very/long/limitation_identifier_that_should_wrap_on_a_mobile_screen'
  const savedAnswers = { goal_code: 'lower_body_strength', experience_level: 'beginner', sessions_per_week: 2,
    available_weekdays: [2, 5], max_session_minutes: 35, preferred_session_minutes: 25,
    available_equipment_ids: [], limitations_status: 'declared', limitation_iris: [limitationIri] }
  await page.route('**/api/v1/clients/me/questionnaire', (route) => route.fulfill({ json: {
    status: 'completed', revision_id: 'revision-mobile', context_version: 'context-mobile', readiness: 'ready',
    answers: savedAnswers,
    profile_version: 'profile-mobile', profile: { training_level: 'beginner', profile_rule_version: 'v1',
      explanation: 'По ответам анкеты', answers: savedAnswers },
  } }))
  await page.route('**/api/v1/plans/form-options', (route) => route.fulfill({ json: {
    supported_goal_frequency_pairs: [{ goal_code: 'lower_body_strength', sessions_per_week: 2 }],
    equipment: [], limitations: [{ id: limitationIri, label: limitationIri }],
  } }))
  await page.goto('/app/questionnaire')
  const limitation = page.locator('fieldset label').filter({ hasText: limitationIri })
  await expect(limitation).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  const borderColor = await page.getByLabel('Максимум минут на занятие').evaluate((element) => getComputedStyle(element).borderColor)
  expect(borderColor).not.toBe('rgb(65, 74, 61)')
})
