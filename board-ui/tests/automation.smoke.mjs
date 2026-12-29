import assert from 'node:assert/strict'
import { existsSync, mkdirSync } from 'node:fs'
import { chromium } from 'playwright-core'
import { AxeBuilder } from '@axe-core/playwright'

const exe = [
  process.env.BOARD_BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find((path) => path && existsSync(path))

const browser = await chromium.launch({ executablePath: exe, headless: true })
try {
  const context = await browser.newContext({ viewport: { width: 1320, height: 850 }, locale: 'zh-CN' })
  const page = await context.newPage()
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  page.setDefaultTimeout(5000)
  await page.addInitScript(() => {
    const when = new Date().toISOString()
    const automation = {
      settings: { deskrawl_mode: 'gray4' },
      deskrawl: { enabled: false, mode: 'gray4', bag_used: 12, capacity: 60, skulls: 9 },
      tbh: {
        enabled: true,
        mode: 'plague20',
        level: '折磨·瘟疫之地 20',
        bag_used: 89,
        capacity: 105,
        pollution: 475,
        next_at: Date.now() / 1000 + 520,
      },
      events: [
        {
          when,
          game: 'tbh',
          mode: 'plague20',
          kind: '腐蚀',
          detail: '批量腐蚀回执已复核',
          count: 3,
          before: 175,
          after: 475,
        },
        { when, game: 'deskrawl', mode: 'gray4', kind: '入库', detail: '核对背包与仓页', count: 2 },
      ],
    }
    const data = {
      automation,
      items: [
        {
          id: '1',
          batch: 'one',
          when,
          name: '裂隙长剑',
          count: 1,
          quality: '稀有',
          map: '神话裂隙 50 层',
          mode: 'rift50',
        },
        { id: '2', batch: 'two', when, name: '旧靴', count: 2, quality: '普通' },
      ],
      pickups: [{ when, key: 'one', detail: '裂隙长剑', trip_id: 1, map: '神话裂隙 50 层', mode: 'rift50' }],
      sales: [],
      trips: [],
      runs: [
        { when, map: '灰烬之冠 4', duration: 52, result: '通关' },
        { when, map: '神话裂隙 50 层', duration: 75, result: '通关', mode: 'rift50', tier: 50, cumulative: 15 },
      ],
      tbh: [{ when, kind: '通关', detail: '通关折磨·瘟疫之地 20', duration: 73 }],
      preview: { items: [] },
      flags: {},
      status: {},
      observer: { tbh: { chests: ['蓝色宝箱', '棕色宝箱'] } },
      warnings: [],
      icons: {},
      stats: {},
    }
    const records = []
    let rev = 1
    window.mock = {
      records,
      automation,
      event(kind, detail) {
        automation.events.unshift({
          when: new Date().toISOString(),
          game: 'tbh',
          mode: 'plague20',
          kind,
          detail,
        })
        rev += 1
      },
      setReadOnly: (value) => {
        data.readonly = value
        rev += 1
      },
    }
    window.pywebview = {
      api: {
        snapshot: async (prev) =>
          Number(prev) === rev
            ? { revision: String(rev) }
            : { revision: String(rev), data: structuredClone(data) },
        preferences: async () => ({}),
        save_automation: async (settings) => {
          records.push({ method: 'save', settings })
          automation.settings = { ...automation.settings, ...settings }
          rev += 1
          return { ok: true, message: '设置已保存' }
        },
        request: async (command) => {
          records.push({ method: 'request', command })
          const [verb, side] = command.split('-')
          const keys = side === 'both' ? ['deskrawl', 'tbh'] : [side]
          for (const key of keys) {
            switch (verb) {
              case 'start':
                automation[key].enabled = true
                automation[key].mode = automation.settings[key + '_mode'] ?? automation[key].mode
                break
              case 'pause':
                automation[key].paused = true
                break
              case 'resume':
                automation[key].paused = false
                break
              case 'stop':
                automation[key].enabled = false
                break
            }
          }
          rev += 1
          return { ok: true, message: '模拟命令接收' }
        },
        export_csv: async (tag, rows) => {
          records.push({ method: 'export', tag, rows })
          return { ok: true, message: '模拟导出' }
        },
      },
    }
  })

  await page.goto(new URL('../dist/index.html', import.meta.url).href)
  const btn = (name) => page.getByRole('button', { name, exact: true })
  const title = (name) => page.getByRole('heading', { name, level: 1, exact: true }).waitFor()
  const accessible = async () => {
    await page.evaluate(() =>
      Promise.all(document.getAnimations().map((animation) => animation.finished.catch(() => {}))),
    )
    const res = await new AxeBuilder({ page }).analyze()
    if (res.violations.length)
      console.log(res.violations.flatMap((v) => v.nodes.map((n) => [n.failureSummary, n.html])))
    assert.deepEqual(
      res.violations.map((v) => [v.id, v.nodes[0].target]),
      [],
    )
  }
  const takeShot = async (name) => {
    if (!process.env.BOARD_SCREENSHOTS) return
    mkdirSync('.qa', { recursive: true })
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: '.qa/v2-' + name + '.png', fullPage: true })
  }

  await title('双游戏总览')
  assert.deepEqual(
    await page
      .locator('.official-banner img')
      .evaluateAll((images) => images.map((img) => [img.naturalWidth, img.naturalHeight])),
    [
      [967, 317],
      [968, 314],
    ],
  )
  assert.match(await page.locator('.teal .game-countdown strong').innerText(), /^\d\d:\d\d$/)
  await accessible()
  await takeShot('home')
  await btn('打开桌面破坏神主页').press('Enter')
  await title('桌面破坏神')
  await page.getByLabel('挂机模式').selectOption('rift50')
  await btn('启动').click()
  assert.match(await page.getByRole('dialog').innerText(), /神话裂隙 50 每次进入消耗 3 个炼狱头骨/)
  await btn('确认启动桌面破坏神').click()
  await page.waitForFunction(() => window.mock.records.length === 2)
  assert.deepEqual(
    await page.evaluate(() =>
      window.mock.records.map((entry) =>
        entry.method === 'save' ? entry.settings.deskrawl_mode : entry.command,
      ),
    ),
    ['rift50', 'start-deskrawl'],
  )
  await btn('暂停').waitFor()
  await takeShot('deskrawl')
  await btn('双游戏总览').click()
  await title('双游戏总览')
  await btn('Task Bar Hero操作').click()
  await page.getByRole('menuitem', { name: '查看观测日志' }).waitFor()
  assert.match(await page.locator('h1').innerText(), /双游戏总览/)
  await page.keyboard.press('Escape')
  await btn('打开Task Bar Hero主页').click()
  await title('Task Bar Hero')
  assert.match(await page.locator('.hub-live-stats').first().innerText(), /475/)
  await accessible()
  await takeShot('tbh')
  await btn('查看执行记录').click()
  await title('执行记录')
  assert.equal(await page.locator('tbody tr').count(), 1)
  assert.match(await page.locator('tbody tr').innerText(), /腐蚀/)
  await btn('导出 CSV').click()
  await page.waitForFunction(() => window.mock.records.at(-1)?.method === 'export')
  assert.equal(await page.evaluate(() => window.mock.records.at(-1).tag), 'automation')
  await btn('挂机设置').click()
  await title('挂机设置')
  await accessible()
  await takeShot('settings')
  assert.equal(await page.getByLabel('TBH 开箱间隔').inputValue(), '10')
  await page.getByLabel('TBH 开箱间隔').fill('7')
  await page.getByLabel('自动切窗模式').selectOption('games')
  await btn('保存设置').click()
  await page.waitForFunction(() => window.mock.automation.settings.tbh_minutes === 7)
  assert.equal(await page.evaluate(() => window.mock.automation.settings.focus), 'games')
  assert.equal(await page.evaluate(() => window.mock.automation.settings.deskrawl_mode), 'rift50')
  await page.evaluate(() => window.mock.event('提醒', 'TBH 测试提醒'))
  await btn('刷新本地记录').click()
  await page.locator('[data-sonner-toast]').filter({ hasText: 'TBH 测试提醒' }).waitFor()
  await page.getByRole('switch', { name: '接收挂机通知' }).click()
  await btn('保存设置').click()
  await page.waitForFunction(() => window.mock.automation.settings.notify === false)
  await page.evaluate(() => window.mock.event('提醒', '禁用后的提醒'))
  await btn('刷新本地记录').click()
  await page.getByText('本地记录已刷新', { exact: true }).first().waitFor()
  assert.equal(await page.locator('[data-sonner-toast]').filter({ hasText: '禁用后的提醒' }).count(), 0)

  await btn('物品账本').click()
  await title('物品账本')
  await page
    .getByRole('button', { name: /筛选|全部地图/ })
    .filter({ hasText: '全部地图' })
    .click()
  await page.getByRole('menuitem', { name: '神话裂隙 50 层' }).click()
  assert.equal(await page.locator('tbody tr').count(), 1)
  assert.match(await page.locator('tbody tr').innerText(), /裂隙长剑/)
  await btn('清空').click()
  assert.match(await page.locator('tbody tr').last().innerText(), /旧靴.*待核/s)
  await btn('进包通知').click()
  assert.match(await page.locator('tbody tr').first().innerText(), /神话裂隙 50 层/)
  await btn('实战记录').click()
  await page.locator('tbody tr').filter({ hasText: '神话裂隙 50 层' }).click()
  assert.match(await page.getByRole('dialog').innerText(), /裂隙层数\s+50\s+结算累计通关\s+15/)
  await page.keyboard.press('Escape')

  await btn('总览').click()
  await btn('暂停双挂').click()
  await btn('确认暂停双挂').click()
  await btn('继续双挂').waitFor()
  assert.equal(await page.evaluate(() => window.mock.records.at(-1).command), 'pause-both')
  await page.evaluate(() => window.mock.setReadOnly(true))
  await btn('刷新本地记录').click()
  await page.waitForFunction(() => document.querySelector('.overview-control .primary').disabled)
  await page.setViewportSize({ width: 390, height: 820 })
  await btn('打开Task Bar Hero主页').click()
  await title('Task Bar Hero')
  assert.equal(
    await page.evaluate(
      () => document.querySelector('main').scrollWidth <= document.querySelector('main').clientWidth,
    ),
    true,
  )
  assert.deepEqual(errors, [])
  console.log('通过 · 官方图片、整卡跳转、菜单独立、模式保存后启动、双挂暂停、设置、事件筛选导出、只读和窄窗口')
} finally {
  await browser.close()
}
