'use client'

// GlassSelect — clean frosted-glass select built on @ui-sdk/react/select.
// Uses pure CSS backdrop-filter instead of the WebGL2 metaball popup canvas so
// triggers and multi-line options never suffer from double borders, clipped
// necks, or rim artifacts across desktop or mobile GPUs.

import { Select, SelectContent, SelectItem, SelectLabel, SelectList, SelectTrigger, SelectValue } from '@ui-sdk/react/select'
import { useRef, useState, type ReactNode } from 'react'

import type { GlassTempo } from './engine'

export type GlassSelectOption = { value: string; label: ReactNode; disabled?: boolean }

export type GlassSelectProps = {
  label: ReactNode
  showLabel?: boolean
  ariaLabel?: string
  options: GlassSelectOption[]
  value?: string | null
  defaultValue?: string | null
  onValueChange?: (value: string | null) => void
  placeholder?: string
  disabled?: boolean
  name?: string
  /** Kept for API compatibility; pure CSS dropdown uses a crisp 150ms transition. */
  tempo?: GlassTempo
  className?: string
}

export function GlassSelect({ label, showLabel = true, ariaLabel, options, value, defaultValue, onValueChange, placeholder, disabled, name, className = '' }: GlassSelectProps) {
  const [open, setOpen] = useState(false)
  const [menuWidth, setMenuWidth] = useState<number | undefined>(undefined)
  const triggerWrapRef = useRef<HTMLDivElement | null>(null)
  const justPickedRef = useRef(0)
  const controlled = value !== undefined ? { value } : {}
  const initial = defaultValue !== undefined ? { defaultValue } : {}

  const closeFromPick = () => {
    justPickedRef.current = Date.now()
    setOpen(false)
  }

  return (
    <Select
      {...controlled}
      {...initial}
      open={open}
      onOpenChange={(next: boolean) => {
        if (next && Date.now() - justPickedRef.current < 240) return
        if (next && triggerWrapRef.current) {
          setMenuWidth(triggerWrapRef.current.offsetWidth || undefined)
        }
        setOpen(next)
      }}
      onValueChange={(next: unknown) => {
        closeFromPick()
        onValueChange?.((next as string | null) ?? null)
      }}
      placeholder={placeholder}
      disabled={disabled}
      name={name}
    >
      <div className={`flex w-64 flex-col gap-2 ${className}`}>
        {showLabel && <SelectLabel className="text-sm font-medium text-neutral-900 dark:text-white">{label}</SelectLabel>}
        <div ref={triggerWrapRef} className="w-full">
          <SelectTrigger
            aria-label={ariaLabel}
            className="flex min-h-12 w-full cursor-pointer items-center justify-between gap-2 rounded-full border border-black/12 bg-white/75 pr-4 pl-5 text-[15px] font-medium text-neutral-900 shadow-xs backdrop-blur-md transition-colors outline-none select-none hover:bg-white/90 focus-visible:ring-2 focus-visible:ring-[#3291FF] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-40 dark:border-white/15 dark:bg-white/10 dark:text-white dark:hover:bg-white/15"
          >
            <span className="min-w-0 flex-1 truncate text-left"><SelectValue /></span>
            <svg aria-hidden viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={`size-4 shrink-0 opacity-60 transition-transform duration-150 ${open ? 'rotate-180' : ''}`}>
              <path d="m6 9 6 6 6-6" />
            </svg>
          </SelectTrigger>
        </div>
      </div>
      <SelectContent
        sideOffset={6}
        style={menuWidth ? { minWidth: menuWidth, width: menuWidth } : undefined}
        onClick={(e) => e.stopPropagation()}
        className="z-50 rounded-2xl border border-black/12 bg-white/96 p-1.5 text-[15px] text-neutral-900 shadow-xl backdrop-blur-xl outline-none dark:border-white/15 dark:bg-zinc-900/96 dark:text-neutral-100 dark:shadow-[0_16px_40px_rgba(0,0,0,0.6)]"
      >
        <SelectList className="flex max-h-[min(20rem,50dvh)] flex-col gap-0.5 overflow-y-auto overscroll-contain rounded-xl outline-none">
          {options.map((o) => (
            <SelectItem
              key={o.value}
              value={o.value}
              disabled={o.disabled}
              onClick={(e) => {
                e.stopPropagation()
                if (!o.disabled) closeFromPick()
              }}
              className="relative flex min-h-9 cursor-pointer items-center rounded-xl px-3 py-2 text-left text-[13.5px] leading-snug font-normal whitespace-normal break-words transition-colors outline-none select-none data-[disabled]:cursor-not-allowed data-[disabled]:opacity-40 data-[highlighted]:bg-black/8 data-[selected]:bg-black/6 data-[selected]:font-medium dark:data-[highlighted]:bg-white/12 dark:data-[selected]:bg-white/10"
            >
              {o.label}
            </SelectItem>
          ))}
        </SelectList>
      </SelectContent>
    </Select>
  )
}

export default GlassSelect
