// Streamed jobs: a board with no card whose printer_hub takes printer.data
// (the ESP images) gets the bitmap over the websocket instead of as a file.
import { test, expect } from '@playwright/test';
import { op, putFile, settle, listDir, jobs, PL70E, P21 } from './helpers.js';

/** A fresh mock with no SD card and a streaming hub, `printer` saved as current. */
async function boot(page, printer, set = {}) {
  await page.goto('/printer/');
  await op(page, 'test.reset');
  await op(page, 'test.set', { sd: false, stream: true, ...set });
  await page.evaluate(() => localStorage.clear());
  await putFile(page, 'printer/printers.json', JSON.stringify({
    version: 1, current: printer.addr,
    printers: [{ calibration: {}, auto_reconnect: true, copies: 1, density: null, speed: -1, ...printer }],
  }));
  await settle(page);
  await page.goto('/printer/');
  await page.waitForFunction(() => window.btgwPrinter && window.btgwPrinter.state.boardReady);
  await expect(page.locator('#status')).toContainText('connected', { timeout: 5000 });
}

const done = async (page, n) => {
  await expect.poll(async () => (await jobs(page)).filter((j) => j.state === 'done').length, { timeout: 15000 }).toBe(n);
  return jobs(page);
};

test('a 4x6 PL70e label streams in chunks, with no job file written', async ({ page }) => {
  await boot(page, PL70E, { stream_busy: 7 });
  await page.click('#print');
  const [j] = await done(page, 1);
  expect(j.stream).toBe(true);
  expect(j.params).toMatchObject({ source: 'stream', width_dots: 812, rows: 1218, copies: 1, all_black: false });
  expect(j.params.path).toBeUndefined();
  expect(j.bytes).toBe(102 * 1218);
  // the whole bitmap arrived: an empty label is all white (black_bit 0: 0xff)
  const bytes = Buffer.from(j.b64, 'base64');
  expect(bytes.length).toBe(102 * 1218);
  expect(bytes.every((b) => b === 0xff)).toBe(true);
  expect(j.data_ops).toBeGreaterThanOrEqual(Math.ceil(102 * 1218 / 640));
  expect(j.waits).toBeGreaterThan(0);   // "no room" answers were sent again
  await expect(page.locator('#status')).toContainText('printed 1 label');
  expect((await listDir(page, 'printer/var')).map((f) => f.name || f)).not.toContain('job.bin');
});

test('copies stream as one job each', async ({ page }) => {
  await boot(page, { ...P21, copies: 2 });   // the saved printer's copy count
  await page.click('#print');
  const js = await done(page, 2);
  expect(js.map((j) => j.params.copies)).toEqual([1, 1]);
  expect(js.every((j) => j.stream && j.params.width_dots === 96)).toBe(true);
  expect(js[0].sha256).toBe(js[1].sha256);
});

test('with a card the job is still a file, even when the hub could stream', async ({ page }) => {
  await boot(page, P21, { sd: true });
  await page.click('#print');
  const [j] = await done(page, 1);
  expect(j.stream).toBeUndefined();
  expect(j.params.path).toBe('sd/printer/var/job.bin');
});
