/** Navigation, modes, themes, animation controls, testing, learning and layout. */
import { readFileSync } from 'node:fs'
import { button, expect, output, test } from './fixtures'

const PAGES = [
  ['Overview', '/', 'Welcome to TUF SecureLab'], ['Traffic Analysis', '/traffic', 'Traffic Analysis'], ['Hashing & Integrity', '/hashing', 'Hashing & Integrity'],
  ['Caesar Cipher', '/ciphers/caesar', 'Caesar Cipher'], ['Columnar Transposition', '/ciphers/columnar', 'Columnar Transposition'], ['Playfair Cipher', '/ciphers/playfair', 'Playfair Cipher'],
  ['Round Function', '/des/round', 'DES Round Function'], ['Key Generation', '/des/keys', 'DES Key Generation'], ['Diffie-Hellman', '/diffie-hellman', 'Diffie-Hellman'],
  ['Testing Center', '/testing', 'Testing Center'], ['Learning Center', '/learning', 'Learning Center'], ['Project Information', '/project', 'Project Information'], ['Settings', '/settings', 'Settings'],
]

test('Every sidebar link opens its page', async ({ page }) => {
  await page.goto('/')
  const menu = page.getByRole('navigation', { name: 'Main navigation' })
  for (const [label, url, heading] of PAGES) {
    await menu.getByRole('link', { name: label, exact: true }).click()
    await expect(page).toHaveURL(url)
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible()
  }
  await expect(page.getByText('Python ready')).toBeVisible()
})

test('Mode and theme switches keep inputs and results', async ({ page }) => {
  await page.goto('/diffie-hellman')
  await page.getByLabel('Private value a, Amin Campus').fill('7')
  await button(page, 'Execute').click()
  const before = await output(page).textContent()
  await button(page, 'Technical').click()
  await expect(page.getByRole('heading', { name: 'Square-and-multiply trace' })).toBeVisible()
  await expect(output(page)).toHaveText(before!)
  await expect(page.getByLabel('Private value a, Amin Campus')).toHaveValue('7')
  await button(page, 'Simple').click()
  await expect(page.getByRole('heading', { name: 'Square-and-multiply trace' })).toHaveCount(0)
  await button(page, 'Switch to light theme').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await expect(output(page)).toHaveText(before!)
  await page.getByRole('link', { name: 'Settings', exact: true }).click()
  await page.getByRole('link', { name: 'Diffie-Hellman', exact: true }).click()
  await expect(output(page)).toHaveText(before!)
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
})

test('Animation controls work', async ({ page }) => {
  await page.goto('/des/round')
  await button(page, 'Load Example').click()
  const step = page.getByTestId('step-indicator')
  await expect(step).toHaveText('Step 1 of 15')
  await expect(button(page, 'Previous step')).toBeDisabled()
  await button(page, 'Next step').click()
  await button(page, 'Next step').click()
  await button(page, 'Previous step').click()
  await expect(step).toHaveText('Step 2 of 15')
  await page.getByLabel('Animation speed').selectOption('4')
  await button(page, 'Play').click()
  await expect(step).toHaveText('Step 4 of 15')
  await button(page, 'Pause').click()
  const stopped = await step.textContent()
  await page.waitForTimeout(900)
  await expect(step).toHaveText(stopped!)
  await button(page, 'Replay').click()
  await expect(step).toHaveText('Step 1 of 15')
  await expect(step).toHaveText('Step 3 of 15')
})

test('Reduced motion keeps every control working', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/ciphers/caesar')
  await expect(page.locator('html')).toHaveAttribute('data-reduced-motion', 'true')
  await button(page, 'Load Example').click()
  await button(page, 'Next step').click()
  await expect(page.getByTestId('step-indicator')).toHaveText('Step 2 of 20')
})

