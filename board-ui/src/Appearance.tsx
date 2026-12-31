import { useLayoutEffect, useSyncExternalStore } from 'react'
import { Monitor, Moon, Sun } from 'lucide-react'
import type { Appearance } from './model'

const systemAppearance = window.matchMedia('(prefers-color-scheme: dark)')
const systemLook = () => (systemAppearance.matches ? 'dark' : 'light')
const options = [
  ['light', '浅色', Sun],
  ['dark', '深色', Moon],
  ['system', '跟随系统', Monitor],
] as const

function subscribe(listener: () => void) {
  systemAppearance.addEventListener('change', listener)
  return () => systemAppearance.removeEventListener('change', listener)
}

export function initialAppearance(): Appearance {
  const mode = document.documentElement.dataset.appearance
  return mode === 'light' || mode === 'dark' ? mode : 'system'
}

export function useLook(appearance: Appearance) {
  const system = useSyncExternalStore(subscribe, systemLook)
  const look = appearance === 'system' ? system : appearance
  useLayoutEffect(() => {
    const root = document.documentElement
    root.dataset.appearance = appearance
    root.dataset.look = look
    root.style.colorScheme = look
  }, [appearance, look])
  return look
}

export function AppearanceSwitch({
  value,
  onChange,
  label,
}: {
  value: Appearance
  onChange: (mode: Appearance) => void
  label: string
}) {
  return (
    <div className="appearance-switch" role="group" aria-label={label}>
      {options.map(([mode, text, Icon]) => (
        <button
          key={mode}
          type="button"
          data-mode={mode}
          aria-label={text}
          title={text}
          aria-pressed={value === mode}
          onClick={() => onChange(mode)}
        >
          <Icon size={16} aria-hidden="true" />
          <span>{text}</span>
        </button>
      ))}
    </div>
  )
}
