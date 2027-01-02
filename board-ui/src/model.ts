export type Maybe<T> = T | null
export type Page =
  | 'home'
  | 'deskrawl'
  | 'taskbarhero'
  | 'throne'
  | 'automation'
  | 'automation-settings'
  | 'runs'
  | 'items'
  | 'loot'
  | 'trips'
  | 'sales'
  | 'tbh'
export type Section = Page | 'preview' | 'pickups' | 'totals'
export type DateSpan = { from?: string; to?: string }
export type Appearance = 'light' | 'dark' | 'system'
export type Prefs = {
  quiet: boolean
  compact: boolean
  collapsed: boolean
  interval: number
  appearance: Appearance
}
export const defaults: Prefs = {
  quiet: false,
  compact: false,
  collapsed: false,
  interval: 2,
  appearance: 'system',
}
export const pages: Record<Page, string> = {
  home: '双游戏总览',
  deskrawl: '桌面破坏神',
  taskbarhero: 'Task Bar Hero',
  throne: '挂机王座',
  automation: '执行记录',
  'automation-settings': '挂机设置',
  items: '物品账本',
  loot: '双游收获',
  runs: '实战记录',
  sales: '出售管理',
  trips: '回城汇总',
  tbh: 'TBH 观测',
}
export const sections: Record<Section, string> = {
  ...pages,
  pickups: '进包通知',
  totals: '入包统计',
  preview: '出售预览',
}
export type Timed = { when: string }
export type Item = Timed & {
  id: string
  batch: string
  name: Maybe<string>
  color: Maybe<string>
  count: Maybe<number>
  status: string
  quality: string
  trip_label: string
  quantity_label: string
  map?: string | null
  mode?: Mode
}
export type Sale = Timed & {
  kind: string
  name: string
  quality: string
  gold: Maybe<number>
  count: Maybe<number>
  slot: string
  trip: string
}
export type Run = Timed & {
  map: string
  result: string
  duration: Maybe<number>
  wave: Maybe<number>
  exp: Maybe<number>
  gold: Maybe<number>
  loot: Maybe<string>
  mode?: Mode
  tier?: number
  cumulative?: number
}
export type Trip = Timed & {
  id: Maybe<number>
  report: string
  partial: boolean
  duration: Maybe<number>
  stored_slots: Maybe<number>
  stored_items: Maybe<number>
  map: string
  trial: boolean
}
export type TBH = Timed & { kind: string; detail: string; duration?: number; level?: string; loot?: string }
export type Preview = {
  name: string
  page: number | string
  slot: string | number
  quality: string
  reason: string
  decision: string
  blocker?: boolean
  price?: number
}
export type Pickup = Timed & {
  detail: string
  trip_id: number | null
  key: string
  map?: string | null
  mode?: Mode
}
export type State = {
  worker_running?: boolean
  active?: boolean
  stale?: boolean
  updated_at?: string
  phase?: string
  detail?: string
  started_at?: string
  bag_used?: number
  capacity?: number
  passive?: boolean
  stage?: string
  map?: string
  trips?: number
}
export type WindowState = State & {
  level?: string
  loot?: string
  bag?: string
  chests?: string[]
  frames?: number
  clears?: number
  visible_sales?: number
  sale_gold?: number
}
export type Game = 'deskrawl' | 'tbh'
export type AutomationGame = Game | 'throne'
export type DeskrawlMode = 'gray4' | 'rift50'
export type TBHMode = 'plague20' | 'torment39'
export type Mode = DeskrawlMode | TBHMode
export type ThroneMode = 'observe' | 'daily' | 'push'
export type MarketQuote = {
  state: 'priced' | 'pending' | 'unmatched' | 'unlisted' | 'error' | 'unknown' | 'stale' | 'excluded'
  label: string
  price: string | null
  updated_at: string | null
  hash: string | null
  url: string | null
  eligible?: boolean
  price_fen?: number | null
  above_threshold?: boolean
}
export type LootRow = Timed & {
  id: string
  game: Game
  map: string
  mode?: Mode
  name: string
  kind: string
  quality: string
  color: string | null
  count: number | null
  slot: number | null
  stacked: boolean
  verified: boolean
  note: string
  source: string
  batch: string
  evidence: boolean
  market: MarketQuote
  excluded_from_stats?: boolean
  exclusion_reason?: string
}
export const modeNames: Record<Mode, string> = {
  gray4: '炼狱 · 灰烬之冠 4',
  rift50: '神话裂隙 50 层',
  plague20: '折磨 · 瘟疫之地 20',
  torment39: '折磨 · 3-9',
}
export const gameNames: Record<Game, string> = { deskrawl: '桌面破坏神', tbh: 'Task Bar Hero' }
export const automationGameNames: Record<AutomationGame, string> = { ...gameNames, throne: '挂机王座' }
export const throneModes: Record<ThroneMode, string> = {
  observe: '只看战况',
  daily: '托管日常',
  push: '辅助开荒',
}
export const automationModeNames = { ...modeNames, ...throneModes }
export const throneSkills = [
  '狂战士/旋风斧',
  '狂战士/战吼',
  '圣光祭司/圣光束缚',
  '圣光祭司/圣光鼓舞',
  '赤焰法师/龙破炎波',
  '赤焰法师/炽光击阵',
  '冰霜法师/冰霜新星',
  '冰霜法师/寒冰牢笼',
  '暗夜游侠/穿刺重箭',
  '暗夜游侠/疾风连射',
] as const
export type AutomationSettings = {
  deskrawl_minutes: number
  deskrawl_auto_chests: boolean
  tbh_minutes: number
  tbh_auto_corrode: boolean
  immediate: boolean
  tbh_free: number
  idle_seconds: number
  focus: 'global' | 'games'
  restore: boolean
  notify: boolean
  deskrawl_mode: DeskrawlMode
  tbh_mode: TBHMode
  throne_mode: ThroneMode
  throne_minutes: number
  throne_free: number
  throne_audit: boolean
  throne_eggs: boolean
  throne_collect: boolean
  throne_forge: boolean
  throne_skills: boolean
  throne_skill_once: number
  throne_skill_daily: number
  throne_gold_floor: number
  throne_skill_allow: string[]
}
export const automationDefaults: AutomationSettings = {
  deskrawl_minutes: 10,
  deskrawl_auto_chests: false,
  tbh_minutes: 10,
  tbh_auto_corrode: false,
  immediate: true,
  tbh_free: 14,
  idle_seconds: 50,
  focus: 'global',
  restore: true,
  notify: true,
  deskrawl_mode: 'rift50',
  tbh_mode: 'plague20',
  throne_mode: 'observe',
  throne_minutes: 10,
  throne_free: 10,
  throne_audit: false,
  throne_eggs: false,
  throne_collect: false,
  throne_forge: false,
  throne_skills: false,
  throne_skill_once: 0,
  throne_skill_daily: 0,
  throne_gold_floor: 0,
  throne_skill_allow: [],
}
export const throneForgeDetail =
  '每次合成 9 件同品质的普通或优秀闲置装备。装等 1、10、20、30 可以混装，每件须未锁定、不可交易。'
