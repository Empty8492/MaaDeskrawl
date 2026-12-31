import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { AxeBuilder } from '@axe-core/playwright'
import { chromium } from 'playwright-core'

const exe = [
  process.env.BOARD_BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find((path) => path && existsSync(path))

const browser = await chromium.launch({ executablePath: exe, headless: true })
try {
  const context = await browser.newContext({
    viewport: { width: 1320, height: 850 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
  })
  const page = await context.newPage()
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.setDefaultTimeout(5000)
  await page.addInitScript(() => {
    const when = new Date().toISOString()
    const market = (state, label, price = null, price_fen = null, eligible = true) => ({
      state,
      label,
      price,
      updated_at: price ? when : null,
      hash: null,
      url: price ? 'steam-listing' : null,
      eligible,
      price_fen,
      above_threshold: price_fen > 21,
    })
    const gear = {
      when,
      map: '灰烬之冠 4',
      game: 'deskrawl',
      kind: '装备',
      count: 1,
      verified: true,
      name: '守夜者长剑',
      quality: '远古传奇',
      color: '橙色',
      slot: 12,
      stacked: false,
      source: '背包前后对照',
      note: '',
      batch: 'test',
      evidence: true,
      market: market('priced', '已报价', '¥12.30', 1230),
    }
    const loot = [
      {
        ...gear,
        id: 'accessory',
        game: 'tbh',
        kind: '饰品',
        name: '低级测试戒指',
        quality: '罕见',
        count: 100,
        excluded_from_stats: true,
        exclusion_reason: 'TBH 低级饰品',
        market: market('excluded', '不参与查价', null, null, false),
      },
      {
        ...gear,
        id: 'etching',
        game: 'tbh',
        kind: '雕刻材料',
        name: '低级测试雕刻',
        quality: '稀有',
        count: 60,
        excluded_from_stats: true,
        exclusion_reason: 'TBH 低级雕刻',
        market: market('excluded', '不参与查价', null, null, false),
      },
      { ...gear, id: 'sword' },
      {
        ...gear,
        id: 'stone',
        name: '开光石',
        quality: '普通',
        kind: '材料',
        count: 7,
        stacked: true,
        market: market('priced', '已报价', '¥0.22', 22),
      },
      {
        ...gear,
        id: 'bow',
        game: 'tbh',
        name: '破晓长弓',
        map: '折磨 · 瘟疫之地 20',
        quality: '稀有',
        color: '蓝色',
        market: market('unknown', '待查价'),
      },
      {
        ...gear,
        id: 'uncertain',
        game: 'tbh',
        name: '',
        quality: '',
        count: null,
        verified: false,
        market: market('unmatched', '未匹配', null, null, false),
      },
      {
        ...gear,
        id: 'stone-2',
        name: '开光石',
        quality: '普通',
        kind: '材料',
        count: 3,
        stacked: true,
        market: market('priced', '已报价', '¥0.22', 22),
      },
      {
        ...gear,
        id: 'equal',
        name: '阈值道具',
        kind: '道具',
        count: 2,
        market: market('priced', '已报价', '¥0.21', 21),
      },
      {
        ...gear,
        id: 'stale',
        name: '旧报价道具',
        kind: '道具',
        count: 4,
        market: market('stale', '旧报价', '¥0.55', 55),
      },
      {
        ...gear,
        id: 'legacy',
        name: '旧版报价道具',
        kind: '道具',
        count: 6,
        market: { state: 'priced', label: '已报价', price: '¥0.99', updated_at: when, hash: 'legacy' },
      },
      ...Array.from({ length: 13 }, (_, index) => ({
        ...gear,
        id: 'other-' + index,
        name: '练习护甲 ' + index,
        quality: '普通',
        market: market('excluded', '不在市场目录', null, null, false),
      })),
    ]
    const data = {
      items: [{ ...gear, id: 'old-item', name: '旧版进包明细', count: 200 }],
      tbh: [{ when, kind: '获得', detail: '旧版 TBH 获得提示' }],
      loot,
      market_update: { running: true, total: 8, done: 2, failed: 0, updated_at: null, limited: false },
      runs: [],
      pickups: [],
      sales: [],
      trips: [],
      preview: { items: [] },
      flags: {},
      status: {},
      observer: {},
      icons: {},
      warnings: [],
      stats: {},
    }
    const calls = []
    let revision = 1
    window.mockLoot = {
      calls,
      finishUpdate(manual = false) {
        data.market_update = {
          running: false,
          total: 8,
          done: 8,
          failed: manual ? 1 : 0,
          updated_at: when,
          limited: manual,
        }
        if (manual) loot.find((row) => row.id === 'bow').market = market('unlisted', '没有挂牌')
        revision += 1
      },
      readOnly() {
        data.readonly = true
        revision += 1
      },
    }
    window.pywebview = {
      api: {
        snapshot: async (previous) =>
          Number(previous) === revision
            ? { revision: String(revision) }
            : { revision: String(revision), data: structuredClone(data) },
        preferences: async () => ({}),
        refresh_market_all: async (...args) => {
          calls.push(['refresh-all', args])
          data.market_update = { running: true, total: 8, done: 1, failed: 0, updated_at: when, limited: false }
          revision += 1
          return { ok: true, message: '已提交全账本报价' }
        },
        refresh_market: async (ids) => {
          calls.push(['refresh', ids])
          revision += 1
          return { ok: true, message: '已提交测试报价' }
        },
        loot_evidence: async (id) => {
          calls.push(['evidence', id])
          return {
            ok: true,
            image:
              'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==',
          }
        },
        open_market: async (id) => {
          calls.push(['market', id])
          return { ok: true, message: '打开测试报价' }
        },
        export_csv: async (tag, rows) => {
          calls.push(['export', tag, rows])
          return { ok: true, message: '已导出测试记录' }
        },
      },
    }
  })

  await page.goto(new URL('../dist/index.html', import.meta.url).href)
  const button = (name) => page.getByRole('button', { name, exact: true })
  const high = page.getByRole('button', { name: /^高于 ¥0\.21/ })
  const updatePrice = button('更新价格')
  const title = (name) => page.getByRole('heading', { level: 1, name, exact: true }).waitFor()
  const rows = page.locator('.loot-table tbody tr')
  const calls = () => page.evaluate(() => window.mockLoot.calls)
  const noOverflow = () =>
    page.evaluate(() => {
      const main = document.querySelector('main')
      return main.scrollWidth <= main.clientWidth && document.body.scrollWidth <= window.innerWidth
    })

  await title('双游戏总览')
  const overviewLoot = page.locator('.loot-preview')
  assert.match(await overviewLoot.innerText(), /守夜者长剑.*远古传奇.*¥12\.30/s)
  assert.match(await overviewLoot.innerText(), /开光石.*堆叠.*\+7/s)
  assert.match(await overviewLoot.innerText(), /破晓长弓.*稀有/s)
  assert.doesNotMatch(await overviewLoot.innerText(), /低级测试/)
  assert.deepEqual(await calls(), [])
  await button('打开Task Bar Hero主页').click()
  await title('Task Bar Hero')
  assert.match(await page.locator('.loot-preview').innerText(), /破晓长弓/)
  assert.doesNotMatch(await page.locator('.loot-preview').innerText(), /守夜者长剑|旧版 TBH 获得提示|低级测试/)
  await button('收获明细').click()
  await title('双游收获')
  assert.equal(await page.getByLabel('筛选游戏').inputValue(), 'tbh')
  assert.equal(await rows.count(), 2)
  assert.match(await page.locator('.loot-summary').innerText(), /已记录的入包数量\s+1 件/)
  await rows.filter({ hasText: '破晓长弓' }).getByText('待更新', { exact: true }).waitFor()
  assert.ok(await updatePrice.isDisabled())
  assert.match(await updatePrice.innerText(), /正在更新价格 · 2 \/ 8/)
  await page.getByRole('button', { name: /破晓长弓/ }).click()
  assert.ok(await button('查询此件价格').isDisabled())
  await page.keyboard.press('Escape')
  assert.deepEqual(await calls(), [])
  await page.evaluate(() => window.mockLoot.finishUpdate())
  await button('刷新本地记录').click()
  await page.getByText(/^最近更新/).waitFor()

  await high.click()
  assert.equal(await rows.count(), 0)
  assert.ok(await updatePrice.isEnabled())
  await updatePrice.click()
  await page.getByText('正在更新全账本价格 · 1 / 8', { exact: true }).waitFor()
  assert.ok(await updatePrice.isDisabled())
  assert.match(await updatePrice.innerText(), /正在更新价格 · 1 \/ 8/)
  assert.deepEqual(await calls(), [['refresh-all', []]])
  await high.click()
  await page.getByRole('button', { name: /破晓长弓/ }).click()
  assert.ok(await button('查询此件价格').isDisabled())
  await page.keyboard.press('Escape')
  await page.evaluate(() => window.mockLoot.finishUpdate(true))
  await button('刷新本地记录').click()
  await rows.filter({ hasText: '破晓长弓' }).getByText('没有挂牌', { exact: true }).waitFor()
  await page.getByText(/1 项未更新 · Steam 请求受限/).waitFor()
  assert.ok(await updatePrice.isEnabled())

  await page.getByLabel('筛选记录状态').selectOption('pending')
  assert.equal(await rows.count(), 1)
  assert.match(await rows.innerText(), /名称待核.*品级待核.*未匹配.*待核实/s)
  await button('清除筛选').click()
  assert.equal(await rows.count(), 12)

  assert.match(await high.innerText(), /11 件/)
  await high.focus()
  await page.keyboard.press('Space')
  assert.equal(await high.getAttribute('aria-pressed'), 'true')
  assert.equal(await rows.count(), 3)
  assert.doesNotMatch(
    await rows.allTextContents().then((text) => text.join()),
    /阈值道具|报价道具|破晓长弓|低级测试/,
  )
  await button('导出 CSV').click()
  const [, , highExport] = (await calls()).at(-1)
  assert.deepEqual(
    highExport.slice(1).map((row) => row[3]),
    ['守夜者长剑', '开光石', '开光石'],
  )
  await page.getByLabel('筛选品级').selectOption('普通')
  assert.match(await high.innerText(), /10 件/)
  assert.equal(await rows.count(), 2)
  await button('清除筛选').click()
  assert.equal(await high.getAttribute('aria-pressed'), 'false')
  await button('有市场版本').click()
  assert.equal(await rows.count(), 6)
  assert.match(await rows.allTextContents().then((text) => text.join()), /阈值道具.*旧报价道具/s)
  assert.doesNotMatch(await rows.allTextContents().then((text) => text.join()), /旧版报价道具|练习护甲/)
  await button('清除筛选').click()
  await button('排除项').click()
  assert.equal(await rows.count(), 2)
  assert.match(await rows.allTextContents().then((text) => text.join()), /TBH 低级饰品.*TBH 低级雕刻/s)
  assert.equal(await button('导出 CSV').count(), 0)
  assert.ok(await updatePrice.isEnabled())
  await page.getByRole('button', { name: /低级测试戒指/ }).click()
  assert.ok(await button('查询此件价格').isDisabled())
  await page.keyboard.press('Escape')
  await button('排除项').click()
  await button('导出 CSV').click()
  const [, , defaultExport] = (await calls()).at(-1)
  assert.ok(defaultExport.some((row) => row[3] === '练习护甲 0'))
  assert.ok(defaultExport.every((row) => !row[3].includes('低级测试')))

  await page.getByLabel('搜索收获').fill('开光石')
  await page.getByLabel('筛选记录状态').selectOption('stacked')
  await button('按物品').click()
  await high.click()
  assert.equal(await rows.count(), 1)
  assert.match(await rows.innerText(), /开光石.*10.*堆叠 10/s)
  await button('导出 CSV').click()
  const [, tag, exported] = (await calls()).at(-1)
  assert.equal(tag, 'loot')
  assert.equal(exported.length, 3)
  assert.deepEqual(
    exported.slice(1).map((row) => row[7]),
    ['7', '3'],
  )
  await button('清除筛选').click()
  await page.getByLabel('筛选品级').selectOption('远古传奇')
  await page.getByRole('button', { name: /守夜者长剑/ }).click()
  const dialog = page.getByRole('dialog')
  assert.match(await dialog.innerText(), /远古传奇.*背包前后对照.*¥12\.30/s)
  await button('打开 Steam 市场').click()
  await button('查看记录截图').click()
  await dialog.getByRole('img', { name: /记录截图/ }).waitFor()
  assert.deepEqual((await calls()).slice(-2), [
    ['market', 'sword'],
    ['evidence', 'sword'],
  ])
  await button('查询此件价格').click()
  assert.deepEqual((await calls()).at(-1), ['refresh', ['sword']])
  await page.keyboard.press('Escape')
  await button('清除筛选').click()

  await page.evaluate(() => window.mockLoot.readOnly())
  await button('刷新本地记录').click()
  await page.waitForFunction(() =>
    [...document.querySelectorAll('button')].some(
      (button) => button.getAttribute('aria-label') === '更新价格' && button.disabled,
    ),
  )
  const before = await calls()
  assert.ok(await button('导出 CSV').isDisabled())
  await page.getByRole('button', { name: /守夜者长剑/ }).click()
  assert.ok(await button('查询此件价格').isDisabled())
  assert.ok(await button('查看记录截图').isDisabled())
  assert.ok(await button('打开 Steam 市场').isDisabled())
  assert.deepEqual(await calls(), before)
  await page.keyboard.press('Escape')
  const axe = await new AxeBuilder({ page }).analyze()
  assert.deepEqual(
    axe.violations.map((violation) => violation.id),
    [],
  )
  for (const width of [1440, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 820 })
    assert.equal(await noOverflow(), true, '界面在宽度 ' + width + ' 横向溢出')
  }
  assert.deepEqual(errors, [])
  console.log('通过 · 双游收获、全账本价格更新、价格门槛、排除项、叠加汇总、导出、截图、只读和窄窗口')
} finally {
  await browser.close()
}
