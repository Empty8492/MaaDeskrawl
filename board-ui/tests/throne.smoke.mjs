import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { AxeBuilder } from '@axe-core/playwright'
import { chromium } from 'playwright-core'

const executablePath = [
  process.env.BOARD_BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find((path) => path && existsSync(path))
const browser = await chromium.launch({ executablePath, headless: true })

try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
  const page = await context.newPage()
  page.setDefaultTimeout(10000)
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  await page.addInitScript(() => {
    const when = '2027-01-01T20:28:32+08:00'
    const firstDeath = { hero: '圣光祭司', skill: '碎盾重击', damage: 2641 }
    const throne = {
      enabled: false,
      mode: 'observe',
      level: '简单 9-3',
      last_frame_at: when,
      frame_stale: true,
      book: {
        wins: 1,
        losses: 1,
        baseline_wins: 1,
        average_seconds: 169.68,
        best_clear: '简单 9-2',
        best_seen: '简单 9-3',
        last_result_at: when,
        stall: {
          level: '简单 9-3',
          count: 3,
          first_death: firstDeath,
          recent: [{ time: '20:28', seconds: 132.1, first_death: firstDeath }],
        },
        runs: [
          {
            id: 3,
            when,
            level: '简单 9-3',
            kind: '战败',
            seconds: 132.1,
            first_death: firstDeath,
            source: '战斗日志',
          },
          { id: 2, when, level: '简单 9-2', kind: '通关', seconds: 169.68, gold: 377, source: '战斗日志' },
          {
            id: 1,
            when,
            level: '简单 9-1',
            kind: '通关',
            seconds: 90,
            gold: 999,
            baseline: true,
            source: '战斗日志',
          },
        ],
        loot: [
          {
            id: 3,
            when,
            name: '旧兵护腿',
            item_level: 10,
            count: 1,
            kind: '合成产物',
            quality: '优秀',
            source: '装备合成',
          },
          {
            id: 2,
            when,
            name: '普通装备',
            count: 9,
            kind: '合成消耗',
            quality: '普通',
            source: '装备合成',
          },
          {
            id: 1,
            when,
            name: '卫兵铁盔',
            item_level: 10,
            count: 1,
            kind: '获得',
            quality: '优秀',
            source: '装备背包',
            confirmed_in_bag: true,
          },
        ],
        inventory: { bag_used: 72, capacity: 80, when },
        observations: {
          bank_used: { value: 82, when },
          bank_capacity: { value: 96, when },
          protect_trade: { value: true, when },
          auto_collect: { value: false, when },
          eggs: { value: '孵化中 4:20', when },
        },
        actions: [
          {
            id: 'b',
            when,
            operation: '装备合成',
            outcome: 'confirmed',
            detail: '普通材料装等 1、10、20、30 · 合成 1 件，腾出 8 格',
            cost: 0,
          },
          { id: 'a', when, operation: '核账', outcome: 'confirmed' },
        ],
      },
    }
    const automation = {
      settings: {},
      deskrawl: { enabled: false },
      tbh: { enabled: false },
      throne,
      events: [],
    }
    const data = {
      items: [],
      runs: [],
      loot: [],
      sales: [],
      trips: [],
      pickups: [],
      tbh: [],
      automation,
      preview: { items: [] },
      status: {},
      observer: {},
      flags: {},
      warnings: [],
      stats: {},
      icons: {},
    }
    const calls = []
    let revision = 1
    window.testThrone = {
      calls,
      snapshot: automation,
      update: (patch) => {
        Object.assign(throne, patch)
        revision++
      },
      readonly: () => {
        data.readonly = true
        revision++
      },
    }
    window.pywebview = {
      api: {
        preferences: async () => ({}),
        snapshot: async () => ({ revision: String(revision), data: structuredClone(data) }),
        save_automation: async (patch) => {
          calls.push(patch)
          Object.assign(automation.settings, patch)
          revision++
          return { ok: true, message: '模拟保存' }
        },
        request: async (command) => {
          calls.push(command)
          const [action, target] = command.split('-')
          const games =
            target === 'both'
              ? ['deskrawl', 'tbh']
              : target === 'all'
                ? ['deskrawl', 'tbh', 'throne']
                : [target]
          for (const game of games) {
            const state = automation[game]
            if (action === 'start')
              Object.assign(state, {
                enabled: true,
                paused: false,
                frame_stale: false,
                mode: automation.settings[game + '_mode'] || state.mode,
              })
            if (action === 'resume') state.paused = false
            if (action === 'pause') state.paused = true
            if (action === 'stop') state.enabled = false
          }
          revision++
          return { ok: true, message: '模拟控制' }
        },
      },
    }
  })

  await page.goto(process.env.BOARD_THRONE_PREVIEW_URL || new URL('../dist/index.html', import.meta.url).href)
  const button = (name) => page.getByRole('button', { name, exact: true })
  const title = (name) => page.getByRole('heading', { name, exact: true, level: 1 }).waitFor()
  const main = page.locator('main')
  const card = page.locator('.throne-card')
  const banner = page.getByRole('img', { name: '挂机王座', exact: true })
  const checkBanner = async () => {
    assert.deepEqual(
      await banner.evaluate(async (image) => {
        await image.decode()
        return [
          image.naturalWidth,
          image.naturalHeight,
          getComputedStyle(image).objectFit,
          image.parentElement.textContent.trim(),
        ]
      }),
      [460, 215, 'contain', ''],
    )
  }
  const columns = (selector) =>
    page
      .locator(selector)
      .evaluate((element) => getComputedStyle(element).gridTemplateColumns.split(' ').length)
  const confirm = async (label) => {
    await button(label).click()
    await button('确认' + label).click()
  }

  await title('三游戏总览')
  assert.equal(await page.title(), '挂机助手')
  await button('挂机助手首页').waitFor()
  await checkBanner()
  await card.getByText('简单 9-2', { exact: true }).waitFor()
  await card.getByText('简单 9-3 · 战败', { exact: true }).waitFor()
  for (const [width, count] of [
    [1440, 3],
    [1024, 2],
    [768, 2],
    [390, 1],
    [320, 1],
  ]) {
    await page.setViewportSize({ width, height: 850 })
    assert.equal(await columns('.games'), count, `总览 ${width}px`)
  }
  await button('打开挂机王座主页').click()
  await title('挂机王座')
  await checkBanner()
  assert.equal(await columns('.throne-panels'), 1)
  assert.equal(await main.evaluate((element) => element.scrollWidth <= element.clientWidth), true)
  await page.setViewportSize({ width: 1440, height: 900 })
  assert.equal(await columns('.throne-panels'), 2)

  await page.getByText('82 / 96', { exact: true }).waitFor()
  await page.getByText('反复退关 · 简单 9-3 连续挑战失败 3 次').waitFor()
  const war = page.getByRole('region', { name: '主线战报' })
  await war.getByText('2:49.68', { exact: true }).waitFor()
  await war.getByText('圣光祭司 · 碎盾重击 · 2,641', { exact: true }).waitFor()
  await page.getByLabel('关卡筛选').selectOption('简单 9-3')
  assert.equal(await war.getByRole('row').count(), 2)
  const goods = page.getByRole('region', { name: '收获账本' })
  await goods.getByText('获得 · 已确认进包').waitFor()
  await goods.getByText('10', { exact: true }).waitFor()
  assert.equal(await goods.getByRole('row').count(), 2)
  assert.equal(await goods.getByText('价格').count(), 0)
  const forged = page.getByRole('region', { name: '装备合成明细' })
  const consumed = forged.getByRole('row').filter({ hasText: '合成消耗' })
  const produced = forged.getByRole('row').filter({ hasText: '合成产物' })
  await consumed.getByText('9', { exact: true }).waitFor()
  await produced.getByText('1', { exact: true }).waitFor()
  assert.equal(await consumed.getByRole('cell').nth(3).textContent(), '待核')
  assert.equal(await produced.getByRole('cell').nth(3).textContent(), '10')
  assert.equal(await forged.getByRole('row').count(), 3)
  const actions = page.getByRole('region', { name: '托管回执' })
  await actions.getByText('普通材料装等 1、10、20、30 · 合成 1 件，腾出 8 格', { exact: true }).waitFor()
  assert.deepEqual(
    (await new AxeBuilder({ page }).include('.throne-hub').analyze()).violations.map(
      (violation) => violation.id,
    ),
    [],
  )

  assert.equal(await page.getByLabel('挂机模式').inputValue(), 'observe')
  await button('启动').click()
  await page
    .getByRole('dialog')
    .getByText(/读取可见战场/)
    .waitFor()
  await button('确认启动挂机王座').click()
  await page.getByText('只看战况 · 全程只读').waitFor()
  const requests = () => page.evaluate(() => window.testThrone.calls)
  assert.deepEqual(await requests(), ['start-throne'])
  await button('暂停').click()
  await button('确认暂停挂机王座').click()
  await button('继续').click()
  await button('确认继续挂机王座').click()
  await page.evaluate(() =>
    window.testThrone.update({ frame_stale: true, updated_at: new Date().toISOString() }),
  )
  await button('刷新本地记录').click()
  await page.getByText('画面未知', { exact: true }).waitFor()
  await page.getByText(/最近读数/).waitFor()

  await main.getByRole('button', { name: '挂机设置', exact: true }).click()
  await title('挂机设置')
  const audit = page.getByRole('switch', { name: '定期核账' })
  const eggs = page.getByRole('switch', { name: '自动破壳与补窝' })
  const forge = page.getByRole('switch', { name: '低品质装备自动合成' })
  const mixedLevels = /装等 1、10、20、30 可以混装/
  assert.equal(await audit.getAttribute('aria-checked'), 'false')
  assert.equal(await forge.getAttribute('aria-checked'), 'false')
  await page.getByText(mixedLevels).waitFor()
  assert.equal(await page.getByLabel('背包余量阈值').inputValue(), '10')
  await audit.click()
  await forge.click()
  assert.equal(await eggs.getAttribute('aria-checked'), 'false')
  await page.getByText('辅助开荒与技能预算', { exact: true }).click()
  assert.equal(await page.getByLabel('单次支出上限').inputValue(), '0')
  await page.getByRole('checkbox', { name: '冰霜法师 · 寒冰牢笼' }).check()
  await button('保存设置').click()
  await page.getByText('模拟保存').waitFor()
  assert.deepEqual((await requests()).at(-1), {
    throne_audit: true,
    throne_forge: true,
    throne_skill_allow: ['冰霜法师/寒冰牢笼'],
  })

  await button('总览').click()
  await button('打开挂机王座主页').click()
  await page.getByText('待切换托管模式', { exact: true }).waitFor()
  await page.getByLabel('挂机模式').selectOption('daily')
  await button('切换模式').click()
  const consent = page.getByRole('dialog')
  await consent.getByText(/装备背包剩 10 格或更少时核验合成/).waitFor()
  await consent.getByText(mixedLevels).waitFor()
  await consent.getByRole('button', { name: '取消', exact: true }).click()

  await button('总览').click()
  await confirm('启动双挂')
  await button('暂停三挂').waitFor()
  await confirm('暂停三挂')
  await button('继续三挂').waitFor()
  await confirm('继续三挂')
  assert.deepEqual(
    (await requests()).filter((call) => typeof call === 'string'),
    ['start-throne', 'pause-throne', 'resume-throne', 'start-both', 'pause-all', 'resume-all'],
  )

  await page.evaluate(() => window.testThrone.readonly())
  await button('刷新本地记录').click()
  await page.waitForFunction(() => document.querySelector('.overview-control .primary').disabled)
  await button('打开挂机王座主页').click()
  await title('挂机王座')
  assert.equal(await button('停止').isDisabled(), true)
  assert.deepEqual(errors, [])
  console.log('通过 · 三游戏总览、王座只读状态、统计、设置、独立控制及响应式布局')
} finally {
  await browser.close()
}