export const deskrawlAutoChestDetail =
  '灰 4 和裂隙 50 只开本趟新增的普通、银色、黄金（金色）免费宝箱。只标最少件数时跳过。关闭后仍拾取并原样存仓。神话宝箱始终原样入库。'
const tbhCorrodeThenStore = '按游戏筛选批量腐蚀全背包中符合条件的物品，再按原流程入库。'
const tbhStoreDirectly = '将背包现有物品按原流程直接入库。'
export const tbhAutoCorrodeDetail = `开启时${tbhCorrodeThenStore}关闭时${tbhStoreDirectly}`
export function tbhStorageDetail(free: number, autoCorrode?: boolean) {
  const threshold = `背包剩 ${free} 格或更少时，`
  if (typeof autoCorrode !== 'boolean') return threshold + '触发背包整理。当前无法读取 TBH 的自动腐蚀设置。'
  return threshold + (autoCorrode ? tbhCorrodeThenStore : tbhStoreDirectly)
}
export type WarehouseChestJob = {
  active: boolean
  phase?: string
  detail?: string
  page?: number
  batch?: number
  taken?: number
  opened?: number
  sold?: number
  salvaged?: number
  stored?: number
  skipped?: number
}
export type AutomationState = State & {
  enabled?: boolean
  hold?: boolean
  paused?: boolean
  mode?: Mode
  level?: string | number
  wave?: string | number
  skulls?: number
  pollution?: number
  next_at?: number
  last_pick?: number
  failures?: number
  chests?: string[]
  chest_job?: WarehouseChestJob
}
export type AutomationEvent = Timed & {
  game: AutomationGame
  kind: string
  detail: string
  mode?: Mode | ThroneMode
  name?: string
  count?: number
  gain?: number
  before?: string | number
  after?: string | number
  items?: string[]
  duration?: number
}
export type ThroneDeath = { hero?: string; skill?: string; damage?: number }
export type ThroneRun = Timed & {
  id: number
  time?: string
  level: string
  kind: '通关' | '战败'
  seconds?: number | null
  gold?: number | null
  baseline?: boolean
  source?: string
  first_death?: ThroneDeath | null
  deaths?: ThroneDeath[]
}
export type ThroneLoot = Timed & {
  id: number
  time?: string
  name: string
  kind: string
  quality?: string
  item_level?: number
  count: number | null
  source: string
  verified?: boolean
  baseline?: boolean
  confirmed_in_bag?: boolean
}
export type ThroneAction = Timed & {
  id: string
  operation: string
  target?: string
  detail?: string
  outcome: 'pending' | 'confirmed' | 'review' | 'cancelled'
  cost?: number
}
type ThroneDetails = {
  material_used?: number
  material_capacity?: number
  follower?: number
  follower_capacity?: number
  bank_used?: number
  bank_capacity?: number
  gold?: number
  keys?: number
  eggs?: string
  eggs_at?: string
  auto_collect?: boolean
  protect_trade?: boolean
  each_stage?: boolean
  collected_total?: number
  last_audit_at?: string
  heroes?: string[]
  combat?: string[]
  advice?: string
}
export type ThroneBook = {
  wins: number
  losses: number
  baseline_wins?: number
  baseline_losses?: number
  average_seconds: number | null
  best_clear: string | null
  best_seen?: string | null
  last_result_at?: string | null
  error?: string
  stall?: {
    level: string
    count: number
    first_death?: ThroneDeath | null
    recent?: { time?: string; seconds?: number | null; first_death?: ThroneDeath | null }[]
  } | null
  runs: ThroneRun[]
  loot: ThroneLoot[]
  actions: ThroneAction[]
  pending?: ThroneAction | null
  observations?: { [Key in keyof ThroneDetails]?: { value: NonNullable<ThroneDetails[Key]>; when: string } }
  inventory?: {
    bag_used?: number
    capacity?: number
    equipment_counts?: Record<string, number>
    materials?: Record<string, number>
    field_times?: Record<string, string>
    when?: string
  }
}
export type ThroneState = Omit<AutomationState, 'mode' | 'level'> &
  ThroneDetails & {
    mode?: ThroneMode
    level?: string
    last_frame_at?: string
    last_result_at?: string
    frame_stale?: boolean
    next_kind?: string
    book?: ThroneBook
  }
