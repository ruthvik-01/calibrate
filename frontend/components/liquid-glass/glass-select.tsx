'use client'

// GlassSelect — a select whose list is one body of liquid glass with its trigger: it swells out
// of the whole button, holds on by a neck that thins and snaps, and closes by the same motion
// played backwards (GlassPopup, `glass-popup.tsx`).
//
//   <GlassSelect label="Role" placeholder="Pick a role" options={[{ value: 'admin', label: 'Admin' }]} />
//
// UI SDK owns the behaviour (keyboard, typeahead, focus, the top layer, positioning, ARIA); the
// kit's engine owns the material. Needs @ui-sdk/core and @ui-sdk/react.
// Without WebGL2 it is a plain frosted list.

import { Select, SelectContent, SelectItem, SelectLabel, SelectList, SelectTrigger, SelectValue } from '@ui-sdk/react/select'
import { useRef, useState, type CSSProperties, type ReactNode } from 'react'

import type { GlassTempo } from './engine'
import { GlassPopupAnchor, GlassPopupSurface, useGlassPopup } from './glass-popup'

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
  /** `quick`: it opens in 250 ms and shuts in 200 (Emil Kowalski's timings for a list that opens), the same motion played faster. Default: the page's tempo (`setGlassTempo`), else `default`, the time it was made with. */
  tempo?: GlassTempo
  className?: string
}

export function GlassSelect({ label, showLabel = true, ariaLabel, options, value, defaultValue, onValueChange, placeholder, disabled, name, tempo, className = '' }: GlassSelectProps) {
  const popup = useGlassPopup({ matchWidth: true, tempo })
  const [open, setOpen] = useState(false)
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
        <SelectTrigger
          data-glass-host=""
          aria-label={ariaLabel}
          className="flex min-h-12 w-full cursor-pointer items-center justify-between gap-2 rounded-full border border-black/10 bg-white/60 pr-4 pl-5 text-[15px] font-medium text-neutral-900 outline-none select-none focus-visible:ring-2 focus-visible:ring-[#3291FF] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-40 dark:border-white/15 dark:bg-white/10 dark:text-white data-[glass-tone=dark]:text-white data-[glass-tone=light]:text-neutral-900"
        >
          <GlassPopupAnchor popup={popup} />
          <span className="min-w-0 flex-1 truncate text-left"><SelectValue /></span>
          <svg aria-hidden viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="size-4 shrink-0 opacity-60">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </SelectTrigger>
      </div>
      <SelectContent
        data-glass-popup=""
        data-glass-skip=""
        sideOffset={8}
        onClick={(e) => e.stopPropagation()}
        className="rounded-3xl border border-black/10 bg-white/97 p-1.5 text-[15px] text-neutral-900 shadow-lg backdrop-blur-md outline-none dark:border-white/15 dark:bg-zinc-900/98 dark:text-neutral-100 data-[glass-tone=dark]:text-neutral-100 data-[glass-tone=light]:text-neutral-900"
      >
        <GlassPopupSurface popup={popup} />
        <SelectList className="flex max-h-[min(20rem,50dvh)] flex-col gap-0.5 overflow-y-auto overscroll-contain rounded-xl outline-none">
          {options.map((o, i) => (
            <SelectItem
              key={o.value}
              value={o.value}
              disabled={o.disabled}
              style={{ '--glass-i': i } as CSSProperties}
              onClick={(e) => {
                e.stopPropagation()
                if (!o.disabled) closeFromPick()
              }}
              className="relative flex min-h-9 cursor-pointer items-center rounded-xl px-3 py-2 text-left text-[13.5px] leading-snug font-normal whitespace-normal break-words outline-none select-none data-[disabled]:cursor-not-allowed data-[disabled]:opacity-40 data-[highlighted]:bg-black/8 data-[selected]:bg-black/6 data-[selected]:font-medium dark:data-[highlighted]:bg-white/12 dark:data-[selected]:bg-white/10"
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
