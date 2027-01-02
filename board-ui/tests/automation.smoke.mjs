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
      settings: { deskrawl_mode: 'gray4', deskrawl_auto_chests: false, tbh_auto_corrode: false },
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
      local_games: {
        enabled: true,
        busy: false,
        steam: {
          known: true,
          logged_in: true,
          games: { deskrawl: false, tbh: true, throne: false },
          cloud: { deskrawl: 'unknown', tbh: 'running', throne: 'unknown' },
        },
      },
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
    const localCalls = []
    let rev = 1
    window.mock = {
      records,
      localCalls,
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
      setAutoChestSetting: (value) => {
        if (value === undefined) delete automation.settings.deskrawl_auto_chests
        else automation.settings.deskrawl_auto_chests = value
        rev += 1
      },
      setAutoCorrodeSetting: (value) => {
        if (value === undefined) delete automation.settings.tbh_auto_corrode
        else automation.settings.tbh_auto_corrode = value
        rev += 1
      },
      chestProgress: (patch) => {
        Object.assign(automation.deskrawl.chest_job, patch)
        rev += 1
      },
      deskrawlPhase: (phase) => {
        automation.deskrawl.phase = phase
        rev += 1
      },
    }
    async function localAction(operation) {
      localCalls.push(operation)
      const local = data.local_games
      local.busy = true
      local.operation = operation
      rev += 1
      await new Promise((resolve) => { window.mock.finishLocal = resolve })
      local.busy = false
      const starting = operation === 'games-start'
      for (const game of ['deskrawl', 'tbh', 'throne']) local.steam.games[game] = starting
      local.steam.cloud.tbh = starting ? 'running' : 'synced'
      local.receipt = { ok: true, message: starting ? '模拟开启结果已核对' : '模拟关闭结果已核对' }
      rev += 1
      return local.receipt
    }
    window.pywebview = {
      api: {
        snapshot: async (prev) =>
          Number(prev) === rev
            ? { revision: String(rev) }
            : { revision: String(rev), data: structuredClone(data) },
        preferences: async () => ({}),
        start_local_games: async () => localAction('games-start'),
        exit_local_games: async () => localAction('games-exit'),
        open_web_console: async () => {
          localCalls.push('open-web')
          return { ok: true, message: '模拟打开网页' }
        },
        save_automation: async (settings) => {
          records.push({ method: 'save', settings })
          automation.settings = { ...automation.settings, ...settings }
          rev += 1
          return { ok: true, message: '设置已保存' }
        },
        request: async (command) => {
          records.push({ method: 'request', command })
          if (command === 'warehouse-chests-deskrawl') {
            automation.deskrawl.chest_job = { active: true, phase: '等待回城', batch: 1 }
            rev += 1
            return { ok: true, message: '已排队清理仓库宝箱' }
          }
          const [verb, side] = command.split('-')
          const keys = side === 'both' ? ['deskrawl', 'tbh'] : [side]
          for (const key of keys) {
            switch (verb) {
              case 'start':
                automation[key].enabled = true
                automation[key].mode = automation.settings[key + '_mode'] ?? automation[key].mode
                automation[key].phase = automation[key].mode === 'gray4' ? '灰 4 · 战斗' : '等待目标画面'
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
  const autoChest = page.getByRole('region', { name: '宝箱自动开启', exact: true })
  const autoChestSwitch = page.getByRole('switch', { name: '宝箱自动开启', exact: true })
  const autoCorrode = page.getByRole('region', { name: '自动腐蚀', exact: true })
  const autoCorrodeSwitch = page.getByRole('switch', { name: '自动腐蚀', exact: true })
  const tbhFree = page.getByLabel('TBH 整理阈值（剩余空格）')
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
  const localGames = page.getByRole('region', { name: '本机游戏', exact: true })
  await btn('一键关闭游戏').click()
  assert.match(await page.getByRole('dialog').innerText(), /在本机关闭三款游戏.*交还键鼠.*Steam 云存档/s)
  await btn('取消').click()
  assert.deepEqual(await page.evaluate(() => window.mock.localCalls), [])
  await btn('一键关闭游戏').click()
  await btn('确认在本机关闭三款游戏').click()
  await page.waitForFunction(() => window.mock.localCalls.length === 1)
  assert.equal(await btn('提交中…').isDisabled(), true)
  await page.keyboard.press('Escape')
  assert.equal(await page.getByRole('dialog').count(), 1)
  await page.evaluate(() => window.mock.finishLocal())
  await localGames.getByText('模拟关闭结果已核对', { exact: true }).waitFor()
  await localGames.getByText('已核实同步', { exact: true }).waitFor()
  assert.equal(await btn('一键关闭游戏').isDisabled(), true)
  await btn('一键开启游戏').click()
  await btn('确认在本机开启三款游戏').click()
  await page.waitForFunction(() => window.mock.localCalls.length === 2)
  await page.evaluate(() => window.mock.finishLocal())
  await localGames.getByText('模拟开启结果已核对', { exact: true }).waitFor()
  assert.equal(await btn('一键开启游戏').isDisabled(), true)
  await btn('偏好设置').click()
  await btn('打开网页登录页').click()
  assert.deepEqual(await page.evaluate(() => window.mock.localCalls), ['games-exit', 'games-start', 'open-web'])
  await page.keyboard.press('Escape')
  await btn('打开桌面破坏神主页').press('Enter')
  await title('桌面破坏神')
  await autoChest.getByText('已关闭', { exact: true }).waitFor()
  assert.equal(await autoCorrode.count(), 0)
  assert.equal(await btn('清理仓库宝箱').isDisabled(), true)
  await page.getByLabel('挂机模式').selectOption('rift50')
  await btn('启动').click()
  assert.match(await page.getByRole('dialog').innerText(), /神话裂隙 50 每次通关结算消耗 3 个炼狱头骨/)
  assert.match(await page.getByRole('dialog').innerText(), /宝箱自动开启已关闭.*原样存仓/)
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
  assert.equal(await btn('清理仓库宝箱').count(), 0)
  assert.equal(await autoChest.count(), 0)
  await autoCorrode.getByText('已关闭', { exact: true }).waitFor()
  assert.match(await autoCorrode.innerText(), /背包剩 14 格或更少时.*现有物品按原流程直接入库/)
  await page.getByLabel('挂机模式').selectOption('torment39')
  await btn('切换模式').click()
  assert.match(await page.getByRole('dialog').innerText(), /自动腐蚀已关闭.*背包剩 14 格.*直接入库/)
  await btn('取消').click()
  await page.getByLabel('挂机模式').selectOption('plague20')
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
  assert.equal(await autoCorrodeSwitch.getAttribute('aria-checked'), 'false')
  await page.getByLabel('TBH 开箱间隔').fill('7')
  await tbhFree.fill('9')
  await page.getByLabel('自动切窗模式').selectOption('games')
  await btn('保存设置').click()
  await page.waitForFunction(() => window.mock.automation.settings.tbh_minutes === 7)
  assert.equal(await page.evaluate(() => window.mock.automation.settings.focus), 'games')
  assert.equal(await page.evaluate(() => window.mock.automation.settings.deskrawl_mode), 'rift50')
  assert.equal(await page.evaluate(() => window.mock.automation.settings.tbh_free), 9)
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
  await btn('打开桌面破坏神主页').click()
  await title('桌面破坏神')
  await btn('前往挂机设置').click()
  await title('挂机设置')
  assert.equal(await autoChestSwitch.getAttribute('aria-checked'), 'false')
  const desktopSize = page.viewportSize()
  for (const size of [desktopSize, { width: 710, height: 520 }]) {
    await page.setViewportSize(size)
    const bounds = await autoChestSwitch.boundingBox()
    assert.ok(bounds && bounds.width >= 32 && bounds.x + bounds.width <= size.width)
  }
  await page.setViewportSize(desktopSize)
  await autoChestSwitch.click()
  await btn('保存设置').click()
  await page.waitForFunction(() => window.mock.automation.settings.deskrawl_auto_chests === true)
  assert.deepEqual(await page.evaluate(() => window.mock.records.at(-1).settings), { deskrawl_auto_chests: true })
  assert.equal(await page.evaluate(() => window.mock.automation.settings.tbh_minutes), 7)
  await btn('桌面破坏神').click()
  await title('桌面破坏神')
  await autoChest.getByText('已开启', { exact: true }).waitFor()
  assert.equal(await btn('清理仓库宝箱').isDisabled(), true)
  await page.getByLabel('挂机模式').selectOption('gray4')
  await btn('切换模式').click()
  assert.match(await page.getByRole('dialog').innerText(), /已启用宝箱自动开启.*回城补开/)
  await btn('确认启动桌面破坏神').click()
  const warehouse = page.getByRole('region', { name: '仓库宝箱', exact: true })
  await btn('清理仓库宝箱').waitFor()
  await page.waitForFunction(() => window.mock.automation.deskrawl.mode === 'gray4')
  await btn('前往挂机设置').click()
  await title('挂机设置')
  await autoChestSwitch.click()
  await btn('保存设置').click()
  await page.waitForFunction(() => window.mock.automation.settings.deskrawl_auto_chests === false)
  assert.deepEqual(await page.evaluate(() => window.mock.records.at(-1).settings), { deskrawl_auto_chests: false })
  await btn('桌面破坏神').click()
  await title('桌面破坏神')
  await autoChest.getByText('已关闭', { exact: true }).waitFor()
  await page.evaluate(() => window.mock.deskrawlPhase('核对仓库'))
  await btn('刷新本地记录').click()
  await page.getByText('核对仓库', { exact: true }).waitFor()
  assert.equal(await btn('清理仓库宝箱').isDisabled(), true)
  await page.evaluate(() => window.mock.deskrawlPhase('灰 4 · 战斗'))
  await btn('刷新本地记录').click()
  await btn('清理仓库宝箱').click()
  assert.match(await page.getByRole('dialog').innerText(), /空格的一半/)
  assert.match(await page.getByRole('dialog').innerText(), /一键出售全背包.*分解为材料/)
  assert.match(await page.getByRole('dialog').innerText(), /手动清箱独立于日常自动开箱设置/)
  await btn('取消').click()
  assert.equal(
    await page.evaluate(() => window.mock.records.some((rec) => rec.command === 'warehouse-chests-deskrawl')),
    false,
  )
  await btn('清理仓库宝箱').click()
  await btn('确认清理仓库宝箱').click()
  await warehouse.getByText('等待回城', { exact: true }).waitFor()
  assert.equal(await btn('清理仓库宝箱').isDisabled(), true)
  assert.equal(await page.getByLabel('挂机模式').isDisabled(), true)
  assert.equal(await btn('暂停').isEnabled(), true)
  await page.evaluate(() =>
    window.mock.chestProgress({
      phase: '出售与入库',
      detail: '按原有规则分类',
      batch: 2,
      page: 4,
      taken: 6,
      opened: 6,
      sold: 10,
      salvaged: 3,
      stored: 2,
      skipped: 1,
    }),
  )
  await btn('刷新本地记录').click()
  await warehouse.getByText('第 2 批 · 仓库第 4 页', { exact: true }).waitFor()
  assert.match(await warehouse.innerText(), /已取出\s+6\s+已开箱\s+6\s+已出售\s+10\s+已分解\s+3\s+已入库\s+2\s+已跳过\s+1/)
  await accessible()
  await page.evaluate(() => window.mock.chestProgress({ active: false, phase: '完成', detail: '已返回灰 4' }))
  await btn('刷新本地记录').click()
  await warehouse.getByText('已返回灰 4', { exact: true }).waitFor()
  assert.equal(await btn('清理仓库宝箱').isEnabled(), true)

  await btn('Task Bar Hero').click()
  await title('Task Bar Hero')
  await autoCorrode.getByText('已关闭', { exact: true }).waitFor()
  assert.match(await autoCorrode.innerText(), /背包剩 9 格或更少时.*直接入库/)
  await autoCorrode.getByRole('button', { name: '前往挂机设置' }).click()
  await title('挂机设置')
  await autoCorrodeSwitch.click()
  await btn('保存设置').click()
  await page.waitForFunction(() => window.mock.automation.settings.tbh_auto_corrode === true)
  assert.deepEqual(await page.evaluate(() => window.mock.records.at(-1).settings), { tbh_auto_corrode: true })
  assert.equal(await page.evaluate(() => window.mock.automation.settings.deskrawl_auto_chests), false)
  await btn('Task Bar Hero').click()
  await title('Task Bar Hero')
  await autoCorrode.getByText('已开启', { exact: true }).waitFor()
  assert.match(await autoCorrode.innerText(), /背包剩 9 格或更少时.*按游戏筛选批量腐蚀全背包.*再按原流程入库/)
  await page.getByLabel('挂机模式').selectOption('torment39')
  await btn('切换模式').click()
  assert.match(await page.getByRole('dialog').innerText(), /自动腐蚀已开启.*背包剩 9 格.*批量腐蚀.*入库/)
  await btn('取消').click()
  await btn('前往挂机设置').click()
  await title('挂机设置')
  await autoCorrodeSwitch.click()
  await btn('保存设置').click()
  await page.waitForFunction(() => window.mock.automation.settings.tbh_auto_corrode === false)
  assert.deepEqual(await page.evaluate(() => window.mock.records.at(-1).settings), { tbh_auto_corrode: false })

  await btn('总览').click()
  await btn('暂停双挂').click()
  await btn('确认暂停双挂').click()
  await btn('继续双挂').waitFor()
  assert.equal(await page.evaluate(() => window.mock.records.at(-1).command), 'pause-both')
  await btn('运行规则').click()
  assert.match(await page.getByRole('dialog').innerText(), /宝箱自动开启默认关闭.*清理仓库宝箱.*单独确认/s)
  assert.match(await page.getByRole('dialog').innerText(), /TBH 背包整理.*自动腐蚀默认关闭.*关闭时将背包现有物品按原流程直接入库/s)
  await page.keyboard.press('Escape')
  await btn('桌面破坏神').click()
  await title('桌面破坏神')
  await page.evaluate(() => {
    window.mock.setAutoChestSetting()
    window.mock.setAutoCorrodeSetting()
  })
  await btn('刷新本地记录').click()
  await autoChest.getByText('当前设置状态不可用', { exact: true }).waitFor()
  await btn('前往挂机设置').click()
  await title('挂机设置')
  assert.equal(await autoChestSwitch.isDisabled(), true)
  assert.equal(await autoCorrodeSwitch.isDisabled(), true)
  assert.equal(await page.getByLabel('TBH 开箱间隔').isEnabled(), true)
  await tbhFree.fill('11')
  await btn('保存设置').click()
  await page.waitForFunction(() => window.mock.automation.settings.tbh_free === 11)
  assert.deepEqual(await page.evaluate(() => window.mock.records.at(-1).settings), { tbh_free: 11 })
  await btn('Task Bar Hero').click()
  await title('Task Bar Hero')
  await autoCorrode.getByText('当前设置状态不可用', { exact: true }).waitFor()
  await btn('继续').click()
  assert.match(await page.getByRole('dialog').innerText(), /背包剩 11 格或更少时.*当前无法读取 TBH 的自动腐蚀设置/)
  await btn('取消').click()
  await btn('总览').click()
  await page.evaluate(() => {
    window.mock.setAutoChestSetting(false)
    window.mock.setAutoCorrodeSetting(false)
    window.mock.setReadOnly(true)
  })
  await btn('刷新本地记录').click()
  await page.waitForFunction(() => document.querySelector('.overview-control .primary').disabled)
  assert.equal(await btn('一键开启游戏').isDisabled(), true)
  assert.equal(await btn('一键关闭游戏').isDisabled(), true)
  await btn('偏好设置').click()
  assert.equal(await btn('打开网页登录页').isDisabled(), true)
  await page.keyboard.press('Escape')
  await btn('桌面破坏神').click()
  await title('桌面破坏神')
  await autoChest.getByText('已关闭', { exact: true }).waitFor()
  await btn('前往挂机设置').click()
  await title('挂机设置')
  await page.getByText('只读窗口', { exact: true }).waitFor()
  assert.equal(await autoChestSwitch.isDisabled(), true)
  assert.equal(await autoCorrodeSwitch.isDisabled(), true)
  await btn('总览').click()
  await page.setViewportSize({ width: 390, height: 820 })
  assert.equal(await localGames.evaluate((panel) => panel.scrollWidth <= panel.clientWidth), true)
  await btn('打开Task Bar Hero主页').click()
  await title('Task Bar Hero')
  assert.equal(
    await page.evaluate(
      () => document.querySelector('main').scrollWidth <= document.querySelector('main').clientWidth,
    ),
    true,
  )
  assert.deepEqual(errors, [])
  console.log('通过 · 本机游戏控制、Steam 云存档、各游戏主页、模式切换、仓库清箱、设置和只读控制')
} finally {
  await browser.close()
}