export type AutomationData = {
  settings: Partial<AutomationSettings>
  deskrawl: AutomationState
  tbh: AutomationState
  throne?: ThroneState
  events: AutomationEvent[]
}
export type MarketUpdate = {
  running: boolean
  total: number
  done: number
  failed: number
  updated_at: string | null
  limited: boolean
}
export type LocalGameCommand = 'games-start' | 'games-exit'
export type CloudState = 'running' | 'pending' | 'synced' | 'error' | 'unsupported' | 'unknown'
export type LocalGames = {
  enabled: boolean
  busy: boolean
  pending_restore?: boolean
  operation?: LocalGameCommand
  receipt?: Result
  steam?: {
    known: boolean
    logged_in: boolean
    games: Record<AutomationGame, boolean>
    cloud: Record<AutomationGame, CloudState>
  }
}
export type Data = {
  flags: { paused: boolean; stop: boolean; observer_stop: boolean; auto_return: boolean }
  status: State
  observer: State & {
    tbh?: WindowState
    deskrawl?: WindowState
    foreground?: string
    frames?: number
    focus_switches?: number
    seconds?: number
  }
  items: Item[]
  loot?: LootRow[]
  market_update?: MarketUpdate
  runs: Run[]
  trips: Trip[]
  sales: Sale[]
  tbh: TBH[]
  pickups: Pickup[]
  preview: { updated_at?: string; items: Preview[]; phase?: string; detail?: string; blocker_count?: number }
  stats: Record<string, unknown>
  icons: Record<string, string>
  warnings: string[]
  readonly?: boolean
  automation?: AutomationData
  local_games?: LocalGames
}
export type Summary = { name: string; known: number; unknown: number; occurrences: number; when: string }
export type Row = Record<string, unknown>
export type Detail = {
  title: string
  subtitle: string
  fields: [string, string][]
  report?: string
  icon?: string
  color?: string
}
export type Route = {
  page: Page
  section?: Section
  term?: string
  filter?: string
  game?: Game
  automationGame?: AutomationGame
  nonce?: number
}
export const DASH = '—'
export function fmt(n: unknown, decimals = 0) {
  return typeof n === 'number' && Number.isFinite(n)
    ? n.toLocaleString('zh-CN', { maximumFractionDigits: decimals })
    : DASH
}
export function dateKey(d: Date) {
  return [d.getFullYear(), (d.getMonth() + 1 + '').padStart(2, '0'), (d.getDate() + '').padStart(2, '0')].join(
    '-',
  )
}
export function parseDay(k: string) {
  return new Date(k + 'T12:00:00')
}
export const moment = (s?: string, short = false) =>
  !s ? DASH : short ? s.slice(11, 19) : s.slice(5, 10).replace('-', '/') + '  ' + s.slice(11, 19)
