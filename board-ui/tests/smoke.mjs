import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { chromium } from 'playwright-core'
import { AxeBuilder } from '@axe-core/playwright'

const exe = [
  process.env.BOARD_BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find((p) => p && existsSync(p))
const browser = await chromium.launch({ executablePath: exe, headless: true })
try {
  const context = await browser.newContext({
    viewport: { width: 1320, height: 836 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
  })
  const page = await context.newPage()
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  page.setDefaultTimeout(5000)
  await page.addInitScript(() => {
    const when = '2026-12-24T19:23:01+08:00'
    const data = {
      items: Array.from({ length: 22 }, (_, i) => ({
        id: String(i),
        when,
        batch: 'demo-1-2-3',
        name: i === 0 ? '黄金战甲' : '蓝靴',
        color: i === 0 ? '橙色' : '蓝色',
        count: i + 1,
        quantity_label: String(i + 1),
        status: '已进包',
        trip_label: '第 1 趟',
      })),
      runs: [{ when, map: '灰烬之冠 4', duration: 52, result: '通关' }],
      trips: [
        {
          when,
          id: 1,
          map: '灰烬之冠 4',
          duration: 260,
          report: '练习报告 · 收获',
          stored_slots: 1,
          partial: false,
        },
      ],
      sales: [{ when, kind: '商店出售', name: '牛皮靴', quality: '普通', gold: 100, count: 1 }],
      pickups: [{ when, key: 'batch', detail: '黄金战甲', trip_id: 1 }],
      tbh: [{ when, session: when, kind: '通关', detail: '月光森林 20', duration: 62 }],
      preview: {
        updated_at: when,
        items: [{ name: '戒指', page: '背包', slot: 9, decision: '暂缓入库', blocker: true, reason: '待核验' }],
      },
      flags: { paused: true, observer_stop: true },
      status: { map: '灰烬之冠 4', updated_at: when },
      observer: { tbh: { level: '月光森林 20', updated_at: when } },
      warnings: [],
      icons: {},
      stats: {},
    }
    window.calls = []
    // No native bridge and no side effects. Any unplanned request fails the test.
    window.pywebview = {
      api: {
        snapshot: async (rev) => (rev ? { revision: rev } : { revision: '1', data }),
        preferences: async () => ({}),
        save_preferences: async (p) => {
          window.prefs = p
          return true
        },
        export_csv: async (tag, rows) => {
          window.csv = { tag, rows }
          return { ok: true, message: '模拟导出' }
        },
        request: async (action) => {
          window.calls.push(action)
          return { ok: false, message: '禁止执行' }
        },
      },
    }
  })
  await page.goto(new URL('../dist/index.html', import.meta.url).href)
  const checkA11y = async () => {
    const res = await new AxeBuilder({ page }).analyze()
    assert.deepEqual(
      res.violations.map((v) => [v.id, v.nodes[0].target]),
      [],
    )
  }
  const btn = (name) => page.getByRole('button', { name, exact: true })
  const click = (s) => page.locator(s).first().click()
  const esc = () => page.keyboard.press('Escape')
  const text = (s) => page.locator(s).first().innerText()
  await page.waitForSelector('.game')
  await checkA11y()
  assert.equal(await page.locator('.game').count(), 2)
  assert.equal(await text('.ember .status'), '已暂停')
  await page.getByRole('slider').press('Home')
  await page.waitForSelector('.chart-info')
  await esc()
  await click('.date-btn')
  await click('.rdp-day[data-day="2026-12-22"] button')
  await click('.rdp-day[data-day="2026-12-23"] button')
  await btn('应用日期').click()
  await page.waitForSelector('.loot .empty')
  await click('.date-btn')
  await btn('全部').click()
  await page.getByRole('switch', { name: '只看橙色' }).click()
  assert.equal(await page.locator('.loot-list button').count(), 1)
  await click('.loot .link')
  await page.waitForSelector('tbody tr')
  await checkA11y()
  assert.equal(await page.locator('tbody tr').count(), 1)
  await btn('清空').click()
  await btn('下一页').click()
  assert.match(await text('.paging>div'), /2 \/ 3/)
  await btn('数量').click()
  assert.equal(await text('tbody td:nth-child(3)'), '22')
  await click('tbody tr')
  await page.waitForSelector('.modal')
  await esc()
  await click('.filters .select')
  await page.getByRole('menuitem', { name: '蓝色' }).click()
  await btn('导出 CSV').click()
  const csv = await page.evaluate(() => window.csv)
  assert.equal(csv.rows.length, 22)
  assert.equal(csv.tag, 'items')
  assert.equal(csv.rows[1][2], '22')
  assert.ok(csv.rows.slice(1).every((r) => r[1] === '蓝色'))
  await page.keyboard.press('Control+k')
  await page.locator('[cmdk-input]').fill('黄金')
  await page.locator('[cmdk-item]').filter({ hasText: '黄金战甲' }).click()
  assert.equal(await page.locator('.search-box input').inputValue(), '黄金战甲')
  assert.equal(await page.locator('tbody tr').count(), 1)
  for (const entry of ['进包通知', '入包统计', '实战记录', '回城汇总', '出售管理', '出售预览', 'TBH 观测']) {
    await btn(entry).click()
    await page.waitForSelector('tbody tr')
    await click('tbody tr')
    await page.waitForSelector('.fields')
    await esc()
  }
  await btn('总览').click()
  await click('.ember .game-more')
  await page.getByRole('menuitem', { name: '启动灰 4 助手' }).click()
  await btn('取消').click()
  await btn('偏好设置').click()
  await page.getByRole('switch', { name: '紧凑表格' }).click()
  assert.equal(await page.evaluate(() => window.prefs.compact), true)
  await esc()
  for (const [width, height] of [
    [1024, 700],
    [710, 520],
    [390, 820],
  ]) {
    await page.setViewportSize({ width, height })
    assert.equal(
      await page.evaluate(
        () => document.querySelector('main').scrollWidth <= document.querySelector('main').clientWidth,
      ),
      true,
    )
    assert.equal(
      await page.evaluate(() =>
        [...document.querySelectorAll('.landscape')].every((x) => x.offsetWidth <= x.parentElement.offsetWidth),
      ),
      true,
    )
  }
  await btn('打开导航').click()
  await btn('运行规则').click()
  await page.waitForSelector('.rules')
  await esc()
  assert.deepEqual(await page.evaluate(() => window.calls), [])
  assert.deepEqual(errors, [])
  console.log(
    '通过 · 日历、图表、品质筛选、数值排序、分页、导出范围、全局搜索、记录详情、取消操作、偏好、窄窗口及两页 axe 检查',
  )
} finally {
  await browser.close()
}