test('Testing Center runs, filters and exports real results', async ({ page }) => {
  await page.goto('/testing')
  const summary = page.getByTestId('test-summary')
  await expect(summary).toContainText('0 passed, 0 failed, 7 not run. Manual T1: pending')
  await button(page, 'Run T8').click()
  await expect(summary).toContainText('1 passed, 0 failed, 6 not run')
  await button(page, 'Run all eligible tests').click()
  await expect(summary).toContainText('7 passed, 0 failed, 0 not run. Manual T1: pending')
  await button(page, 'Passed').click()
  await expect(page.getByTestId(/^row-T/)).toHaveCount(7)
  await button(page, 'Not run').click()
  await expect(page.getByTestId('row-T1')).toBeVisible()
  await button(page, 'All').click()
  await button(page, 'Details of T6').click()
  await expect(page.getByRole('dialog')).toContainText('32 -> 48 -> 48 -> 32 -> 32')
  await page.keyboard.press('Escape')
  for (const format of ['CSV', 'JSON']) {
    const download = page.waitForEvent('download')
    await button(page, format).click()
    const text = readFileSync(await (await download).path(), 'utf8')
    expect(text).toContain('manual pending')
    if (format === 'JSON') expect(JSON.parse(text).tests.filter((t: { status: string }) => t.status === 'passed')).toHaveLength(7)
  }
})

test('T1 needs a complete manual record', async ({ page }) => {
  await page.goto('/testing')
  await button(page, 'Details of T1').click()
  await button(page, 'Save record').click()
  await expect(page.getByRole('alert')).toContainText('Fill in every field')
  await page.getByLabel('Close', { exact: true }).click()
  await expect(page.getByTestId('test-summary')).toContainText('Manual T1: pending')
})

test('Guided demonstration visits every stop with a running example', async ({ page }) => {
  await page.goto('/')
  await button(page, 'Start guided demo').click()
  const guide = page.getByRole('region', { name: 'Guided demonstration' })
  for (let stop = 1; stop < 11; stop++) {
    await expect(guide).toContainText(`${stop}/11`)
    await guide.getByRole('button', { name: 'Next stop' }).click()
    if (stop === 9) await expect(output(page)).toContainText('K1 = 2')
  }
  await expect(page).toHaveURL('/testing')
  await guide.getByRole('button', { name: 'Finish' }).click()
  await expect(guide).toHaveCount(0)
})

test('CIA triad and concept check respond', async ({ page }) => {
  await page.goto('/')
  await button(page, 'Availability').click()
  await expect(page.getByText('Can we use it now?')).toBeVisible()
  await page.getByRole('link', { name: 'Learn about the triad' }).click()
  await button(page, 'Integrity').click()
  await expect(page.getByText('Not quite.')).toBeVisible()
  await button(page, 'Availability').click()
  await expect(page.getByText('Correct.')).toBeVisible()
  await expect(page.getByText('1 of 12 questions answered correctly')).toBeVisible()
})

test.describe('invalid input', () => {
  test.use({ allowRefusedInput: true })
  for (const [url, label, value, message] of [
    ['/ciphers/caesar', 'Message', '', 'The message is empty'], ['/ciphers/caesar', 'Shift', 'three', 'must be a whole number'],
    ['/ciphers/columnar', 'Keyword', 'K3Y', 'only the letters A to Z'], ['/ciphers/playfair', 'Message', '12345', 'no letters from A to Z'],
    ['/des/round', 'Right half R (32 bits)', '0'.repeat(31), '31 were entered'], ['/des/round', 'Round key K (48 bits)', '2'.repeat(48), 'only 0 and 1'],
    ['/des/keys', 'Example key (64 bits)', '101', 'exactly 64 bits'], ['/diffie-hellman', 'Public prime p', '21', '21 = 3 x 7'],
  ]) {
    test(`${url} ${label} "${value.slice(0, 8)}" gives a clear message`, async ({ page }) => {
      await page.goto(url)
      await page.getByLabel(label, { exact: true }).fill(value)
      await button(page, 'Execute').click()
      await expect(page.getByText(message).first()).toBeVisible()
      await expect(output(page)).toHaveCount(0)
      await expect(page.locator('body')).not.toContainText(/Traceback|pydantic|undefined|NaN/)
    })
  }
})

test.describe('small screen', () => {
  test.use({ viewport: { width: 375, height: 812 } })
  for (const [, url] of PAGES) {
    test(`${url} fits a phone`, async ({ page }) => {
      await page.goto(url)
      const example = button(page, 'Load Example')
      if (await example.count()) await example.click()
      await page.waitForTimeout(500)
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375)
    })
  }
  test('the menu opens and navigates', async ({ page }) => {
    await page.goto('/')
    await button(page, 'Open menu').click()
    await page.getByRole('dialog', { name: 'Menu' }).getByRole('link', { name: 'Diffie-Hellman' }).click()
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Diffie-Hellman')
    await expect(page.getByRole('dialog', { name: 'Menu' })).toHaveCount(0)
  })
})