export function elapsed(seconds: unknown) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return DASH
  const n = Math.round(seconds)
  return n >= 3600
    ? Math.floor(n / 3600) + ' 小时 ' + Math.floor((n % 3600) / 60) + ' 分'
    : n >= 60
      ? Math.floor(n / 60) + ' 分 ' + (n % 60) + ' 秒'
      : n + ' 秒'
}
export function mean(rows: { duration?: number | null }[]) {
  const values = rows.flatMap((r) => (r.duration != null && r.duration > 0 ? [r.duration] : []))
  return values.length ? Math.round((values.reduce((a, b) => a + b) * 10) / values.length) / 10 : null
}
export function sum(rows: (number | null | undefined)[]) {
  const values = rows.filter((x): x is number => typeof x === 'number' && Number.isFinite(x))
  return values.length ? values.reduce((x, y) => x + y, 0) : null
}
export function throneDuration(seconds?: number | null) {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return DASH
  const centiseconds = Math.round(seconds * 100)
  const minutes = Math.floor(centiseconds / 6000)
  return minutes > 0
    ? `${minutes}:${((centiseconds % 6000) / 100).toFixed(2).padStart(5, '0')}`
    : `${(centiseconds / 100).toFixed(2)} 秒`
}

export function throneBag(state?: ThroneState) {
  const ratios = [
    { used: state?.bag_used, capacity: state?.capacity, when: state?.book?.inventory?.field_times?.bag_used },
    {
      used: state?.book?.inventory?.bag_used,
      capacity: state?.book?.inventory?.capacity,
      when: state?.book?.inventory?.field_times?.bag_used ?? state?.book?.inventory?.when,
    },
  ]
  for (const { used, capacity, when } of ratios) {
    if (
      used != null &&
      capacity != null &&
      Number.isInteger(used) &&
      Number.isInteger(capacity) &&
      used >= 0 &&
      capacity > 0 &&
      used <= capacity
    ) {
      return { used, capacity, free: capacity - used, when }
    }
  }
}

export function throneReading<Key extends keyof ThroneDetails>(state: ThroneState | undefined, key: Key) {
  return state?.[key] ?? state?.book?.observations?.[key]?.value
}

export function throneDue(state?: ThroneState) {
  return Boolean(
    state?.enabled &&
    !state.paused &&
    !state.hold &&
    !state.stale &&
    !state.frame_stale &&
    state.last_frame_at &&
    (state.mode === 'daily' || state.mode === 'push') &&
    state.next_kind &&
    Number.isFinite(state.next_at) &&
    Number(state.next_at) > 0,
  )
}

