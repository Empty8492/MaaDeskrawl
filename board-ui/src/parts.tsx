import { useState, useRef, useEffect, type ReactNode, createContext, useContext } from 'react'
import {
  flip,
  offset,
  shift,
  useFloating,
  useHover,
  useFocus,
  useRole,
  useInteractions,
  autoUpdate,
  FloatingPortal,
  useDismiss,
} from '@floating-ui/react'
import * as Popover from '@radix-ui/react-popover'
import * as Dialog from '@radix-ui/react-dialog'
import * as Dropdown from '@radix-ui/react-dropdown-menu'
import { DayPicker, type DateRange } from '@daypicker/react'
import { zhCN } from '@daypicker/react/locale'
import '@daypicker/react/style.css'
import NumberFlow from '@number-flow/react'
import {
  CalendarDays,
  ChevronDown,
  X,
  Check,
  Package,
  Sword,
  Shield,
  Gem,
  Footprints,
  Coins,
  Crown,
  Box,
  CircleHelp,
  ArrowRight,
  SlidersHorizontal,
} from 'lucide-react'
import {
  dateKey,
  parseDay,
  qualityTone,
  fmt,
  defaults,
  type DateSpan,
  type Prefs,
  type Detail,
  type Route,
  type Command,
} from './model'

export const Preferences = createContext<Prefs>(defaults)
export const Icons = createContext<Record<string, string>>({})
export type Go = (route: Route) => void
export type Show = (detail: Detail) => void
export type Ask = (cmd: Command) => void
export function Logo() {
  return (
    <svg className="logo" aria-hidden="true" viewBox="0 0 32 30" shapeRendering="crispEdges">
      <path fill="#DA892D" d="M3 3H27V6H30V26H27V28H4V26H2V6H3Z" />
      <path fill="#5A341C" d="M6 8H26V25H6Z" />
      <path fill="#97501C" d="M5 10H27V23H5Z" />
      <path fill="#FFCF70" d="M5 2H26V5H5ZM2 5H5V12H2ZM27 5H30V12H27ZM1 12H31V16H1ZM3 23H29V26H3Z" />
      <path fill="#452719" d="M1 16H31V18H1ZM10 11H22V21H10Z" />
      <path fill="#F8AF43" d="M7 5H10V12H7ZM22 5H25V12H22ZM6 17H9V23H6ZM23 17H26V23H23ZM12 12H20V20H12Z" />
      <path fill="#FFEA9F" d="M12 12H20V14H12ZM3 13H6V15H3ZM7 5H10V7H7Z" />
      <path fill="#2D211A" d="M15 15H17V18H15Z" />
    </svg>
  )
}
export function NumberText({ value, digits = 0 }: { value?: number | null; digits?: number }) {
  const p = useContext(Preferences)
  if (value == null || !Number.isFinite(value)) return <>—</>
  if (p.quiet) return <>{fmt(value, digits)}</>
  return <NumberFlow value={value} locales="zh-CN" format={{ maximumFractionDigits: digits }} />
}
export function ItemIcon({ name, color, iconKey }: { name: string; color?: string | null; iconKey?: string }) {
  const icons = useContext(Icons)
  const image = icons[iconKey || name]
  const I = /箱|宝匣/.test(name)
    ? Box
    : /帽|盔|王冠/.test(name)
      ? Crown
      : /护|甲|衣/.test(name)
        ? Shield
        : /靴|鞋/.test(name)
          ? Footprints
          : /弓|刀|剑|杖/.test(name)
            ? Sword
            : /石|晶|项链|戒指/.test(name)
              ? Gem
              : /金币/.test(name)
                ? Coins
                : Package
  return (
    <span className={'item-icon q-' + qualityTone(color)}>
      {image ? <img alt="" width="34" height="34" src={image} /> : <I size={18} />}
    </span>
  )
}
export function Tip({ text, children }: { text: string; children?: ReactNode }) {
  const [open, onOpenChange] = useState(false)
  const { refs, floatingStyles, context } = useFloating({
    open,
    onOpenChange,
    placement: 'top',
    middleware: [offset(8), flip(), shift({ padding: 12 })],
    whileElementsMounted: autoUpdate,
  })
  const { getReferenceProps, getFloatingProps } = useInteractions([
    useHover(context, { delay: 180 }),
    useFocus(context),
    useDismiss(context),
    useRole(context, { role: 'tooltip' }),
  ])
  return (
    <>
      <span
        className="tip"
        role="img"
        tabIndex={0}
        ref={refs.setReference}
        aria-label={text}
        {...getReferenceProps()}
      >
        {children || <CircleHelp size={14} />}
      </span>
      {open && (
        <FloatingPortal>
          <div className="tooltip" ref={refs.setFloating} style={floatingStyles} {...getFloatingProps()}>
            {text}
          </div>
        </FloatingPortal>
      )}
    </>
  )
}
export function Modal({
  title,
  subtitle,
  children,
  close,
  wide = false,
}: {
  title: string
  subtitle?: string
  children: ReactNode
  close: () => void
  wide?: boolean
}) {
  return (
    <Dialog.Root
      open
      onOpenChange={(o) => {
        if (!o) close()
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content className={'modal' + (wide ? ' wide' : '')} aria-describedby={undefined}>
          <div className="modal-top">
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Close aria-label="关闭" className="icon-btn">
              <X size={19} />
            </Dialog.Close>
          </div>
          {subtitle && <p className="subtitle">{subtitle}</p>}
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
export function DetailDialog({ item, close }: { item: Detail; close: () => void }) {
  return (
    <Modal title={item.title} close={close} wide={!!item.report}>
      <div className="detail-title">
        {item.icon && <ItemIcon name={item.icon} color={item.color} />}
        <span>{item.subtitle}</span>
      </div>
      <dl className="fields">
        {item.fields.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      {item.report && (
        <div className="report">
          {item.report.split(' · ').map((line, i) => (
            <p key={i}>{line}</p>
          ))}
        </div>
      )}
    </Modal>
  )
}
export const More = Dropdown
export function Menu({
  button,
  label,
  children,
  align = 'end',
}: {
  button: ReactNode
  label: string
  children: ReactNode
  align?: 'start' | 'end'
}) {
  return (
    <Dropdown.Root>
      <Dropdown.Trigger aria-label={label} asChild>
        {button}
      </Dropdown.Trigger>
      <Dropdown.Portal>
        <Dropdown.Content className="menu" align={align} sideOffset={6} collisionPadding={12}>
          {children}
        </Dropdown.Content>
      </Dropdown.Portal>
    </Dropdown.Root>
  )
}
export function Select({
  value,
  options,
  action,
  label,
  small = false,
}: {
  value: string
  options: string[]
  action: (v: string) => void
  label: string
  small?: boolean
}) {
  return (
    <Menu
      button={
        <button className={'button select' + (small ? ' small' : '')}>
          {!small && <SlidersHorizontal size={15} />}
          {value}
          <ChevronDown size={14} />
        </button>
      }
      label={label + '，' + value}
    >
      {options.map((o) => (
        <Dropdown.Item key={o} onSelect={() => action(o)}>
          {o}
          {value === o ? <Check size={15} /> : null}
        </Dropdown.Item>
      ))}
    </Menu>
  )
}
export function DateFilter({
  value,
  change,
  days,
}: {
  value: DateSpan
  change: (v: DateSpan) => void
  days: string[]
}) {
  const [open, setOpen] = useState(false)
  const [range, setRange] = useState<DateRange>()
  const restore = () =>
    setRange(
      value.from ? { from: parseDay(value.from), to: value.to ? parseDay(value.to) : undefined } : undefined,
    )
  const set = (v: DateSpan) => {
    change(v)
    setOpen(false)
  }
  const buttonText = value.from
    ? value.to && value.to !== value.from
      ? value.from.slice(5) + ' 至 ' + value.to.slice(5)
      : value.from
    : '全部日期'
  const prior = (n: number) => {
    const d = new Date()
    d.setDate(d.getDate() - n + 1)
    set({ from: dateKey(d), to: dateKey(new Date()) })
  }
  return (
    <Popover.Root
      open={open}
      onOpenChange={(o) => {
        if (o) restore()
        setOpen(o)
      }}
    >
      <Popover.Trigger asChild>
        <button
          className={'button date-btn' + (value.from ? ' on' : '')}
          aria-label={'日期筛选，' + buttonText}
        >
          <CalendarDays size={16} />
          <span>{buttonText}</span>
          <ChevronDown size={14} />
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          className="calendar"
          align="end"
          collisionPadding={8}
          sideOffset={8}
          aria-label="选择记录日期"
        >
          <div className="quickdates">
            <button onClick={() => set({})}>全部</button>
            <button onClick={() => prior(1)}>今天</button>
            <button onClick={() => prior(7)}>近 7 天</button>
            <button onClick={() => prior(30)}>近 30 天</button>
          </div>
          <DayPicker
            mode="range"
            showOutsideDays
            selected={range}
            onSelect={setRange}
            locale={zhCN}
            resetOnSelect
            weekStartsOn={1}
            modifiers={{ activity: days.map(parseDay) }}
            modifiersClassNames={{ activity: 'has-activity' }}
            defaultMonth={range?.from ?? (days[0] ? parseDay(days[0]) : new Date())}
          />
          <div className="cal-foot">
            <span>圆点代表有记录</span>
            <button
              className="primary"
              disabled={!range?.from}
              onClick={() =>
                range?.from && set({ from: dateKey(range.from), to: dateKey(range.to || range.from) })
              }
            >
              应用日期
            </button>
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}
export function Jump({ onClick, label = '查看全部' }: { onClick: () => void; label?: string }) {
  return (
    <button className="link" onClick={onClick}>
      {label}
      <ArrowRight size={14} />
    </button>
  )
}
export function Empty({ children = '当前范围没有记录' }: { children?: ReactNode }) {
  return (
    <div className="empty">
      <Box size={27} strokeWidth={1.5} />
      {children}
    </div>
  )
}
export function useWidth() {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(500)
  useEffect(() => {
    if (!ref.current) return
    const observer = new ResizeObserver(([item]) => setWidth(Math.floor(item.contentRect.width)))
    observer.observe(ref.current)
    return () => observer.disconnect()
  }, [])
  return { ref, width }
}
