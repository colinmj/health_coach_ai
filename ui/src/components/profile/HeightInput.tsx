import { useEffect, useRef, useState } from 'react'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { cmToFtIn, ftInToCm } from '@/lib/units'

interface HeightInputProps {
  id: string
  /** Height in cm as a string ('' = not set). This is the only value stored. */
  valueCm: string
  /** 'metric' | 'imperial' — controls the input format only */
  units: string
  /** Called with the new height in cm ('' when cleared) */
  onChange: (cm: string) => void
}

function toDraft(valueCm: string): { ft: string; in: string } {
  const cm = Number(valueCm)
  if (valueCm === '' || !Number.isFinite(cm) || cm <= 0) return { ft: '', in: '' }
  const { ft, in: inches } = cmToFtIn(cm)
  return { ft: String(ft), in: String(inches) }
}

/** Height field that stores cm but lets imperial users enter feet + inches. */
export function HeightInput({ id, valueCm, units, onChange }: HeightInputProps) {
  const imperial = units === 'imperial'

  // ft/in drafts live locally so partial typing isn't overwritten by a cm round-trip.
  const [draft, setDraft] = useState(() => toDraft(valueCm))
  const lastEmitted = useRef<string | null>(null)

  // Re-sync when the value changes from outside (profile load, units switch),
  // but not when it's echoing what this component just emitted.
  useEffect(() => {
    if (valueCm !== lastEmitted.current) setDraft(toDraft(valueCm))
  }, [valueCm, units])

  function updateImperial(next: { ft: string; in: string }) {
    setDraft(next)
    const cm =
      next.ft === '' && next.in === ''
        ? ''
        : String(ftInToCm(Number(next.ft || 0), Number(next.in || 0)))
    lastEmitted.current = cm
    onChange(cm)
  }

  if (!imperial) {
    return (
      <div className="space-y-1.5">
        <Label htmlFor={id}>Height (cm)</Label>
        <Input
          id={id}
          type="number"
          min={0}
          step="any"
          value={valueCm}
          onChange={(e) => onChange(e.target.value)}
          placeholder="e.g. 178"
        />
      </div>
    )
  }

  return (
    <fieldset className="space-y-1.5">
      <legend className="text-sm font-medium leading-none mb-1.5">Height (ft, in)</legend>
      <div className="flex items-center gap-2">
        <Input
          id={id}
          type="number"
          min={0}
          max={8}
          step={1}
          aria-label="Feet"
          value={draft.ft}
          onChange={(e) => updateImperial({ ...draft, ft: e.target.value })}
          placeholder="5"
          className="w-20"
        />
        <span className="text-sm text-muted-foreground">ft</span>
        <Input
          type="number"
          min={0}
          max={11}
          step={1}
          aria-label="Inches"
          value={draft.in}
          onChange={(e) => updateImperial({ ...draft, in: e.target.value })}
          placeholder="10"
          className="w-20"
        />
        <span className="text-sm text-muted-foreground">in</span>
      </div>
    </fieldset>
  )
}
