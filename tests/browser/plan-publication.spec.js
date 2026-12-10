import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'

const ready = JSON.parse(readFileSync(new URL('../fixtures/plan-responses.json', import.meta.url))).options_ready
const { publication, current } = JSON.parse(readFileSync(
  new URL('../fixtures/plan-publication-responses.json', import.meta.url),
))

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
