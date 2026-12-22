import { test as base, expect, type Page } from '@playwright/test'

/** Fails a test when the page logs an error, unless the test expects refused input. */
export const test = base.extend<{ allowRefusedInput: boolean; watchConsole: void }>({
  allowRefusedInput: [false, { option: true }],
  watchConsole: [
    async ({ page, allowRefusedInput }, use) => {
      const problems: string[] = []
      page.on('pageerror', (error) => problems.push(error.message))
      page.on('console', (message) => {
        if (!['error', 'warning'].includes(message.type())) return
        if (allowRefusedInput && message.text().includes('422')) return
        // The animation library prints this note in development when Windows reduces motion.
        if (message.text().startsWith('You have Reduced Motion enabled')) return
        problems.push(message.text())
      })
      await use()
      expect(problems, 'browser console').toEqual([])
    },
    { auto: true },
  ],
})

export { expect }
export const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
export const output = (page: Page) => page.getByTestId('output')
