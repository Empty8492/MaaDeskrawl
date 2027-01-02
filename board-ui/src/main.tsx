import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Toaster, toast } from 'sonner'
import { Command as Palette } from 'cmdk'
import {
  Archive,
  Activity,
  Flame,
  BowArrow,
  Crown,
  ArrowUpRight,
  HardDrive,
  Layers,
  LayoutDashboard,
  Menu as Hamburger,
  PanelLeftClose,
  PanelLeftOpen,
  Package,
  Radio,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  Swords,
  Wallet,
} from 'lucide-react'
import {
  automationDefaults,
  automationGameNames,
  bridge,
  defaults,
  deskrawlAutoChestDetail,
  gameNames,
  modeNames,
  tbhAutoCorrodeDetail,
  tbhStorageDetail,
  throneForgeDetail,
  throneModes,
  type AutomationCommand,
  type AutomationData,
  type AutomationSettings,
  filtered,
  pages,
  type Command,
  type Data,
  type DateSpan,
  type Detail,
  type Game,
  type Page,
  type Prefs,
  type Route,
} from './model'
import { Icons, Preferences, ItemIcon, Logo, Modal, Select, DateFilter, DetailDialog } from './parts'
import { AppearanceSwitch, initialAppearance, useLook } from './Appearance'
import Overview from './Overview'
import Records from './Records'
import { GameHub, type AskControl } from './Automation'
import AutomationSettingsPage from './AutomationSettings'
import LootLedger from './LootLedger'
import ThroneHub from './ThroneHub'
import { includedLoot, lootQuality } from './lootModel'
import './style.css'
import './loot.css'
import './motion.css'

const nav = {
  home: LayoutDashboard,
  loot: Layers,
  deskrawl: Flame,
  taskbarhero: BowArrow,
  throne: Crown,
  runs: Swords,
  items: Package,
  sales: Wallet,
  trips: Archive,
  tbh: Radio,
  automation: Activity,
  'automation-settings': Settings2,
}
const controls: Record<Exclude<Command, AutomationCommand>, [string, string]> = {
  'games-start': [
    '在本机开启三款游戏',
    '通过本机 Steam 开启桌面破坏神、Task Bar Hero 和挂机王座。若有上次安全关闭留下的会话记录，游戏经核实后会请求恢复对应助手。',
  ],
  'games-exit': [
    '在本机关闭三款游戏',
    '等待助手交还键鼠并核对未完成的操作，再正常关闭桌面破坏神、Task Bar Hero 和挂机王座，检查 Steam 云存档同步结果。',
  ],
  'warehouse-chests-deskrawl': [
    '清理仓库宝箱',
    '本次手动清箱独立于日常自动开箱设置。逐页取出免费且未锁定的宝箱，每批最多取空格的一半，按内含数量预留空间。整批开完后读日志。商店会一键出售全背包未锁定的普通、优秀、稀有装备，包括原有物品。普通角色传奇分解为材料，仆从和特殊装备保留，最后全部存入并回灰 4。',
  ],
  'start-gray': [
    '启动灰 4 助手',
    '将启用进包、商店出售和白名单入库。请确认游戏已在炼狱灰 4，背包中只保留已锁定的装备和自动消耗品。',
  ],
  'stop-gray': ['停止灰 4 助手', '停止灰 4 收存和输入。两个游戏、双窗口观察和已有记录都会保留。'],
  'pause-gray': ['暂停灰 4 输入', '暂停灰 4 的拾取、交易和收存。两个游戏仍可原生战斗。'],
  'resume-gray': ['继续灰 4 收存', '请确认当前背包和界面没有被手动调整。恢复后请切回游戏。'],
  'start-observer': [
    '开启双窗口观察',
    '只读取两个游戏的窗口画面，用于更新状态和记录。此操作不会启动灰 4 收存。',
  ],
  'stop-observer': ['停止双窗口观察', '将停止两款游戏的画面采集。灰 4 助手单独运行，不会随观察器一起停止。'],
}

function autoChestCopy(enabled?: boolean) {
  if (typeof enabled !== 'boolean') return '当前无法读取桌面破坏神的宝箱自动开启设置。'
  return enabled
    ? '已启用宝箱自动开启。仅开启本趟新增且件数明确、未锁定的普通、银色和金色免费宝箱，含回城补开。只标最少件数的宝箱和神话宝箱原样保留。'
    : '宝箱自动开启已关闭，日常新捡且来源已核实、未锁定的宝箱原样存仓。'
}

