import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { AxeBuilder } from '@axe-core/playwright'

const executablePath = [
  process.env.BOARD_BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find((path) => path && existsSync(path))
const screenshots =
  process.env.BOARD_APPEARANCE_DIR || fileURLToPath(new URL('../../runtime/appearance-check/', import.meta.url))
const browser = await chromium.launch({ executablePath, headless: true })

try {
  await mkdir(screenshots, { recursive: true })
  const context = await browser.newContext({
    viewport: { width: 1320, height: 872 },
    colorScheme: 'light',
    reducedMotion: 'reduce',
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    offline: true,
  })
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  const errors = []
  const network = []
  const writes = []
  const actions = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  await page.route(/^https?:\/\//, (route) => {
    network.push(route.request().url())
    return route.abort()
  })

  // Persist only in the test process. A document reload calls the bridge again.
  await page.exposeFunction('loadTestPreferences', () => writes.at(-1) ?? {})
  await page.exposeFunction('saveTestPreferences', (prefs) => {
    writes.push(prefs)
    return true
  })
  await page.exposeFunction('failTestAction', (action) => {
    actions.push(action)
    return { ok: false, message: '外观测试不会操作游戏。' }
  })
  await page.addInitScript(() => {
    const when = new Date().toISOString()
    const status = { updated_at: when, map: '灰烬之冠 4' }
    const item = {
      id: 'sample',
      when,
      batch: 'sample',
      name: '守夜者长剑',
      color: '橙色',
      quality: '远古传奇',
      count: 3,
      quantity_label: '3',
      status: '已进包',
      trip_label: '第 1 趟',
    }
    const data = {
      items: [item],
      loot: [
        {
          ...item,
          game: 'deskrawl',
          kind: '装备',
          map: status.map,
          verified: true,
          source: '日志',
          market: { state: 'priced', label: '已报价', price: '¥12.30', price_fen: 1230, above_threshold: true },
        },
      ],
      runs: [{ when, map: status.map, duration: 52, result: '通关' }],
      trips: [{ when, id: 1, map: status.map, duration: 260, report: '收获示例', stored_slots: 1 }],
      sales: [{ when, kind: '商店出售', name: '牛皮靴', quality: '普通', gold: 100, count: 1 }],
      pickups: [{ when, key: 'sample', detail: item.name, trip_id: 1 }],
      tbh: [{ when, kind: '通关', detail: '通关折磨·瘟疫之地 20', duration: 73 }],
      preview: { items: [] },
      flags: {},
      status,
      observer: { tbh: { chests: ['蓝色宝箱', '棕色宝箱'] } },
      warnings: [],
      icons: {},
      stats: {},
      automation: {
        settings: { deskrawl_mode: 'gray4' },
        deskrawl: {
          enabled: true,
          mode: 'gray4',
          bag_used: 12,
          capacity: 60,
          skulls: 9,
          next_at: Date.now() / 1000 + 436,
        },
        tbh: {
          enabled: true,
          mode: 'plague20',
          bag_used: 89,
          capacity: 105,
          pollution: 475,
          next_at: Date.now() / 1000 + 520,
        },
        events: [
          { when, game: 'tbh', mode: 'plague20', kind: '腐蚀', detail: '批量腐蚀回执已复核', count: 3 },
          { when, game: 'deskrawl', mode: 'gray4', kind: '入库', detail: '核对背包与仓页', count: 2 },
        ],
      },
    }
    window.pywebview = {
      api: {
        snapshot: async (revision) => (revision ? { revision } : { revision: '1', data }),
        preferences: () => window.loadTestPreferences(),
        save_preferences: (prefs) => (window.testPreferenceWrite = window.saveTestPreferences(prefs)),
        request: (action) => window.failTestAction(action),
        save_automation: () => window.failTestAction('save_automation'),
        refresh_market_all: () => window.failTestAction('refresh_market_all'),
      },
    }
  })

  const group = page.getByRole('group', { name: '看板外观', exact: true })
  const labels = { light: '浅色', dark: '深色', system: '跟随系统' }
  const button = (name, scope = page) => scope.getByRole('button', { name, exact: true })
  const selector = (mode, scope = group) => button(labels[mode], scope)
  const appearance = async (mode, look) => {
    await page.waitForFunction((value) => document.documentElement.dataset.look === value, look)
    assert.equal(await page.locator('html').evaluate((root) => getComputedStyle(root).colorScheme), look)
    for (const name of Object.keys(labels)) {
      assert.equal(await selector(name).getAttribute('data-mode'), name)
      assert.equal(await selector(name).getAttribute('aria-pressed'), String(mode === name))
    }
  }
  const choose = async (mode, look = mode) => {
    await selector(mode).click()
    await appearance(mode, look)
    await page.evaluate(() => window.testPreferenceWrite)
    assert.equal(writes.at(-1)?.appearance, mode)
  }
  const visit = async (name, heading = name) => {
    const mobileMenu = button('打开导航')
    if (await mobileMenu.isVisible()) await mobileMenu.click()
    await button(name, page.getByRole('navigation', { name: '应用导航' })).click()
    await page.getByRole('heading', { level: 1, name: heading, exact: true }).waitFor()
  }
  const shot = async (name) => {
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: join(screenshots, `${name}.png`), animations: 'disabled' })
  }
  const contrast = async (label) => {
    const { violations } = await new AxeBuilder({ page }).withRules(['color-contrast']).analyze()
    assert.deepEqual(
      violations.flatMap((violation) => violation.nodes.map((node) => [node.target, node.any[0]?.message])),
      [],
      `${label}的文字对比度`,
    )
  }
  const contained = async (element, width, label) => {
    const box = await element.boundingBox()
    assert.ok(box && box.x >= -1 && box.x + box.width <= width + 1, `${label}超出 ${width}px 窗口`)
  }
  const layout = async (label) => {
    const { width } = page.viewportSize()
    const overflow = await page.evaluate(() => {
      const main = document.querySelector('main')
      return {
        window: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        main: main.scrollWidth - main.clientWidth,
      }
    })
    assert.ok(overflow.window <= 1 && overflow.main <= 1, `${label}产生横向溢出：${JSON.stringify(overflow)}`)
    await contained(page.locator('header .tools'), width, `${label}工具栏`)
    await contained(group, width, `${label}外观切换`)
  }

  await page.emulateMedia({ colorScheme: 'dark' })
  await page.goto(new URL('../dist/index.html', import.meta.url).href)
  await group.waitFor()
  await appearance('light', 'light')
  const shellBackground = () =>
    page.locator('.shell').evaluate((shell) => getComputedStyle(shell).backgroundColor)
  assert.equal(await shellBackground(), 'rgb(242, 245, 250)')
  assert.equal(writes.length, 0, '默认浅色应直接显示且不写入偏好')
  await choose('system', 'dark')
  assert.equal(await shellBackground(), 'rgb(17, 26, 41)')
  await page.emulateMedia({ colorScheme: 'light' })
  await appearance('system', 'light')
  assert.equal(await shellBackground(), 'rgb(242, 245, 250)')
  await page.emulateMedia({ colorScheme: 'dark' })
  await appearance('system', 'dark')
  assert.equal(writes.length, 1, '系统外观变化不应再次写入偏好')
  await choose('light')
  await page.emulateMedia({ colorScheme: 'light' })
  await page.emulateMedia({ colorScheme: 'dark' })
  await appearance('light', 'light')
  await choose('dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await appearance('dark', 'dark')
  await page.reload()
  await group.waitFor()
  await appearance('dark', 'dark')

  await button('偏好设置').click()
  const prefs = page.getByRole('dialog', { name: '看板偏好' })
  await prefs.waitFor()
  const prefsGroup = prefs.getByRole('group', { name: '偏好外观' })
  assert.equal(await selector('dark', prefsGroup).getAttribute('aria-pressed'), 'true')
  const darkDialog = await prefs.evaluate((modal) => getComputedStyle(modal).backgroundColor)
  await shot('prefs-dark')
  await contrast('深色偏好窗口')
  await selector('system', prefsGroup).click()
  await page.waitForFunction(() => document.documentElement.dataset.look === 'light')
  assert.equal(await selector('system', prefsGroup).getAttribute('aria-pressed'), 'true')
  await page.evaluate(() => window.testPreferenceWrite)
  assert.equal(writes.at(-1)?.appearance, 'system')
  assert.notEqual(await prefs.evaluate((modal) => getComputedStyle(modal).backgroundColor), darkDialog)
  await shot('prefs-light')
  await contrast('浅色偏好窗口')
  await page.keyboard.press('Escape')
  await prefs.waitFor({ state: 'hidden' })
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.reload()
  await group.waitFor()
  await appearance('system', 'dark')

  const keyPages = [
    ['总览', 'overview', '双游戏总览'],
    ['桌面破坏神', 'deskrawl'],
    ['Task Bar Hero', 'tbh'],
    ['双游收获', 'loot'],
    ['挂机设置', 'automation-settings'],
  ]
  for (const look of ['light', 'dark']) {
    await choose(look)
    for (const [nav, slug, heading] of keyPages) {
      await visit(nav, heading)
      await appearance(look, look)
      await layout(`${look} ${nav}`)
      await shot(`${slug}-${look}`)
      await contrast(`${look} ${nav}`)
    }
    for (const nav of ['实战记录', '物品账本', '出售管理', '回城汇总', 'TBH 观测', '执行记录']) {
      await visit(nav)
      await appearance(look, look)
      await layout(`${look} ${nav}`)
    }
    await button('刷新本地记录').click()
    const toast = page.locator('[data-sonner-toast]').filter({ hasText: '本地记录已刷新' })
    await toast.waitFor()
    assert.equal(await page.locator('[data-sonner-toaster]').getAttribute('data-sonner-theme'), look)
    await contrast(`${look} 刷新提示`)
    await toast.locator('[data-close-button]').click()
    await toast.waitFor({ state: 'hidden' })
  }

  await page.setViewportSize({ width: 710, height: 520 })
  for (const [look, [nav, slug, heading]] of [
    ['light', keyPages[0]],
    ['dark', keyPages[3]],
  ]) {
    await choose(look)
    await visit(nav, heading)
    await layout(`${look} ${nav}窄窗口`)
    await shot(`${slug}-${look}-710`)
    await contrast(`${look} ${nav}窄窗口`)
    await page.keyboard.press('Control+k')
    const search = page.getByRole('dialog').filter({ has: page.locator('[cmdk-input]') })
    await search.waitFor()
    await contained(search, 710, '搜索窗口')
    await contrast(`${look} 搜索窗口`)
    await page.keyboard.press('Escape')
    await search.waitFor({ state: 'hidden' })
  }
  assert.deepEqual(actions, [])
  assert.deepEqual(network, [])
  assert.deepEqual(errors, [])
  console.log('通过 · 浅色、深色、系统跟随与持久化，所有页面、弹窗、对比度与 710px 布局')
} finally {
  await browser.close()
}
