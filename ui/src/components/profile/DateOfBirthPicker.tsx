import { useEffect, useRef, useState } from 'react'
import { cn } from '@/lib/utils'

// ---------------------------------------------------------------------------
// DateOfBirthPicker — 3-column select (Month / Day / Year)
//
// Replaces the previous Popover + Calendar (react-day-picker captionLayout="dropdown")
// which was cramped because four interactive elements (prev arrow, month select,
// year select, next arrow) all competed for the same narrow caption row.
//
// Uses the same native-select styling as the other profile fields (sex, units)
// and is unambiguous for a DOB that can span ~100 years.
// Output is always a YYYY-MM-DD string ('' until month, day and year are all set).
// Shared by OnboardingPage and SettingsPage.
// ---------------------------------------------------------------------------

const MONTHS = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
]

const CURRENT_YEAR = new Date().getFullYear()
// Reasonable DOB range: 1920 to last year (can't be born in the future)
const YEARS: number[] = Array.from({ length: CURRENT_YEAR - 1920 }, (_, i) => CURRENT_YEAR - 1 - i)

function daysInMonth(month: number, year: number): number {
  // month is 1-based here; Date month arg is 0-based, day 0 = last day of prev month
  return new Date(year, month, 0).getDate()
}

function parse(value: string): { month: string; day: string; year: string } {
  const parts = value.match(/^(\d{4})-(\d{2})-(\d{2})$/)
  return parts
    ? { year: parts[1], month: String(parseInt(parts[2], 10)), day: String(parseInt(parts[3], 10)) }
    : { year: '', month: '', day: '' }
}

interface DateOfBirthPickerProps {
  value: string
  onChange: (value: string) => void
  /** Applied to the month select so a <Label htmlFor> can target the picker */
  id?: string
}

export function DateOfBirthPicker({ value, onChange, id }: DateOfBirthPickerProps) {
  const [month, setMonth] = useState<string>(() => parse(value).month)
  const [day,   setDay]   = useState<string>(() => parse(value).day)
  const [year,  setYear]  = useState<string>(() => parse(value).year)

  // Re-sync if the value changes from outside (e.g. profile loads after mount), but not
  // when it's the echo of our own emit — partial selections emit '' and must survive.
  const lastEmitted = useRef<string | null>(null)
  useEffect(() => {
    if (value === lastEmitted.current) return
    const next = parse(value)
    setMonth(next.month)
    setDay(next.day)
    setYear(next.year)
  }, [value])

  // Clamp day if the selected month/year has fewer days (e.g. Feb 31 → 28/29)
  const maxDay = month && year ? daysInMonth(parseInt(month, 10), parseInt(year, 10)) : 31
  const days: number[] = Array.from({ length: maxDay }, (_, i) => i + 1)

  function emit(m: string, d: string, y: string) {
    const next = m && d && y ? `${y}-${m.padStart(2, '0')}-${d.padStart(2, '0')}` : ''
    lastEmitted.current = next
    onChange(next)
  }

  function clampDay(m: string, y: string): string {
    const newMax = m && y ? daysInMonth(parseInt(m, 10), parseInt(y, 10)) : 31
    const clamped = day && parseInt(day, 10) > newMax ? String(newMax) : day
    if (clamped !== day) setDay(clamped)
    return clamped
  }

  function handleMonthChange(m: string) {
    setMonth(m)
    emit(m, clampDay(m, year), year)
  }

  function handleDayChange(d: string) {
    setDay(d)
    emit(month, d, year)
  }

  function handleYearChange(y: string) {
    setYear(y)
    // Re-clamp day for Feb in leap/non-leap years
    emit(month, clampDay(month, y), y)
  }

  const selectClass = 'rounded-md border border-input bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring'

  return (
    <div className="flex gap-2">
      {/* Month — widest label, flex-2 so it doesn't shrink awkwardly */}
      <select
        id={id}
        aria-label="Month"
        value={month}
        onChange={(e) => handleMonthChange(e.target.value)}
        className={cn(selectClass, 'flex-[2]', !month && 'text-muted-foreground')}
      >
        <option value="" disabled>Month</option>
        {MONTHS.map((name, i) => (
          <option key={name} value={String(i + 1)}>{name}</option>
        ))}
      </select>

      {/* Day */}
      <select
        aria-label="Day"
        value={day}
        onChange={(e) => handleDayChange(e.target.value)}
        className={cn(selectClass, 'flex-1', !day && 'text-muted-foreground')}
      >
        <option value="" disabled>Day</option>
        {days.map((d) => (
          <option key={d} value={String(d)}>{d}</option>
        ))}
      </select>

      {/* Year */}
      <select
        aria-label="Year"
        value={year}
        onChange={(e) => handleYearChange(e.target.value)}
        className={cn(selectClass, 'flex-[1.5]', !year && 'text-muted-foreground')}
      >
        <option value="" disabled>Year</option>
        {YEARS.map((y) => (
          <option key={y} value={String(y)}>{y}</option>
        ))}
      </select>
    </div>
  )
}