function commandCopy(action: Command, saved: Partial<AutomationSettings>): [string, string] {
  if (action === 'start-gray' || action === 'resume-gray') {
    const [name, copy] = controls[action]
    return [name, copy + autoChestCopy(saved.deskrawl_auto_chests)]
  }
  if (action in controls) return controls[action as keyof typeof controls]
  const settings = { ...automationDefaults, ...saved }
  const [verb, target] = (action as AutomationCommand).split('-')
  const groupNames = { deskrawl: '桌面破坏神', tbh: 'TBH', throne: '挂机王座', both: '双挂', all: '三挂' }
  const game = groupNames[target as keyof typeof groupNames]
  const name = { start: '启动', resume: '继续', pause: '暂停', stop: '停止' }[verb] + game
  if (verb === 'stop' || verb === 'pause') return [name, '停止向所选游戏发送输入。原生战斗仍可继续。']
  const detail: string[] = []
  const includesDeskrawl = target === 'deskrawl' || target === 'both' || target === 'all'
  const includesTbh = target === 'tbh' || target === 'both' || target === 'all'
  if (includesDeskrawl)
    detail.push(modeNames[settings.deskrawl_mode] + ' · 每 ' + settings.deskrawl_minutes + ' 分钟拾取。')
  if (includesTbh) detail.push(modeNames[settings.tbh_mode] + ' · 每 ' + settings.tbh_minutes + ' 分钟开箱。')
  if (includesDeskrawl && settings.deskrawl_mode === 'rift50')
    detail.push('神话裂隙 50 每次通关结算消耗 3 个炼狱头骨。')
  if (includesDeskrawl)
    detail.push(
      autoChestCopy(saved.deskrawl_auto_chests),
      '回城后一键出售全背包普通、优秀、稀有装备，含原有未锁定装备。确认普通角色传奇后批量分解，剩余物品存仓。',
    )
  if (includesTbh) {
    const autoCorrode = saved.tbh_auto_corrode
    if (typeof autoCorrode === 'boolean') detail.push(`TBH 自动腐蚀${autoCorrode ? '已开启' : '已关闭'}。`)
    detail.push(tbhStorageDetail(settings.tbh_free, autoCorrode))
  }
  if (target === 'throne' || target === 'all') {
    detail.push('挂机王座 · ' + throneModes[settings.throne_mode] + '。')
    if (settings.throne_mode === 'observe') {
      detail.push('读取可见战场及面板，原生战斗照常进行。')
    } else {
      if (settings.throne_audit) detail.push(`每 ${settings.throne_minutes} 分钟核账一次。`)
      if (settings.throne_eggs) detail.push('处理已成熟的蛋并补窝。')
      if (settings.throne_collect) detail.push('核验原生收取后补收。')
      if (settings.throne_forge)
        detail.push(`装备背包剩 ${settings.throne_free} 格或更少时核验合成。` + throneForgeDetail)
      if (settings.throne_mode === 'push' && settings.throne_skills) {
        if (
          settings.throne_skill_once > 0 &&
          settings.throne_skill_daily > 0 &&
          settings.throne_skill_allow.length
        ) {
          detail.push(
            `技能升级需现场核验，单次上限 ${settings.throne_skill_once} 金币，每日上限 ${settings.throne_skill_daily} 金币，余额至少保留 ${settings.throne_gold_floor} 金币。`,
          )
        } else {
          detail.push('技能升级需先保存有效预算并勾选允许的技能。')
        }
      }
    }
  }
  return [name, detail.join('')]
}