export function throneAverage(runs: ThroneRun[]) {
  const times = runs.flatMap((run) =>
    run.kind === '通关' &&
    !run.baseline &&
    typeof run.seconds === 'number' &&
    Number.isFinite(run.seconds) &&
    run.seconds > 0
      ? [run.seconds]
      : [],
  )
  const total = sum(times)
  return total == null ? null : Math.round((total / times.length) * 100) / 100
}

export function filtered(data: Data, span: DateSpan) {
  if (!span.from && !span.to) return data
  const keep = (r: Timed) =>
    !!r.when && (!span.from || r.when.slice(0, 10) >= span.from) && (!span.to || r.when.slice(0, 10) <= span.to)
  const throne = data.automation?.throne
  const book = throne?.book
  const throneRuns = book?.runs.filter(keep) || []
  const clears = throneRuns.filter((r) => r.kind === '通关' && !r.baseline)
  return {
    ...data,
    items: data.items.filter(keep),
    ...(data.loot && { loot: data.loot.filter(keep) }),
    runs: data.runs.filter(keep),
    sales: data.sales.filter(keep),
    tbh: data.tbh.filter(keep),
    trips: data.trips.filter(keep),
    pickups: data.pickups.filter(keep),
    ...(data.automation && {
      automation: {
        ...data.automation,
        events: data.automation.events.filter(keep),
        ...(book && {
          throne: {
            ...throne,
            book: {
              ...book,
              wins: clears.length,
              losses: throneRuns.filter((r) => r.kind === '战败' && !r.baseline).length,
              baseline_wins: throneRuns.filter((r) => r.kind === '通关' && r.baseline).length,
              baseline_losses: throneRuns.filter((r) => r.kind === '战败' && r.baseline).length,
              average_seconds: throneAverage(throneRuns),
              runs: throneRuns,
              loot: book.loot.filter(keep),
              actions: book.actions.filter(keep),
            },
          },
        }),
      },
    }),
  }
}
export function totals(items: Item[]): Summary[] {
  const map = new Map<string, Summary>()
  for (const row of items) {
    const name = row.name || '名称待核'
    const x = map.get(name) ?? { name, known: 0, unknown: 0, occurrences: 0, when: row.when }
    x.occurrences++
    if (row.count == null) x.unknown++
    else x.known += row.count
    map.set(name, x)
  }
  return [...map.values()].sort((a, b) => b.known - a.known || b.occurrences - a.occurrences)
}
export function qualityTone(value?: string | null) {
  if (!value) return 'muted'
  if (/远古|神圣|黑雾|紫色/.test(value)) return 'violet'
  if (/橙色|传[奇说]/.test(value)) return 'orange'
  if (/黄色|稀有/.test(value)) return 'gold'
  if (/蓝色|优秀/.test(value)) return 'blue'
  if (/绿色/.test(value)) return 'green'
  return 'muted'
}
export const qualityLabel = (s?: string | null) => s || '待核'
export function activity(data: Data, game: 'gray' | 'tbh') {
  const gray = game === 'gray'
  const automation = data.automation?.[gray ? 'deskrawl' : 'tbh']
  if (automation?.enabled) {
    if (automation.hold) return { title: '等待核对', tone: 'paused' }
    if (automation.paused) return { title: '已暂停', tone: 'paused' }
    if (automation.passive) return { title: '原生续战', tone: 'paused' }
    if (automation.stale || /异常|待核|需核对|暂停/.test(automation.phase || ''))
      return { title: '等待核对', tone: 'paused' }
    const detail = automation.detail || ''
    if (/系统未授予游戏前台|占用前台|等待游戏前台|系统对话框/.test(detail))
      return { title: '等待前台', tone: 'paused' }
    if (/等待空闲|等待电脑空闲/.test(detail)) return { title: '等待空闲', tone: 'paused' }
    return { title: '运行中', tone: 'ok' }
  }
  const status = gray ? data.status : data.observer
  if (gray && data.flags.paused && !data.flags.stop) return { title: '已暂停', tone: 'paused' }
  if (gray ? data.flags.stop : data.flags.observer_stop)
    return { title: gray ? '已停止' : '观察已停止', tone: 'off' }
  if (!status.active || (gray && status.worker_running === false))
    return { title: status.stale ? '未连接' : '未运行', tone: 'off' }
  if (gray && data.status.passive) return { title: '原生续战', tone: 'paused' }
  if (gray && /暂停|核对现场|等待手动|异常/.test(status.phase || ''))
    return { title: status.phase!, tone: 'paused' }
  if (!gray && (data.observer.tbh?.stale || /停滞|暂停|未看到/.test(data.observer.tbh?.phase || '')))
    return { title: '待检查', tone: 'paused' }
  return { title: gray ? '运行中' : '观察中', tone: 'ok' }
}
export function throneActivity(state?: ThroneState) {
  if (!state?.enabled) {
    return state?.phase === '未连接' ? { title: '未连接', tone: 'off' } : { title: '未启动', tone: 'off' }
  }
  if (state.hold) return { title: '待核对', tone: 'paused' }
  if (state.paused) return { title: '已暂停', tone: 'paused' }
  if (!state.last_frame_at) return { title: '等待画面', tone: 'paused' }
  if (state.stale || state.frame_stale || /未知|失效|遮挡|未找到|最小化|等待有效画面/.test(state.phase || ''))
    return { title: '画面未知', tone: 'paused' }
  const issue = [state.phase, state.detail].join(' ')
  if (/等待前台|等待空闲|等待系统对话框/.test(issue)) return { title: '等待空闲', tone: 'paused' }
  return { title: '观察中', tone: 'ok' }
}
export function saleChart(rows: Sale[], minutes: number) {
  const known = rows.filter((s) => s.gold != null && Number.isFinite(Date.parse(s.when)))
  if (!known.length) return []
  const times = known.map((s) => Date.parse(s.when))
  const min = times.reduce((a, b) => Math.min(a, b)),
    max = times.reduce((a, b) => Math.max(a, b))
  const step = Math.max(minutes, Math.ceil((max - min) / 60000 / 80 / minutes) * minutes) * 60000
  const start = Math.floor(min / step) * step
  const bins = Array.from({ length: Math.max(2, Math.floor((max - start) / step) + 1) }, (_, i) => ({
    time: start + i * step,
    until: start + (i + 1) * step,
    value: 0,
    native: 0,
    shop: 0,
    count: 0,
  }))
  known.forEach((r, i) => {
    const b = bins[Math.floor((times[i] - start) / step)]
    b.value += r.gold!
    b[r.kind === '原生出售' ? 'native' : 'shop'] += r.gold!
    b.count++
  })
  return bins
}
export type AutomationAction = 'start' | 'pause' | 'resume' | 'stop'
export type AutomationCommand = `${AutomationAction}-${AutomationGame | 'both' | 'all'}`
export type Command =
  | AutomationCommand
  | LocalGameCommand
  | 'warehouse-chests-deskrawl'
  | 'pause-gray'
  | 'resume-gray'
  | 'stop-gray'
  | 'start-gray'
  | 'stop-observer'
  | 'start-observer'
export type Result = { ok: boolean; message: string; filename?: string }
export interface Bridge {
  snapshot(rev: string): Promise<{ revision: string; data?: Data }>
  preferences(): Promise<Partial<Prefs>>
  save_preferences(p: Prefs): Promise<boolean>
  save_automation?(p: Partial<AutomationSettings>): Promise<Result>
  export_csv(tag: string, rows: string[][]): Promise<Result>
  open_exports(): Promise<boolean>
  request(action: Command): Promise<Result>
  refresh_market?(ids: string[]): Promise<Result>
  refresh_market_all?(): Promise<Result>
  loot_evidence?(id: string): Promise<{ ok: boolean; image?: string; message?: string }>
  open_market?(id: string): Promise<Result>
  start_local_games?(): Promise<Result>
  exit_local_games?(): Promise<Result>
  open_web_console?(): Promise<Result>
}
declare global {
  interface Window {
    pywebview?: { api: Bridge }
  }
}
export const bridge = () => window.pywebview?.api
