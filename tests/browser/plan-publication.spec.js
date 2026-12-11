import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'

const ready = JSON.parse(readFileSync(new URL('../fixtures/plan-responses.json', import.meta.url))).options_ready
const { publication, current } = JSON.parse(readFileSync(
  new URL('../fixtures/plan-publication-responses.json', import.meta.url),
))

for (const width of [1280, 390]) {
  test(`текущий план показывает недельный график и допуск при ширине ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await page.route('**/api/v1/plans/current', (route) => route.fulfill({ json: current }))
    await page.goto('/app/plans/current')
    const sessions = page.locator('.session')
    await expect(sessions).toHaveCount(2)
    await expect(page.locator('.plan-state--active')).toContainText('План доступен к выполнению')
    await expect(sessions.first().locator('.session-duration')).toContainText('25 минут')
    await expect(sessions.first().locator('.exercise-prescription')).toContainText('1 подходов · 1320 секунд')
    const first = await sessions.first().boundingBox()
    const second = await sessions.nth(1).boundingBox()
    expect(first).toBeTruthy()
    expect(second).toBeTruthy()
    if (width > 600) expect(second.x).toBeGreaterThan(first.x)
    else expect(second.y).toBeGreaterThan(first.y)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  })

  for (const [label, blockedReason, action] of [
    ['приостановлен', 'PLAN_PAUSED', 'Уточнить анкету'],
    ['требует проверки', 'REVALIDATION_REQUIRED', 'Проверить план'],
    ['проверка недоступна', 'CHECK_UNAVAILABLE', 'Повторить загрузку'],
  ]) {
    test(`текущий план ${label} при ширине ${width}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await page.route('**/api/v1/plans/current', (route) => route.fulfill({ json: {
        current: { ...current.current, version_status: blockedReason === 'PLAN_PAUSED' ? 'paused' : 'active',
          execution_allowed: false, blocked_reason: blockedReason,
          reason_codes: ['CATALOG_NOT_VERIFIED'] },
      } }))
      await page.goto('/app/plans/current')
      const state = page.locator('.plan-state--blocked')
      await expect(state).toBeVisible()
      await expect(state).toContainText('Сведения об упражнении требуют проверки.')
      await expect(state.getByRole(blockedReason === 'PLAN_PAUSED' ? 'link' : 'button', { name: action })).toBeVisible()
      const stateColor = await state.evaluate((element) => getComputedStyle(element).backgroundColor)
      const sessionColor = await page.locator('.session').first().evaluate((element) => getComputedStyle(element).backgroundColor)
      expect(stateColor).not.toBe(sessionColor)
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
      if (width === 390 && blockedReason === 'REVALIDATION_REQUIRED') {
        const button = state.getByRole('button', { name: action })
        await button.focus()
        expect(await button.evaluate((element) => getComputedStyle(element).outlineStyle)).toBe('solid')
        await page.emulateMedia({ reducedMotion: 'reduce' })
        expect(await button.evaluate((element) => getComputedStyle(element).transitionDuration)).toBe('1e-05s')
      }
    })
  }

  test(`ошибка загрузки текущего плана видна при ширине ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await page.route('**/api/v1/plans/current', (route) => route.fulfill({
      status: 503, json: { error: { code: 'CHECK_UNAVAILABLE', message: 'Сервис временно недоступен' } },
    }))
    await page.goto('/app/plans/current')
    const alert = page.getByRole('alert')
    await expect(alert).toContainText('Сервис временно недоступен')
    await expect(alert.getByRole('button', { name: 'Обновить план' })).toBeVisible()
    await expect(alert).toHaveClass(/plan-error/)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  })
}

test('повторяет подтверждение после потери ответа и открывает текущий план', async ({ page }) => {
  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: ready }))
  await page.route('**/api/v1/plans/current', (route) => route.fulfill({ json: current }))
  const keys = []
  await page.route('**/api/v1/plans/requests/*/confirm', (route) => {
    keys.push(route.request().headers()['idempotency-key'])
    if (keys.length === 1) return route.abort()
    return route.fulfill({ json: publication })
  })
  await page.goto(`/app/plans/requests/${ready.request_id}`)
  await page.getByRole('button', { name: 'Выбрать', exact: true }).first().click()
  await page.getByRole('button', { name: 'Подтвердить план' }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await page.getByRole('button', { name: 'Повторить подтверждение' }).click()
  await expect(page.getByRole('heading', { name: 'Мой план' })).toBeVisible()
  expect(keys[0]).toBeTruthy()
  expect(keys).toEqual([keys[0], keys[0]])
})

test('показывает блокировку и позволяет проверить план', async ({ page }) => {
  let checked = false
  await page.route('**/api/v1/plans/current', (route) => route.fulfill({
    json: checked ? current : {
      current: { ...current.current, execution_allowed: false, blocked_reason: 'REVALIDATION_REQUIRED' },
    },
  }))
  await page.route('**/api/v1/plans/current/revalidate', (route) => {
    checked = true
    return route.fulfill({ json: { ...publication, result: 'passed', execution_allowed: true } })
  })
  await page.goto('/app/plans/current')
  await expect(page.getByText('Условия изменились. Проверьте план перед выполнением.')).toBeVisible()
  await page.getByRole('button', { name: 'Проверить план' }).click()
  await expect(page.getByText('План доступен к выполнению')).toBeVisible()
})

test('устаревший вариант предлагает пересчитать', async ({ page }) => {
  await page.route('**/api/v1/plans/requests/*', (route) => route.fulfill({ json: ready }))
  await page.route('**/api/v1/plans/requests/*/confirm', (route) => route.fulfill({
    status: 409, json: { error: { code: 'STALE_OPTIONS', message: 'Условия изменились' } },
  }))
  await page.goto(`/app/plans/requests/${ready.request_id}`)
  await page.getByRole('button', { name: 'Выбрать', exact: true }).first().click()
  await page.getByRole('button', { name: 'Подтвердить план' }).click()
  await expect(page.getByRole('link', { name: 'Пересчитать варианты' })).toBeVisible()
})

test('после публикации новый подбор предлагает открыть текущий план', async ({ page }) => {
  await page.route('**/api/v1/plans/requests', (route) => route.fulfill({
    status: 409, json: { error: { code: 'PLAN_ALREADY_EXISTS', message: 'У вас уже есть текущий план' } },
  }))
  await page.goto('/app/plans/new')
  await page.getByRole('button', { name: 'Подобрать варианты' }).click()
  await expect(page.getByRole('link', { name: 'Открыть текущий план' })).toBeVisible()
})
