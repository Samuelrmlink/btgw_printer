// The Printers dialog's Scan button used to sit on the "Scan for" menu:
// the select was width:100% beside its label, so it overflowed the row and
// the right-aligned buttons landed on it. Label, select, and buttons are one
// row now; the select shrinks instead.
import { test, expect } from '@playwright/test';
import { fresh } from './helpers.js';

function intersects(a, b) {
  return a.x < b.x + b.width - 0.5
    && a.x + a.width > b.x + 0.5
    && a.y < b.y + b.height - 0.5
    && a.y + a.height > b.y + 0.5;
}

test('Scan does not overlap the Scan for menu', async ({ page }) => {
  await fresh(page);
  await page.click('#printer-btn');
  const fam = page.locator('#printers-family');
  await expect(fam.locator('option', { hasText: 'Nelko PL70e-BT' })).toHaveCount(1);
  await fam.selectOption({ label: 'Nelko PL70e-BT' });
  const scan = page.locator('#printers-scan');
  const close = page.locator('#printers-close');

  for (const width of [1400, 390]) {
    await page.setViewportSize({ width, height: 860 });
    const familyBox = await fam.boundingBox();
    const scanBox = await scan.boundingBox();
    const closeBox = await close.boundingBox();
    expect(familyBox, `select box at ${width}`).toBeTruthy();
    expect(scanBox, `scan box at ${width}`).toBeTruthy();
    expect(closeBox, `close box at ${width}`).toBeTruthy();
    expect(intersects(familyBox, scanBox), `select overlaps Scan at ${width}`).toBe(false);
    expect(intersects(familyBox, closeBox), `select overlaps Close at ${width}`).toBe(false);
    expect(scanBox.x).toBeGreaterThanOrEqual(familyBox.x + familyBox.width - 0.5);
    expect(closeBox.x).toBeGreaterThanOrEqual(scanBox.x + scanBox.width - 0.5);
    expect(familyBox.width).toBeGreaterThan(40);
    for (const box of [familyBox, scanBox, closeBox]) {
      expect(box.x).toBeGreaterThanOrEqual(-0.5);
      expect(box.y).toBeGreaterThanOrEqual(-0.5);
      expect(box.x + box.width).toBeLessThanOrEqual(width + 0.5);
      expect(box.y + box.height).toBeLessThanOrEqual(860.5);
    }
    await scan.click({ trial: true });
    await close.click({ trial: true });
  }
});
