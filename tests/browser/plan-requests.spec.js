import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'

const results = JSON.parse(readFileSync(new URL('../fixtures/plan-responses.json', import.meta.url)))
const path = '/api/v1/plans/requests'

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
