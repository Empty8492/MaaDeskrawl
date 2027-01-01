import assert from 'node:assert/strict'
import test from 'node:test'
import {
  filtered,
  throneActivity,
  throneAverage,
  throneBag,
  throneDue,
  throneDuration,
  throneReading,
} from '../src/model.ts'

const when = '2027-01-01T18:00:00+08:00'

test('王座可信观测、待办和背包覆盖停止、缺帧及零读数', () => {
  const state = { enabled: true, mode: 'daily', last_frame_at: when, next_at: 1800000000, next_kind: '核账' }
  assert.equal(throneActivity(state).title, '观察中')
  assert.equal(throneDue(state), true)
  assert.equal(throneActivity({ ...state, frame_stale: true }).title, '画面未知')
  assert.equal(throneDue({ ...state, frame_stale: true }), false)
  assert.equal(throneDue({ ...state, enabled: false }), false)
  assert.equal(throneDue({ ...state, mode: 'observe' }), false)
  assert.equal(throneDue({ ...state, next_kind: null }), false)
  const book = {
    inventory: { bag_used: 0, capacity: 80, field_times: { bag_used: when } },
    observations: { auto_collect: { value: true, when }, keys: { value: 0, when } },
  }
  assert.deepEqual(throneBag({ ...state, bag_used: 40, book }), { used: 0, capacity: 80, free: 80, when })
  assert.equal(throneBag({ ...state, bag_used: 85, capacity: 80 }), undefined)
  assert.equal(throneReading({ ...state, book, auto_collect: false }, 'auto_collect'), false)
  assert.equal(throneReading({ ...state, book }, 'keys'), 0)
})

test('王座战报日期区间只统计范围内的非基线胜局，用时保留百分秒', () => {
  const runs = [
    { when, kind: '通关', seconds: 169.68 },
    { when, kind: '通关', seconds: 169.7 },
    { when, kind: '通关', seconds: 90, baseline: true },
    { when, kind: '战败', seconds: 10 },
    { when: '2026-12-31T21:00:00+08:00', kind: '通关', seconds: 35 },
  ]
  assert.equal(throneAverage(runs.slice(0, 4)), 169.69)
  assert.equal(throneDuration(169.69), '2:49.69')
  assert.equal(throneDuration(59.999), '1:00.00')
  assert.equal(throneDuration(null), '—')
  const data = {
    items: [],
    loot: [],
    runs: [],
    sales: [],
    tbh: [],
    trips: [],
    pickups: [],
    automation: {
      events: [],
      throne: { level: '简单 9-3', book: { runs, loot: [], actions: [], best_clear: '简单 9-2' } },
    },
  }
  const throne = filtered(data, { from: '2027-01-01', to: '2027-01-01' }).automation.throne
  assert.equal(throne.level, '简单 9-3')
  assert.equal(throne.book.best_clear, '简单 9-2')
  assert.equal(throne.book.runs.length, 4)
  assert.equal(throne.book.wins, 2)
  assert.equal(throne.book.losses, 1)
  assert.equal(throne.book.baseline_wins, 1)
  assert.equal(throne.book.average_seconds, 169.69)
})
