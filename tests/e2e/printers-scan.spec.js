// Scan starts a timed look and the button becomes Stop. Stop, the S key,
// and closing the dialog each send printer.scan with ms 0 for the same family.
import { test, expect } from '@playwright/test';
import { fresh, op } from './helpers.js';

async function scans(page) {
  return (await op(page, 'test.scans')).scans;
}

test('Scan toggles to Stop, and Stop or Close ends that look', async ({ page }) => {
  await fresh(page);
  await page.click('#printer-btn');
  const scan = page.locator('#printers-scan');
  const family = page.locator('#printers-family');
  await expect(scan).toBeEnabled();
  await expect(scan).toHaveText('Scan');
  const driver = await family.inputValue();

  const stopped = async (starts) => {
    const list = await scans(page);
    const n = list.filter((s) => s.ms === 8000 && s.driver === driver).length;
    const last = list[list.length - 1];
    const lastStart = list.findLastIndex((s) => s.ms === 8000);
    return n === starts && last && last.ms === 0 && last.driver === driver && lastStart >= 0
      && list.slice(lastStart + 1).every((s) => s.ms === 0);
  };

  await scan.click();
  await expect(scan).toHaveText('Stop');
  await expect.poll(async () => (await scans(page)).some((s) => s.ms === 8000 && s.driver === driver)).toBe(true);

  await page.keyboard.press('s');
  await expect(scan).toHaveText('Scan');
  await expect.poll(() => stopped(1)).toBe(true);

  await scan.click();
  await expect(scan).toHaveText('Stop');
  await expect.poll(async () => (await scans(page)).filter((s) => s.ms === 8000).length).toBe(2);
  await page.click('#printers-close');
  await expect(page.locator('#printers')).toBeHidden();
  await expect.poll(() => stopped(2)).toBe(true);
});
