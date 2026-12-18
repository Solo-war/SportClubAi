import { expect, test } from '@playwright/test'

test('client controls Health Connect consent and imported records', async ({ page }) => {
  let active = false
  let records = []
  await page.route('**/api/v1/workouts/plan-sessions?*', route => route.fulfill({ json: { items: [], has_more: false, load_adjustment_enabled: false } }))
  await page.route('**/api/v1/workouts?*', route => route.fulfill({ json: { items: [], has_more: false } }))
  await page.route('**/api/v1/clients/me/activity-import/consent', route => {
    if (route.request().method() === 'POST') {
      active = true
      records = [{ source_package: 'com.example.synthetic', source_record_id: 'sample', record_type: 'steps', steps: 123,
        start_at: '2026-12-17T10:00:00Z', end_at: '2026-12-17T11:00:00Z', imported_at: '2026-12-17T12:00:00Z' }]
    } else if (route.request().method() === 'DELETE') active = false
    return route.fulfill({ json: { active, revoked_at: null } })
  })
  await page.route(/\/api\/v1\/workouts\/imported-activity(?:\?.*)?$/, route => {
    if (route.request().method() === 'DELETE') { records = []; return route.fulfill({ json: { deleted: 1 } }) }
    return route.fulfill({ json: { items: records, has_more: false } })
  })
  await page.goto('/app/workouts')
  await page.getByText('Активность из Health Connect', { exact: true }).click()
  await expect(page.getByText('Согласие не действует')).toBeVisible()
  await page.getByRole('button', { name: 'Разрешить импорт шагов и занятий' }).click()
  await expect(page.getByText('Согласие действует')).toBeVisible()
  await page.getByText('Активность из Health Connect', { exact: true }).click()
  await page.getByText('Активность из Health Connect', { exact: true }).click()
  await expect(page.getByText('Шаги — 123', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: 'Отозвать согласие' }).click()
  await expect(page.getByText('Согласие не действует')).toBeVisible()
  await expect(page.getByText('Шаги — 123', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: 'Удалить импортированные записи', exact: true }).click()
  await page.getByRole('button', { name: 'Подтвердить удаление импортированных записей' }).click()
  await expect(page.getByText('Импортированных записей пока нет.')).toBeVisible()
})