function useData() {
  const [data, set] = useState<Data>()
  const [error, fail] = useState('')
  const [busy, busySet] = useState(false)
  const previous = useRef(''),
    requesting = useRef<Promise<void> | undefined>(undefined),
    prefsLoaded = useRef(false)
  const [prefs, save] = useState(() => ({ ...defaults, appearance: initialAppearance() }))
  const writingPrefs = useRef(Promise.resolve())
  const refresh = useCallback(async (manual = false, afterPending = false) => {
    const api = bridge()
    if (!api || (requesting.current && !afterPending)) return
    while (requesting.current) await requesting.current
    if (manual) busySet(true)
    const request = (async () => {
      try {
        if (!prefsLoaded.current) {
          save({ ...defaults, ...(await api.preferences()) })
          prefsLoaded.current = true
        }
        const result = await api.snapshot(manual ? '' : previous.current)
        if (result.data) set(result.data)
        previous.current = result.revision
        fail('')
        if (manual) toast.success('本地记录已刷新')
      } catch {
        fail('读取本地账本失败，正在重试。')
        if (manual) toast.error('无法刷新本地记录')
      }
    })()
    requesting.current = request
    try {
      await request
    } finally {
      requesting.current = undefined
      busySet(false)
    }
  }, [])
  useEffect(() => {
    const ready = () => void refresh()
    window.addEventListener('pywebviewready', ready)
    ready()
    const poll = setInterval(ready, prefs.interval * 1000)
    const missing = setTimeout(() => {
      if (!bridge()) fail('请通过「双游戏看板」或「查看灰4记录」启动本地窗口。')
    }, 5000)
    return () => {
      clearInterval(poll)
      clearTimeout(missing)
      window.removeEventListener('pywebviewready', ready)
    }
  }, [refresh, prefs.interval])
  function change(p: Partial<Prefs>) {
    const next = { ...prefs, ...p }
    save(next)
    const api = bridge()
    if (api && !data?.readonly)
      writingPrefs.current = writingPrefs.current
        .then(async () => {
          if (!(await api.save_preferences(next))) throw new Error('无法保存看板偏好')
        })
        .catch(() => {
          toast.error('偏好设置仅在本次窗口生效')
        })
  }
  return { data, error, busy, prefs, change, refresh }
}

