import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  fmt,
  elapsed,
  dateKey,
  parseDay,
  mean,
  sum,
  totals,
  activity,
  filtered,
  saleChart,
  qualityTone,
} from '../src/model.ts'

const dates = ['2026-12-31', '2027-01-01', '2027-01-02']
const items = dates.map((day) => ({ when: day + 'T00:00:01+08:00' }))

test('日期按日志本地日历日筛选，两端均包含，静态状态和上次预览不受影响', () => {
  const data = {
    items,
    runs: items,
    trips: items,
    pickups: items,
    sales: items,
    tbh: items,
    preview: { items },
    status: { bag_used: 12 },
  }
  const f = filtered(data, { from: dates[1], to: dates[2] })
  for (const k of ['items', 'runs', 'trips', 'pickups', 'sales', 'tbh']) assert.deepEqual(f[k], items.slice(1))
  assert.equal(filtered(data, {}), data)
  assert.equal(f.preview, data.preview)
  assert.equal(f.status, data.status)
  assert.equal(dateKey(parseDay(dates[1])), dates[1])
})
test('看板不会用零代替未识别数量或用时', () => {
  assert.equal(fmt(null), '—')
  assert.equal(elapsed(undefined), '—')
  assert.equal(sum([undefined, null]), null)
  assert.equal(sum([0, null, 2]), 2)
  assert.equal(mean([{ duration: 0 }, { duration: null }]), null)
  assert.equal(mean([{ duration: 54.25 }, { duration: 55.34 }]), 54.8)
  const [a, b] = totals([
    { name: '腰带', count: 2 },
    { name: '腰带', count: null },
    { name: null, count: 1 },
  ])
  assert.deepEqual([a.known, a.unknown, a.occurrences], [2, 1, 2])
  assert.equal(b.name, '名称待核')
  assert.equal(qualityTone('远古传奇'), 'violet')
  assert.equal(qualityTone('传奇'), 'orange')
})
test('按成交时间分桶，未知收入忽略，来源金额守恒', () => {
  const rows = [
    ['12:00', 20, '原生出售'],
    ['12:04', 70, '商店出售'],
    ['12:10', 30, '原生出售'],
    ['12:12', null, '原生出售'],
  ].map(([t, gold, kind]) => ({ when: dates[0] + 'T' + t + ':00+08:00', gold, kind }))
  const bins = saleChart(rows, 5)
  assert.deepEqual(
    bins.map((b) => b.value),
    [90, 0, 30],
  )
  assert.equal(sum(bins.map((b) => b.native)), 50)
  assert.equal(sum(bins.map((b) => b.shop)), 70)
  assert.deepEqual(saleChart([{ when: '?', gold: 100 }], 5), [])
})
test('两游戏的停止标记与过期状态分别显示', () => {
  const d = {
    flags: { paused: true, observer_stop: true },
    status: { active: true },
    observer: { active: true, tbh: { stale: true } },
  }
  assert.equal(activity(d, 'gray').title, '已暂停')
  assert.equal(activity(d, 'tbh').title, '观察已停止')
  d.flags = { stop: true, paused: true }
  assert.equal(activity(d, 'gray').title, '已停止')
  assert.equal(activity(d, 'tbh').title, '待检查')
  d.flags = {}
  d.status.worker_running = false
  assert.equal(activity(d, 'gray').tone, 'off')
  d.status.worker_running = true
  d.status.passive = true
  assert.equal(activity(d, 'gray').title, '原生续战')
})
test('正常等待定时拾取或本局结算不等于暂停核对', () => {
  const state = { enabled: true, phase: '战斗中 · 等待定时核图' }
  const data = { automation: { deskrawl: state, tbh: state } }
  assert.equal(activity(data, 'gray').title, '运行中')
  state.phase = '满包 · 等待本局结算'
  assert.equal(activity(data, 'gray').title, '运行中')
  state.detail = '已到期 · 等待空闲或前台权限'
  assert.equal(activity(data, 'tbh').title, '等待空闲')
  state.detail = '系统未授予游戏前台 · 保留任务，稍后重试'
  assert.equal(activity(data, 'tbh').title, '等待前台')
  state.paused = true
  assert.equal(activity(data, 'gray').title, '已暂停')
  state.hold = true
  assert.equal(activity(data, 'gray').title, '等待核对')
})
