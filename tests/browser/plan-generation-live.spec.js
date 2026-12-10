import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

const questionnaire = '/api/v1/clients/me/questionnaire'
const requests = '/api/v1/plans/requests'
const answers = {
  goal_code: 'lower_body_strength', experience_level: 'beginner', sessions_per_week: 2,
  available_weekdays: [2, 5], max_session_minutes: 35, preferred_session_minutes: 25,
  available_equipment_ids: [], limitations_status: 'none_confirmed', limitation_iris: [],
}

test('подбирает варианты из профиля и переиспользует ручную задачу', async ({ page }) => {
  const username = `plan-browser-${randomUUID()}`
  execFileSync('docker', [
    'compose', '-p', process.env.TEST_COMPOSE_PROJECT ?? 'sportclubai-questionnaire-test',
    'exec', '-T', '-e', 'DEMO_PASSWORD', '-e', `DEMO_USERNAME=${username}`,
    'clients', 'python', '-m', 'backend.clients.seed',
  ])
  await page.goto('/app/login')
  await page.getByLabel('Логин').fill(username)
  await page.getByLabel('Пароль').fill(process.env.DEMO_PASSWORD)
  await page.getByRole('button', { name: 'Войти' }).click()
  await expect(page.getByRole('heading', { name: 'Анкета' })).toBeVisible()

  async function complete(patch = {}) {
    const state = await (await page.request.get(questionnaire)).json()
    const response = await page.request.put(questionnaire, {
      data: { expected_revision_id: state.revision_id, save_as: 'complete', answers: { ...answers, ...patch } },
    })
    expect(response.status()).toBe(200)
    await page.goto('/app/profile')
    await page.getByRole('link', { name: 'Подобрать план' }).click()
    await page.getByRole('button', { name: 'Подобрать варианты' }).click()
    await expect(page).toHaveURL(/\/app\/plans\/requests\/[^/]+$/)
  }

  const titles = page.getByRole('heading', { level: 2 })
  await complete()
  await expect(titles).toHaveText(['Вариант на 25 минут', 'Вариант на 35 минут'])
  await page.reload()
  await expect(titles).toHaveText(['Вариант на 25 минут', 'Вариант на 35 минут'])
  await complete({ preferred_session_minutes: 35 })
  await expect(titles).toHaveText(['Вариант на 35 минут', 'Вариант на 25 минут'])
  await complete({ max_session_minutes: 20, preferred_session_minutes: null })
  await expect(page.getByText('Варианты превышают лимит длительности занятия.')).toBeVisible()

  const firstId = page.url().split('/').at(-1)
  const first = await (await page.request.get(`${requests}/${firstId}`)).json()
  await page.getByRole('link', { name: 'Новый подбор' }).click()
  await page.getByRole('button', { name: 'Подобрать варианты' }).click()
  await expect(page.getByText('Передано сотруднику для проверки')).toBeVisible()
  const secondId = page.url().split('/').at(-1)
  const second = await (await page.request.get(`${requests}/${secondId}`)).json()
  expect(firstId).not.toBe(secondId)
  expect(first.review.review_request_id).toBe(second.review.review_request_id)
})
