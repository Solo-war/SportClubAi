import { expect, test } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'

test('публикует план и восстанавливает допуск после изменения анкеты', async ({ page }) => {
  const username = `publication-${randomUUID()}`
  execFileSync('docker', [
    'compose', '-p', process.env.TEST_COMPOSE_PROJECT, 'exec', '-T',
    '-e', 'DEMO_PASSWORD', '-e', `DEMO_USERNAME=${username}`,
    'clients', 'python', '-m', 'backend.clients.seed',
  ])
  await page.goto('/app/login')
  await page.getByLabel('Логин').fill(username)
  await page.getByLabel('Пароль').fill(process.env.DEMO_PASSWORD)
  await page.getByRole('button', { name: 'Войти' }).click()
  await expect(page.getByRole('heading', { name: 'Анкета' })).toBeVisible()

  const answers = {
    goal_code: 'lower_body_strength', experience_level: 'beginner', sessions_per_week: 2,
    available_weekdays: [2, 5], max_session_minutes: 35, preferred_session_minutes: 25,
    available_equipment_ids: [], limitations_status: 'none_confirmed', limitation_iris: [],
  }
  const questionnaire = '/api/v1/clients/me/questionnaire'
  let saved = await page.request.put(questionnaire, {
    data: { expected_revision_id: null, save_as: 'complete', answers },
  })
  expect(saved.status()).toBe(200)
  await page.goto('/app/profile')
  await page.getByRole('link', { name: 'Подобрать план' }).click()
  await page.getByRole('button', { name: 'Подобрать варианты' }).click()
  await page.getByRole('button', { name: 'Выбрать', exact: true }).first().click()
  let committed
  let release
  let attempts = 0
  let firstVersion
  const ready = new Promise((resolve) => { committed = resolve })
  const dropped = new Promise((resolve) => { release = resolve })
  await page.route('**/api/v1/plans/requests/*/confirm', async (route) => {
    attempts += 1
    const response = await route.fetch()
    const result = await response.json()
    if (attempts === 1) {
      expect(response.status()).toBe(201)
      firstVersion = result.plan_version_id
      committed()
      await dropped
      await route.abort()
    } else {
      expect(response.status()).toBe(200)
      expect(result.plan_version_id).toBe(firstVersion)
      await route.fulfill({ response })
    }
  })
  const confirmButton = page.getByRole('button', { name: 'Подтвердить план' })
  await confirmButton.click()
  await ready
  await expect(confirmButton).toBeDisabled()
  await confirmButton.dispatchEvent('click')
  expect(attempts).toBe(1)
  release()
  await expect(page.getByRole('button', { name: 'Повторить подтверждение' })).toBeVisible()
  await page.getByRole('button', { name: 'Повторить подтверждение' }).click()
  await expect(page.getByRole('heading', { name: 'Мой план' })).toBeVisible()
  await expect(page.getByText('План доступен к выполнению')).toBeVisible()
  await expect(page.locator('.plan-state--active')).toBeVisible()
  await expect(page.locator('.session-grid .session')).toHaveCount(2)
  expect(attempts).toBe(2)
  await page.setViewportSize({ width: 390, height: 900 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.reload()
  await expect(page.getByText('План доступен к выполнению')).toBeVisible()

  const revision = (await (await page.request.get(questionnaire)).json()).revision_id
  saved = await page.request.put(questionnaire, {
    data: { expected_revision_id: revision, save_as: 'complete',
      answers: { ...answers, preferred_session_minutes: 30 } },
  })
  expect(saved.status()).toBe(200)
  await page.reload()
  await expect(page.getByText('Условия изменились. Проверьте план перед выполнением.')).toBeVisible()
  await expect(page.locator('.plan-state--blocked')).toBeVisible()
  await page.getByRole('button', { name: 'Проверить план' }).click()
  await expect(page.getByText('План доступен к выполнению')).toBeVisible()
  await page.goto('/app/profile')
  await expect(page.getByRole('link', { name: 'Мой план' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Подобрать план' })).toHaveCount(0)
})