function SearchPanel({
  data,
  close,
  go,
  settings,
}: {
  data: Data
  close: () => void
  go: (r: Route) => void
  settings: () => void
}) {
  const [text, set] = useState('')
  const rows = useMemo(() => {
    const result = new Map<string, { name: string; color: string | null; game?: Game; label: string }>()
    if (data.loot) {
      for (const row of data.loot) {
        if (!includedLoot(row)) continue
        const key = row.game + ':' + row.name
        if (row.name && !result.has(key))
          result.set(key, {
            name: row.name,
            color: row.color,
            game: row.game,
            label: gameNames[row.game] + ' · ' + lootQuality(row),
          })
      }
    } else {
      for (const row of data.items) {
        if (row.name && !result.has(row.name))
          result.set(row.name, {
            name: row.name,
            color: row.color || null,
            label: row.color || '颜色待核',
          })
      }
    }
    return [...result.entries()]
  }, [data])
  const q = text.toLowerCase().trim()
  return (
    <Modal title="搜索与跳转" close={close} wide>
      <Palette label="搜索与跳转" shouldFilter={false} loop>
        <div className="cmd-input">
          <Search size={19} />
          <Palette.Input autoFocus placeholder="输入页面、装备名或 TBH 事件" value={text} onValueChange={set} />
          <kbd>ESC</kbd>
        </div>
        <Palette.List>
          <Palette.Empty>没有找到匹配的页面或记录</Palette.Empty>
          <Palette.Group heading="页面">
            {(Object.keys(nav) as Page[])
              .filter((p) => p !== 'throne' || !!data.automation?.throne)
              .filter((p) =>
                ((p === 'home' ? '三游戏总览 双游戏总览 首页' : pages[p]) + ' ' + p).toLowerCase().includes(q),
              )
              .map((p) => {
                const I = nav[p]
                return (
                  <Palette.Item key={p} value={p} onSelect={() => go({ page: p })}>
                    <I size={18} />
                    {p === 'home' && data.automation?.throne ? '三游戏总览' : pages[p]}
                    <ArrowUpRight size={16} />
                  </Palette.Item>
                )
              })}
            {'偏好设置'.includes(q) && (
              <Palette.Item value="prefs" onSelect={settings}>
                <Settings2 size={18} />
                偏好设置
                <ArrowUpRight size={16} />
              </Palette.Item>
            )}
          </Palette.Group>
          <Palette.Group heading={q ? '收获物品' : '最近进包'}>
            {rows
              .filter(([, row]) => row.name.toLowerCase().includes(q))
              .slice(0, q ? 15 : 4)
              .map(([key, row]) => (
                <Palette.Item
                  key={key}
                  value={'item-' + key}
                  onSelect={() => go({ page: row.game ? 'loot' : 'items', term: row.name, game: row.game })}
                >
                  <ItemIcon name={row.name} color={row.color} />
                  {row.name}
                  <span>{row.label}</span>
                </Palette.Item>
              ))}
          </Palette.Group>
          {q && (
            <Palette.Group heading="TBH 观测">
              {[...new Set(data.tbh.filter((t) => t.detail?.toLowerCase().includes(q)).map((t) => t.detail))]
                .slice(0, 6)
                .map((t) => (
                  <Palette.Item key={t} value={'tbh-' + t} onSelect={() => go({ page: 'tbh', term: t })}>
                    <Radio size={16} />
                    {t}
                    <ArrowUpRight size={15} />
                  </Palette.Item>
                ))}
            </Palette.Group>
          )}
        </Palette.List>
      </Palette>
    </Modal>
  )
}
function Settings({
  prefs,
  change,
  close,
  canOpenWeb,
}: {
  prefs: Prefs
  change: (p: Partial<Prefs>) => void
  close: () => void
  canOpenWeb: boolean
}) {
  async function openWeb() {
    try {
      const result = await bridge()?.open_web_console?.()
      if (!result?.ok) toast.error(result?.message || '无法打开网页登录页')
    } catch {
      toast.error('无法打开网页登录页')
    }
  }
  return (
    <Modal title="看板偏好" subtitle="这些选项只影响看板的显示。" close={close}>
      <div className="pref-row">
        <span>外观</span>
        <AppearanceSwitch
          value={prefs.appearance}
          onChange={(appearance) => change({ appearance })}
          label="偏好外观"
        />
      </div>
      <div className="pref-row">
        <span>记录刷新间隔</span>
        <Select
          label="记录刷新间隔"
          value={prefs.interval + ' 秒'}
          options={['2 秒', '5 秒', '15 秒', '30 秒']}
          action={(v) => change({ interval: parseInt(v) })}
          small
        />
      </div>
      {(
        [
          ['compact', '紧凑表格'],
          ['quiet', '减少数字动画'],
          ['collapsed', '收起侧边栏'],
        ] as const
      ).map(([k, label]) => (
        <div className="pref-row" key={k}>
          <span>{label}</span>
          <button
            className="switch"
            role="switch"
            aria-checked={prefs[k]}
            aria-label={label}
            onClick={() => change({ [k]: !prefs[k] })}
          >
            <span />
          </button>
        </div>
      ))}
      <div className="pref-row">
        <span>远程看板</span>
        <button className="button" disabled={!canOpenWeb} onClick={openWeb}>
          打开网页登录页
          <ArrowUpRight size={15} aria-hidden="true" />
        </button>
      </div>
      <div className="privacy">
        <HardDrive size={17} />
        数据保存在本地，关闭窗口不会停止收存或观察。
      </div>
    </Modal>
  )
}
function Rules({ close, auto, throne }: { close: () => void; auto: boolean; throne: boolean }) {
  return (
    <Modal
      title="运行规则"
      subtitle={throne ? '三款游戏独立控制' : '桌面破坏神与 TBH 独立控制'}
      close={close}
      wide
    >
      <div className="rules">
        <section>
          <h3>01　商店出售</h3>
          <p>商店一键出售全背包未锁定的普通、优秀、稀有装备，包括原有物品。消耗品必须取消勾选。</p>
        </section>
        <section>
          <h3>02　分解和入库</h3>
          <p>
            普通角色传奇批量分解，传奇仆从和特殊装备保留。分解范围不明确时跳过分解。其余物品全部存入，保留锁定物品和自动药品。
          </p>
        </section>
        <section>
          <h3>03　仓满处理</h3>
          <p>全部 8 页满后返回灰 4 原生续战，停止自动收存。背包满且无法腾出空位时保留现场。</p>
        </section>
        <section>
          <h3>04　焦点与观察</h3>
          <p>
            已启用的游戏任务轮流使用前台键鼠。挂机设置中可限制切窗范围。
            {auto ? '旧版灰 4 助手仍按原设置在 TBH 定时开箱后尝试切回灰 4。' : ''}
          </p>
        </section>
        <section>
          <h3>日常宝箱</h3>
          <p>宝箱自动开启默认关闭，可在「挂机设置」中修改。{deskrawlAutoChestDetail}</p>
          <p>「清理仓库宝箱」是独立的手动任务，需要单独确认。</p>
        </section>
        <section>
          <h3>TBH 背包整理</h3>
          <p>背包剩余空格为整理阈值或更少时触发。自动腐蚀默认关闭，可在「挂机设置」中修改。</p>
          <p>{tbhAutoCorrodeDetail}</p>
        </section>
        {throne && (
          <section>
            <h3>挂机王座</h3>
            <p>
              由游戏自行推进主线和领取每关收获。观察模式只采集可见画面。托管和辅助开荒按单项开关运行，背包余量低时提醒。
            </p>
          </section>
        )}
      </div>
    </Modal>
  )
}
function Confirm({
  action,
  close,
  onUpdate,
  settings,
  saveFirst,
}: {
  action: Command
  close: () => void
  onUpdate: () => void
  settings?: Partial<AutomationSettings>
  saveFirst?: Partial<AutomationSettings>
}) {
  const [sending, setSending] = useState(false)
  const inFlight = useRef(false)
  const [label, message] = commandCopy(action, { ...settings, ...saveFirst })
  const dangerous = action.startsWith('stop-') || action === 'warehouse-chests-deskrawl' || action === 'games-exit'
  async function send() {
    if (inFlight.current) return
    inFlight.current = true
    setSending(true)
    try {
      const api = bridge()
      if (saveFirst) {
        if (!api?.save_automation) throw new Error('当前窗口无法保存挂机模式')
        const saved = await api.save_automation(saveFirst)
        if (!saved.ok) {
          toast.error(saved.message || '挂机模式未保存')
          return
        }
      }
      const result = await (action === 'games-start'
        ? api?.start_local_games?.()
        : action === 'games-exit'
          ? api?.exit_local_games?.()
          : api?.request(action))
      if (!result?.ok) toast.error(result?.message || '请求失败')
      else toast.success(result.message)
      onUpdate()
      close()
    } catch {
      toast.error('控制请求未确认，请检查当前状态')
    } finally {
      inFlight.current = false
      setSending(false)
    }
  }
  return (
    <Modal
      title={label}
      close={() => {
        if (!sending) close()
      }}
    >
      <p className="confirm-copy">{message}</p>
      <div className="actions">
        <button className="button" disabled={sending} onClick={close}>
          取消
        </button>
        <button className={dangerous ? 'danger' : 'primary'} disabled={sending} onClick={send}>
          {sending ? '提交中…' : '确认' + label}
        </button>
      </div>
    </Modal>
  )
}

function App() {
  const { data, error, busy, prefs, change, refresh } = useData()
  const look = useLook(prefs.appearance)
  const [route, setRoute] = useState<Route>({ page: 'home' })
  const [span, filter] = useState<DateSpan>({})
  const [dialog, setDialog] = useState<'search' | 'settings' | 'rules' | null>(null)
  const [detail, show] = useState<Detail>()
  const [pending, setPending] = useState<{ action: Command; settings?: Partial<AutomationSettings> }>()
  const action = pending?.action
  const ask: AskControl = (command, settings) => setPending({ action: command, settings })
  const [mobile, toggle] = useState(false)
  const main = useRef<HTMLElement>(null)
  const close = () => setDialog(null)
  const go = (r: Route) => {
    setRoute({ ...r, nonce: Date.now() })
    toggle(false)
    close()
    main.current?.scrollTo(0, 0)
  }
  const days = useMemo(
    () =>
      data
        ? [
            ...new Set(
              [
                ...data.items,
                ...(data.loot || []),
                ...data.tbh,
                ...data.sales,
                ...data.trips,
                ...data.runs,
                ...data.pickups,
                ...(data.automation?.events || []),
                ...(data.automation?.throne?.book?.runs || []),
                ...(data.automation?.throne?.book?.loot || []),
                ...(data.automation?.throne?.book?.actions || []),
              ].flatMap((r) => (r.when ? [r.when.slice(0, 10)] : [])),
            ),
          ]
            .sort()
            .reverse()
        : [],
    [data],
  )
  const selected = useMemo(() => (data ? filtered(data, span) : undefined), [data, span])
  const automationState = data?.automation
  const seenEvents = useRef<Set<string> | undefined>(undefined)
  useEffect(() => {
    if (!automationState || data?.readonly) return
    const key = (row: AutomationData['events'][number]) => JSON.stringify(row)
    const history = automationState.events
    const identifiers = new Set(history.map(key))
    const baseline = seenEvents.current
    seenEvents.current = identifiers
    if (!baseline || automationState.settings.notify === false) return
    history
      .filter((row) => !baseline.has(key(row)) && /^(提醒|仓满|需核对现场|暂停|腐蚀|入库|切图)$/.test(row.kind))
      .slice(0, 4)
      .reverse()
      .forEach((row) => {
        const label = automationGameNames[row.game] + ' · ' + row.kind
        const publish = /提醒|仓满|暂停|需核对现场/.test(row.kind) ? toast.warning : toast.info
        publish(label, { description: row.detail, id: key(row) })
      })
  }, [automationState, data?.readonly])
  useEffect(() => {
    function keys(ev: KeyboardEvent) {
      if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === 'k' && !action) {
        ev.preventDefault()
        show(undefined)
        setDialog((v) => (v === 'search' ? null : 'search'))
      }
      if (ev.key === 'Escape') toggle(false)
    }
    document.addEventListener('keydown', keys)
    return () => document.removeEventListener('keydown', keys)
  }, [action])
  if (!data || !selected)
    return (
      <div className="loading">
        <Logo />
        <strong>MaaDeskrawl</strong>
        <p role="status">{error || '正在读取本地账本…'}</p>
        {error && (
          <button className="button" onClick={() => refresh(true)}>
            重试
          </button>
        )}
      </div>
    )
  const navButton = (page: Page) => {
    const I = nav[page]
    const label = page === 'home' ? '总览' : pages[page]
    return (
      <button
        key={page}
        title={label}
        aria-label={label}
        aria-current={route.page === page ? 'page' : undefined}
        className="nav-button"
        data-page={page}
        onClick={() => go({ page })}
      >
        <I size={18} />
        <span>{label}</span>
      </button>
    )
  }
  return (
    <Preferences.Provider value={prefs}>
      <Icons.Provider value={data.icons}>
        <div
          className={
            'shell' +
            (prefs.compact ? ' compact' : '') +
            (prefs.collapsed ? ' narrow' : '') +
            (mobile ? ' open' : '') +
            (prefs.quiet ? ' quiet' : '')
          }
        >
          {mobile && <button className="scrim" aria-label="关闭导航" onClick={() => toggle(false)} />}
          <aside>
            <button className="brand" onClick={() => go({ page: 'home' })} aria-label="MaaDeskrawl 首页">
              <Logo />
              <strong>MaaDeskrawl</strong>
            </button>
            <nav aria-label="应用导航">
              {navButton('home')}
              {navButton('loot')}
              <div className="nav-group">桌面破坏神</div>
              {(['deskrawl', 'runs', 'items', 'sales', 'trips'] as Page[]).map(navButton)}
              <div className="nav-group">TBH</div>
              {navButton('taskbarhero')}
              {navButton('tbh')}
              {data.automation?.throne && (
                <>
                  <div className="nav-group">挂机王座</div>
                  {navButton('throne')}
                </>
              )}
              <div className="nav-group">挂机管理</div>
              {navButton('automation')}
              {navButton('automation-settings')}
            </nav>
            <footer>
              <button
                className="nav-button"
                title="运行规则"
                aria-label="运行规则"
                onClick={() => {
                  toggle(false)
                  setDialog('rules')
                }}
              >
                <ShieldCheck size={18} />
                <span>运行规则</span>
              </button>
              <button
                className="nav-button"
                title="偏好设置"
                aria-label="偏好设置"
                onClick={() => {
                  toggle(false)
                  setDialog('settings')
                }}
              >
                <Settings2 size={18} />
                <span>偏好设置</span>
              </button>
              <button
                className="nav-button collapse"
                title={prefs.collapsed ? '展开侧栏' : '收起侧栏'}
                aria-label={prefs.collapsed ? '展开侧栏' : '收起侧栏'}
                onClick={() => change({ collapsed: !prefs.collapsed })}
              >
                {prefs.collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
                <span>{prefs.collapsed ? '展开侧栏' : '收起侧栏'}</span>
              </button>
            </footer>
          </aside>
          <main ref={main}>
            <div className="content" data-page={route.page}>
              <header>
                <div className="heading">
                  <button
                    className="icon-btn mobile-trigger"
                    aria-label="打开导航"
                    onClick={() => toggle(true)}
                  >
                    <Hamburger size={19} />
                  </button>
                  <h1>{route.page === 'home' && data.automation?.throne ? '三游戏总览' : pages[route.page]}</h1>
                </div>
                <div className="tools">
                  <AppearanceSwitch
                    value={prefs.appearance}
                    onChange={(appearance) => change({ appearance })}
                    label="看板外观"
                  />
                  <button
                    className="search-trigger"
                    aria-label="搜索记录或页面 Ctrl K"
                    aria-keyshortcuts="Control+K"
                    title="搜索与跳转 (Ctrl+K)"
                    onClick={() => setDialog('search')}
                  >
                    <Search size={16} />
                    <span>搜索记录或页面</span>
                    <kbd>Ctrl K</kbd>
                  </button>
                  {route.section !== 'preview' && route.page !== 'automation-settings' && (
                    <DateFilter
                      days={days}
                      value={span}
                      change={(value) => {
                        filter(value)
                        main.current?.scrollTo(0, 0)
                      }}
                    />
                  )}
                  <button
                    title="刷新本地记录"
                    aria-label="刷新本地记录"
                    disabled={busy}
                    className="icon-btn refresh"
                    onClick={() => refresh(true)}
                  >
                    <RefreshCw className={busy ? 'spin' : ''} size={16} />
                  </button>
                </div>
              </header>
              {(error || data.warnings.length > 0) && (
                <div className="warning" role="status">
                  {error || data.warnings.join('　')}
                </div>
              )}
              {route.page === 'home' ? (
                <Overview data={selected} liveThrone={data.automation?.throne} go={go} show={show} ask={ask} />
              ) : route.page === 'loot' ? (
                <LootLedger
                  key={[route.nonce, span.from, span.to].join('-')}
                  route={route}
                  data={selected}
                  refreshSnapshot={() => refresh(false, true)}
                />
              ) : route.page === 'deskrawl' || route.page === 'taskbarhero' ? (
                <GameHub
                  key={route.page}
                  data={selected}
                  game={route.page === 'deskrawl' ? 'deskrawl' : 'tbh'}
                  go={go}
                  ask={ask}
                />
              ) : route.page === 'throne' ? (
                <ThroneHub data={data} records={selected.automation?.throne?.book} go={go} ask={ask} />
              ) : route.page === 'automation-settings' ? (
                <AutomationSettingsPage data={data} onSaved={() => refresh(false, true)} />
              ) : (
                <Records
                  key={[route.nonce, span.from, span.to].join('-')}
                  route={route}
                  data={selected}
                  go={go}
                  show={show}
                />
              )}
            </div>
          </main>
          {dialog === 'search' && (
            <SearchPanel
              go={(r) => {
                if (r.term) filter({})
                go(r)
              }}
              close={close}
              data={data}
              settings={() => setDialog('settings')}
            />
          )}
          {dialog === 'settings' && (
            <Settings
              close={close}
              prefs={prefs}
              change={change}
              canOpenWeb={!data.readonly && !!data.local_games?.enabled && !!bridge()?.open_web_console}
            />
          )}
          {dialog === 'rules' && (
            <Rules close={close} auto={data.flags.auto_return} throne={!!data.automation?.throne} />
          )}
          {detail && <DetailDialog item={detail} close={() => show(undefined)} />}
          {action && (
            <Confirm
              action={action}
              settings={data.automation?.settings}
              saveFirst={pending?.settings}
              close={() => setPending(undefined)}
              onUpdate={() => refresh(false, true)}
            />
          )}
          <Toaster theme={look} position="bottom-right" richColors closeButton duration={3200} />
        </div>
      </Icons.Provider>
    </Preferences.Provider>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
