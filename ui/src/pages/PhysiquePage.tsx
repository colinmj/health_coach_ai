import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
} from 'recharts'
import { getSyncStatus, getSourceMap, getPhysiqueMeasurements, getBodyComposition, logPhysiqueMeasurement, uploadPhysiquePhoto } from '@/lib/api'
import type { BodyMeasurement, WithingsBodyComposition, PhysiqueUnits } from '@/lib/api'

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const KG_TO_LBS = 2.20462
const CM_TO_IN = 0.393701
const LBS_TO_KG = 0.453592
const IN_TO_CM = 2.54

type FieldGroup = { label: string; fields: Array<{ key: keyof BodyMeasurement; label: string }> }

const FIELD_GROUPS: FieldGroup[] = [
  {
    label: 'Body',
    fields: [
      { key: 'weight_kg', label: 'Weight' },
      { key: 'lean_mass_kg', label: 'Lean Mass' },
      { key: 'fat_percent', label: 'Body Fat %' },
    ],
  },
  {
    label: 'Upper Body',
    fields: [
      { key: 'neck_cm', label: 'Neck' },
      { key: 'shoulder_cm', label: 'Shoulder' },
      { key: 'chest_cm', label: 'Chest' },
      { key: 'left_bicep_cm', label: 'Left Bicep' },
      { key: 'right_bicep_cm', label: 'Right Bicep' },
      { key: 'left_forearm_cm', label: 'Left Forearm' },
      { key: 'right_forearm_cm', label: 'Right Forearm' },
    ],
  },
  {
    label: 'Core',
    fields: [
      { key: 'abdomen_cm', label: 'Abdomen' },
      { key: 'waist_cm', label: 'Waist' },
      { key: 'hips_cm', label: 'Hips' },
    ],
  },
  {
    label: 'Lower Body',
    fields: [
      { key: 'left_thigh_cm', label: 'Left Thigh' },
      { key: 'right_thigh_cm', label: 'Right Thigh' },
      { key: 'left_calf_cm', label: 'Left Calf' },
      { key: 'right_calf_cm', label: 'Right Calf' },
    ],
  },
]

const WEIGHT_KEYS = new Set<keyof BodyMeasurement>(['weight_kg', 'lean_mass_kg'])

const CHART_COLORS = [
  '#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6',
  '#06b6d4', '#f97316', '#84cc16', '#ec4899', '#14b8a6',
]

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function today(): string {
  return new Date().toISOString().slice(0, 10)
}

function addDays(dateStr: string, n: number): string {
  const d = new Date(dateStr + 'T00:00:00')
  d.setDate(d.getDate() + n)
  return d.toISOString().slice(0, 10)
}

function fieldUnit(key: keyof BodyMeasurement, units: PhysiqueUnits): string {
  if (key === 'fat_percent') return '%'
  if (WEIGHT_KEYS.has(key)) return units === 'metric' ? 'kg' : 'lbs'
  return units === 'metric' ? 'cm' : 'in'
}

function fieldLabel(field: { key: keyof BodyMeasurement; label: string }, units: PhysiqueUnits): string {
  return `${field.label} (${fieldUnit(field.key, units)})`
}

function metricToDisplay(key: keyof BodyMeasurement, value: number | null, units: PhysiqueUnits): string {
  if (value == null) return ''
  if (units === 'metric') return String(value)
  if (key === 'fat_percent') return String(value)
  if (WEIGHT_KEYS.has(key)) return (value * KG_TO_LBS).toFixed(1)
  return (value * CM_TO_IN).toFixed(1)
}

function displayToMetric(key: keyof BodyMeasurement, raw: string, units: PhysiqueUnits): number | null {
  const v = parseFloat(raw)
  if (isNaN(v)) return null
  if (units === 'metric') return v
  if (key === 'fat_percent') return v
  if (WEIGHT_KEYS.has(key)) return parseFloat((v * LBS_TO_KG).toFixed(3))
  return parseFloat((v * IN_TO_CM).toFixed(2))
}

function measurementToFormValues(m: BodyMeasurement, units: PhysiqueUnits): Record<string, string> {
  const result: Record<string, string> = {}
  for (const group of FIELD_GROUPS) {
    for (const field of group.fields) {
      const val = m[field.key] as number | null
      if (val != null) result[field.key] = metricToDisplay(field.key, val, units)
    }
  }
  return result
}

function formatDate(dateStr: string): string {
  const [y, m, d] = dateStr.split('-')
  const months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']
  return `${months[parseInt(m) - 1]} ${parseInt(d)}, ${y}`
}

// ---------------------------------------------------------------------------
// Sub-components
// ---------------------------------------------------------------------------

function HevyGate({ status }: { status: 'disconnected' | 'reauth' }) {
  return (
    <div className="rounded-lg border bg-muted/30 px-5 py-6 space-y-2 text-center">
      <p className="text-sm font-medium">
        {status === 'reauth' ? 'Hevy reconnection required' : 'Connect Hevy to track physique'}
      </p>
      <p className="text-xs text-muted-foreground">
        {status === 'reauth'
          ? 'Your Hevy token expired. Reconnect in Settings → Integrations.'
          : 'Go to Settings → Integrations and connect Hevy to log body measurements and photos.'}
      </p>
    </div>
  )
}

function GroupInput({
  group,
  values,
  units,
  onChange,
}: {
  group: FieldGroup
  values: Record<string, string>
  units: PhysiqueUnits
  onChange: (key: string, val: string) => void
}) {
  const [expanded, setExpanded] = useState(true)
  return (
    <div className="space-y-2">
      <button
        type="button"
        onClick={() => setExpanded((e) => !e)}
        className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground hover:text-foreground transition-colors"
      >
        <span className={`inline-block transition-transform ${expanded ? 'rotate-90' : ''}`}>▶</span>
        {group.label}
      </button>
      {expanded && (
        <div className="grid grid-cols-2 gap-x-4 gap-y-2">
          {group.fields.map((f) => (
            <div key={f.key} className="space-y-1">
              <label className="text-xs text-muted-foreground" htmlFor={`field-${f.key}`}>
                {fieldLabel(f, units)}
              </label>
              <input
                id={`field-${f.key}`}
                type="number"
                step="any"
                min="0"
                value={values[f.key] ?? ''}
                onChange={(e) => onChange(f.key, e.target.value)}
                placeholder="—"
                className="w-full rounded-md border bg-background px-2.5 py-1.5 text-sm shadow-sm focus:outline-none focus:ring-2 focus:ring-ring"
              />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

const WITHINGS_BODY_KEYS = ['weight_kg', 'fat_percent', 'muscle_mass_kg'] as const
type WithingsBodyKey = (typeof WITHINGS_BODY_KEYS)[number]

function TrendChart({
  measurements,
  units,
  bodyCompSource,
  bodyComp = [],
}: {
  measurements: BodyMeasurement[]
  units: PhysiqueUnits
  bodyCompSource?: string
  bodyComp?: WithingsBodyComposition[]
}) {
  const useWithings = !!bodyCompSource && bodyComp.length >= 2

  // --- Circumference series (always from Hevy) ---
  const hevyCircumKeys = (['waist_cm', 'hips_cm', 'chest_cm'] as Array<keyof BodyMeasurement>).filter(
    (k) => measurements.filter((m) => m[k] != null).length >= 2,
  )

  // --- Body comp series ---
  const withingsBodyKeys: WithingsBodyKey[] = useWithings
    ? WITHINGS_BODY_KEYS.filter((k) => {
        const src = k === 'fat_percent' ? 'fat_ratio' : k
        return bodyComp.filter((w) => w[src as keyof WithingsBodyComposition] != null).length >= 2
      })
    : []
  const hevyBodyKeys = useWithings
    ? []
    : (['weight_kg', 'lean_mass_kg', 'fat_percent'] as Array<keyof BodyMeasurement>).filter(
        (k) => measurements.filter((m) => m[k] != null).length >= 2,
      )

  const bodyKeys = useWithings ? withingsBodyKeys : hevyBodyKeys
  const circumKeys = hevyCircumKeys

  if (bodyKeys.length === 0 && circumKeys.length === 0) return null

  // --- Build date-merged data array ---
  const dateMap = new Map<string, Record<string, string | number | null>>()

  function ensurePoint(date: string) {
    if (!dateMap.has(date)) dateMap.set(date, { date: date.slice(5) })
    return dateMap.get(date)!
  }

  if (useWithings) {
    // Body comp from Withings
    for (const w of bodyComp) {
      const pt = ensurePoint(w.date)
      pt['weight_kg'] = w.weight_kg == null ? null
        : units === 'metric' ? w.weight_kg : parseFloat((w.weight_kg * KG_TO_LBS).toFixed(1))
      pt['fat_percent'] = w.fat_ratio  // already 0-100
      pt['muscle_mass_kg'] = w.muscle_mass_kg == null ? null
        : units === 'metric' ? w.muscle_mass_kg : parseFloat((w.muscle_mass_kg * KG_TO_LBS).toFixed(1))
    }
  } else {
    // Body comp from Hevy
    for (const m of measurements) {
      const pt = ensurePoint(m.date)
      for (const k of hevyBodyKeys) {
        const v = m[k] as number | null
        if (v == null) { pt[k] = null; continue }
        pt[k] = k === 'fat_percent' ? v
          : WEIGHT_KEYS.has(k) ? (units === 'metric' ? v : parseFloat((v * KG_TO_LBS).toFixed(1)))
          : v
      }
    }
  }

  // Circumferences from Hevy
  for (const m of measurements) {
    const pt = ensurePoint(m.date)
    for (const k of circumKeys) {
      const v = m[k] as number | null
      pt[k] = v == null ? null : (units === 'metric' ? v : parseFloat((v * CM_TO_IN).toFixed(1)))
    }
  }

  const data = Array.from(dateMap.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([, pt]) => pt)

  function seriesLabel(k: string): string {
    const labels: Record<string, string> = {
      weight_kg: `Weight (${units === 'metric' ? 'kg' : 'lbs'})`,
      lean_mass_kg: `Lean Mass (${units === 'metric' ? 'kg' : 'lbs'})`,
      muscle_mass_kg: `Muscle Mass (${units === 'metric' ? 'kg' : 'lbs'})`,
      fat_percent: 'Body Fat %',
      waist_cm: `Waist (${units === 'metric' ? 'cm' : 'in'})`,
      hips_cm: `Hips (${units === 'metric' ? 'cm' : 'in'})`,
      chest_cm: `Chest (${units === 'metric' ? 'cm' : 'in'})`,
    }
    return labels[k] ?? k
  }

  return (
    <div className="space-y-6">
      {bodyKeys.length > 0 && (
        <div>
          <p className="text-xs font-medium text-muted-foreground mb-2">
            Body Composition{bodyCompSource ? ` · via ${bodyCompSource}` : ''}
          </p>
          <ResponsiveContainer width="100%" height={200}>
            <LineChart data={data} margin={{ top: 4, right: 8, left: -16, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
              <XAxis dataKey="date" tick={{ fontSize: 11 }} />
              <YAxis tick={{ fontSize: 11 }} />
              <Tooltip contentStyle={{ fontSize: 12 }} />
              <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 11 }} />
              {bodyKeys.map((k, i) => (
                <Line
                  key={k}
                  type="monotone"
                  dataKey={k}
                  name={seriesLabel(k)}
                  stroke={CHART_COLORS[i % CHART_COLORS.length]}
                  dot={false}
                  strokeWidth={1.5}
                  connectNulls
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
      {circumKeys.length > 0 && (
        <div>
          <p className="text-xs font-medium text-muted-foreground mb-2">Measurements</p>
          <ResponsiveContainer width="100%" height={200}>
            <LineChart data={data} margin={{ top: 4, right: 8, left: -16, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
              <XAxis dataKey="date" tick={{ fontSize: 11 }} />
              <YAxis tick={{ fontSize: 11 }} />
              <Tooltip contentStyle={{ fontSize: 12 }} />
              <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 11 }} />
              {circumKeys.map((k, i) => (
                <Line
                  key={k}
                  type="monotone"
                  dataKey={k}
                  name={seriesLabel(k)}
                  stroke={CHART_COLORS[(bodyKeys.length + i) % CHART_COLORS.length]}
                  dot={false}
                  strokeWidth={1.5}
                  connectNulls
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  )
}

function HistoryTable({
  measurements,
  units,
  bodyCompSource,
  bodyComp = [],
}: {
  measurements: BodyMeasurement[]
  units: PhysiqueUnits
  bodyCompSource?: string
  bodyComp?: WithingsBodyComposition[]
}) {
  const activeBodyComp = bodyCompSource ? bodyComp : []
  if (measurements.length === 0 && activeBodyComp.length === 0) return null

  // Build a date-indexed map of Withings data for quick lookup
  const withingsMap = new Map(activeBodyComp.map((w) => [w.date, w]))

  // All rows: Hevy measurement dates (for circumferences), union with any Withings-only dates
  const hevyDates = new Set(measurements.map((m) => m.date))
  const allDates = Array.from(
    new Set([...measurements.map((m) => m.date), ...activeBodyComp.map((w) => w.date)])
  ).sort().reverse().slice(0, 10)

  function fmtHevy(key: keyof BodyMeasurement, date: string): string {
    const m = measurements.find((x) => x.date === date)
    const v = m ? (m[key] as number | null) : null
    if (v == null) return '—'
    return metricToDisplay(key, v, units) + ' ' + fieldUnit(key, units)
  }

  function fmtWithingsWeight(w: WithingsBodyComposition | undefined): string {
    if (!w?.weight_kg) return '—'
    const v = units === 'metric' ? w.weight_kg : w.weight_kg * KG_TO_LBS
    return parseFloat(v.toFixed(1)) + ' ' + (units === 'metric' ? 'kg' : 'lbs')
  }

  function fmtWithingsFat(w: WithingsBodyComposition | undefined): string {
    if (w?.fat_ratio == null) return '—'
    return parseFloat(w.fat_ratio.toFixed(1)) + ' %'
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs border-collapse">
        <thead>
          <tr className="border-b text-muted-foreground">
            <th className="text-left py-2 pr-4 font-medium">Date</th>
            <th className="text-right py-2 pr-4 font-medium whitespace-nowrap">
              Weight ({units === 'metric' ? 'kg' : 'lbs'})
            </th>
            <th className="text-right py-2 pr-4 font-medium">Fat %</th>
            <th className="text-right py-2 pr-4 font-medium whitespace-nowrap">
              Waist ({units === 'metric' ? 'cm' : 'in'})
            </th>
          </tr>
        </thead>
        <tbody>
          {allDates.map((date) => {
            const w = withingsMap.get(date)
            return (
              <tr key={date} className="border-b hover:bg-muted/30 transition-colors">
                <td className="py-1.5 pr-4 text-muted-foreground">{formatDate(date)}</td>
                {bodyCompSource ? (
                  <>
                    <td className="py-1.5 pr-4 text-right">{fmtWithingsWeight(w)}</td>
                    <td className="py-1.5 pr-4 text-right">{fmtWithingsFat(w)}</td>
                  </>
                ) : (
                  <>
                    <td className="py-1.5 pr-4 text-right">{fmtHevy('weight_kg', date)}</td>
                    <td className="py-1.5 pr-4 text-right">{fmtHevy('fat_percent', date)}</td>
                  </>
                )}
                <td className="py-1.5 pr-4 text-right">
                  {hevyDates.has(date) ? fmtHevy('waist_cm', date) : '—'}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function PhotoTimeline({ measurements }: { measurements: BodyMeasurement[] }) {
  const photos = measurements.filter((m) => m.picture_url)
  const [lightbox, setLightbox] = useState<string | null>(null)
  const [compareA, setCompareA] = useState<BodyMeasurement | null>(null)
  const [compareB, setCompareB] = useState<BodyMeasurement | null>(null)

  if (photos.length === 0) return null

  function handleThumbClick(m: BodyMeasurement) {
    if (!compareA) {
      setCompareA(m)
    } else if (!compareB && m.date !== compareA.date) {
      setCompareB(m)
    } else {
      setCompareA(m)
      setCompareB(null)
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold">Photo Timeline</h2>
        {(compareA || compareB) && (
          <button
            onClick={() => { setCompareA(null); setCompareB(null) }}
            className="text-xs text-muted-foreground hover:text-foreground transition-colors"
          >
            Clear compare
          </button>
        )}
      </div>

      {compareA && compareB ? (
        <div className="grid grid-cols-2 gap-3">
          {[compareA, compareB].map((m) => (
            <div key={m.date} className="rounded-lg border overflow-hidden">
              <img
                src={m.picture_url!}
                alt={formatDate(m.date)}
                className="w-full object-cover aspect-[3/4]"
              />
              <p className="text-xs font-medium text-center py-1.5">{formatDate(m.date)}</p>
            </div>
          ))}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">
          Tap a photo to select for comparison ({compareA ? '1' : '0'}/2 selected)
        </p>
      )}

      <div className="grid grid-cols-3 gap-2">
        {photos.map((m) => {
          const isA = compareA?.date === m.date
          const isB = compareB?.date === m.date
          return (
            <button
              key={m.date}
              onClick={() => handleThumbClick(m)}
              className={`relative rounded-lg border overflow-hidden transition-all focus:outline-none
                ${isA || isB ? 'ring-2 ring-primary' : 'hover:opacity-90'}`}
            >
              <img
                src={m.picture_url!}
                alt={formatDate(m.date)}
                className="w-full object-cover aspect-[3/4]"
                onClick={(e) => {
                  // Single tap = select for compare; double tap = lightbox
                  if (e.detail === 2) {
                    e.stopPropagation()
                    setLightbox(m.picture_url!)
                  }
                }}
              />
              <p className="text-[10px] text-center py-1 text-muted-foreground">
                {m.date.slice(5)}
              </p>
              {(isA || isB) && (
                <div className="absolute top-1 right-1 h-5 w-5 rounded-full bg-primary text-primary-foreground text-[10px] font-bold flex items-center justify-center">
                  {isA ? 'A' : 'B'}
                </div>
              )}
            </button>
          )
        })}
      </div>

      {lightbox && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80"
          onClick={() => setLightbox(null)}
        >
          <img
            src={lightbox}
            alt="Progress photo"
            className="max-h-[90vh] max-w-[90vw] object-contain rounded-lg"
            onClick={(e) => e.stopPropagation()}
          />
          <button
            onClick={() => setLightbox(null)}
            className="absolute top-4 right-4 rounded-full bg-black/50 p-1.5 text-white hover:bg-black/70"
            aria-label="Close"
          >
            ✕
          </button>
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Main page
// ---------------------------------------------------------------------------

export function PhysiquePage() {
  const queryClient = useQueryClient()

  const { data: syncStatus } = useQuery({ queryKey: ['sync-status'], queryFn: getSyncStatus })
  const hevy = syncStatus?.find((s) => s.source === 'hevy')
  const hevyConnected = !!hevy?.authorized && !hevy?.needs_reauth
  const hevyNeedsReauth = !!hevy?.needs_reauth

  const { data: sourceMap } = useQuery({ queryKey: ['source-map'], queryFn: getSourceMap })
  const bodyCompSource: string | undefined = sourceMap?.body_composition

  const [weekStart, setWeekStart] = useState(() => addDays(today(), -6))
  const weekEnd = addDays(weekStart, 6)
  const isCurrentWeek = weekEnd >= today()

  const { data: bodyComp = [], isFetching: bodyCompFetching } = useQuery({
    queryKey: ['body-composition', weekStart, weekEnd],
    queryFn: () => getBodyComposition(weekStart, weekEnd),
    enabled: !!bodyCompSource,
  })

  const { data: measurements = [], isFetching: measurementsFetching } = useQuery({
    queryKey: ['physique-measurements', weekStart, weekEnd],
    queryFn: () => getPhysiqueMeasurements(weekStart, weekEnd),
    enabled: hevyConnected,
  })

  const historyFetching = measurementsFetching || (!!bodyCompSource && bodyCompFetching)

  const [date, setDate] = useState(today)
  const [units, setUnits] = useState<PhysiqueUnits>('metric')
  const [formValues, setFormValues] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saveSuccess, setSaveSuccess] = useState(false)

  const [photoFile, setPhotoFile] = useState<File | null>(null)
  const [photoPreview, setPhotoPreview] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [uploadSuccess, setUploadSuccess] = useState(false)
  const [dragging, setDragging] = useState(false)

  const fileInputRef = useRef<HTMLInputElement>(null)

  // Prefill form when date changes or measurements refresh
  useEffect(() => {
    const existing = measurements.find((m) => m.date === date)
    if (existing) {
      setFormValues(measurementToFormValues(existing, units))
    } else {
      setFormValues({})
    }
  }, [date, measurements]) // intentionally excludes `units` — switching units re-converts via the display helpers

  function handleFieldChange(key: string, val: string) {
    setFormValues((prev) => ({ ...prev, [key]: val }))
    setSaveSuccess(false)
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault()
    setSaving(true)
    setSaveError(null)
    setSaveSuccess(false)
    const payload: Record<string, number | string | null> = { date, units }
    for (const group of FIELD_GROUPS) {
      for (const field of group.fields) {
        const raw = formValues[field.key]
        if (raw && raw.trim() !== '') {
          const metric = displayToMetric(field.key, raw, units)
          if (metric !== null) payload[field.key] = metric
        }
      }
    }
    try {
      await logPhysiqueMeasurement(payload as Parameters<typeof logPhysiqueMeasurement>[0])
      await queryClient.invalidateQueries({ queryKey: ['physique-measurements'] })
      setSaveSuccess(true)
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  function handlePhotoFile(file: File) {
    setPhotoFile(file)
    setUploadError(null)
    setUploadSuccess(false)
    const url = URL.createObjectURL(file)
    setPhotoPreview(url)
  }

  async function handlePhotoUpload() {
    if (!photoFile) return
    setUploading(true)
    setUploadError(null)
    setUploadSuccess(false)
    try {
      await uploadPhysiquePhoto(date, photoFile)
      await queryClient.invalidateQueries({ queryKey: ['physique-measurements'] })
      setUploadSuccess(true)
      setPhotoFile(null)
      if (photoPreview) URL.revokeObjectURL(photoPreview)
      setPhotoPreview(null)
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : 'Upload failed')
    } finally {
      setUploading(false)
    }
  }

  const existingForDate = measurements.find((m) => m.date === date)
  const hasExistingPhoto = !!existingForDate?.picture_url

  return (
    <div className="mx-auto max-w-2xl px-4 py-8 space-y-8">
      {/* Header */}
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Physique</h1>
          <p className="text-sm text-muted-foreground mt-0.5">
            Log body measurements and progress photos via Hevy
          </p>
        </div>
        {hevyConnected && (
          <div className="flex rounded-md border overflow-hidden shrink-0">
            {(['metric', 'imperial'] as PhysiqueUnits[]).map((u) => (
              <button
                key={u}
                onClick={() => setUnits(u)}
                className={`px-3 py-1.5 text-xs font-medium transition-colors
                  ${units === u ? 'bg-muted text-foreground' : 'text-muted-foreground hover:bg-muted/50'}`}
              >
                {u === 'metric' ? 'kg / cm' : 'lbs / in'}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Hevy gate */}
      {!hevyConnected && (
        <HevyGate status={hevyNeedsReauth ? 'reauth' : 'disconnected'} />
      )}

      {hevyConnected && (
        <>
          {/* Log measurements */}
          <section className="space-y-4">
            <h2 className="text-sm font-semibold">Log Measurements</h2>

            <div className="space-y-1.5">
              <label className="text-xs text-muted-foreground" htmlFor="log-date">Date</label>
              <input
                id="log-date"
                type="date"
                value={date}
                max={today()}
                onChange={(e) => setDate(e.target.value)}
                onClick={(e) => (e.currentTarget as HTMLInputElement).showPicker?.()}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm shadow-sm focus:outline-none focus:ring-2 focus:ring-ring cursor-pointer"
              />
              {existingForDate && (
                <p className="text-xs text-muted-foreground">
                  Existing entry for this date — fields pre-filled. Save to update.
                </p>
              )}
              {bodyCompSource && (
                <p className="text-xs text-muted-foreground rounded-md bg-muted/40 px-3 py-2">
                  Body composition (weight &amp; fat %) is sourced from{' '}
                  <span className="font-medium capitalize">{bodyCompSource}</span> and shown in the
                  chart below. Log circumferences here.
                </p>
              )}
            </div>

            <form onSubmit={handleSave} className="space-y-4">
              {FIELD_GROUPS.filter((g) => !(bodyCompSource && g.label === 'Body')).map((group) => (
                <GroupInput
                  key={group.label}
                  group={group}
                  values={formValues}
                  units={units}
                  onChange={handleFieldChange}
                />
              ))}

              {saveError && (
                <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">
                  {saveError}
                </p>
              )}
              {saveSuccess && (
                <p className="text-sm text-green-600 dark:text-green-400">Measurement saved.</p>
              )}

              <button
                type="submit"
                disabled={saving}
                className="w-full rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 transition-colors disabled:opacity-60 disabled:cursor-not-allowed flex items-center justify-center gap-2"
              >
                {saving && (
                  <span className="h-4 w-4 animate-spin rounded-full border-2 border-primary-foreground border-t-transparent" />
                )}
                {saving ? 'Saving…' : 'Save Measurements'}
              </button>
            </form>
          </section>

          {/* Progress photo */}
          <section className="space-y-3">
            <h2 className="text-sm font-semibold">Progress Photo</h2>
            <p className="text-xs text-muted-foreground">
              Photo is linked to the date selected above.
              {hasExistingPhoto && (
                <span className="text-amber-600 dark:text-amber-400">
                  {' '}An existing photo for {formatDate(date)} will be replaced.
                </span>
              )}
            </p>

            {photoPreview && (
              <div className="relative w-32">
                <img
                  src={photoPreview}
                  alt="Preview"
                  className="rounded-lg border object-cover aspect-[3/4] w-full"
                />
                <button
                  onClick={() => { setPhotoFile(null); URL.revokeObjectURL(photoPreview); setPhotoPreview(null) }}
                  className="absolute -top-1.5 -right-1.5 rounded-full bg-muted border w-5 h-5 text-xs flex items-center justify-center hover:bg-muted-foreground/20 transition-colors"
                  aria-label="Remove"
                >
                  ✕
                </button>
              </div>
            )}

            {!photoFile && (
              <div
                onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
                onDragLeave={() => setDragging(false)}
                onDrop={(e) => { e.preventDefault(); setDragging(false); const f = e.dataTransfer.files[0]; if (f) handlePhotoFile(f) }}
                onClick={() => fileInputRef.current?.click()}
                className={`flex flex-col items-center justify-center rounded-lg border-2 border-dashed px-6 py-8 text-center cursor-pointer select-none transition-colors
                  ${dragging ? 'border-primary bg-primary/5' : 'border-muted-foreground/30 hover:border-muted-foreground/60 hover:bg-muted/30'}`}
              >
                <svg className="mb-2 h-7 w-7 text-muted-foreground" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5}
                    d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z" />
                </svg>
                <p className="text-sm font-medium">Drop photo or click to upload</p>
                <p className="mt-1 text-xs text-muted-foreground">JPEG, PNG, or WebP · max 10 MB</p>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  className="hidden"
                  onChange={(e) => { const f = e.target.files?.[0]; if (f) handlePhotoFile(f); e.target.value = '' }}
                />
              </div>
            )}

            {photoFile && (
              <button
                onClick={handlePhotoUpload}
                disabled={uploading}
                className="w-full rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 transition-colors disabled:opacity-60 disabled:cursor-not-allowed flex items-center justify-center gap-2"
              >
                {uploading && (
                  <span className="h-4 w-4 animate-spin rounded-full border-2 border-primary-foreground border-t-transparent" />
                )}
                {uploading ? 'Uploading…' : 'Upload Photo'}
              </button>
            )}

            {uploadError && (
              <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{uploadError}</p>
            )}
            {uploadSuccess && (
              <p className="text-sm text-green-600 dark:text-green-400">Photo uploaded successfully.</p>
            )}
          </section>

          {/* History */}
          <section className="space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-semibold">History</h2>
                {historyFetching && (
                  <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
                )}
              </div>
              <div className="flex items-center gap-2 text-xs">
                <button
                  onClick={() => setWeekStart((s) => addDays(s, -7))}
                  disabled={historyFetching}
                  className="rounded-md border px-2.5 py-1 hover:bg-muted/60 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  ← Prev
                </button>
                <span className="text-muted-foreground whitespace-nowrap">
                  {weekStart.slice(5)} – {weekEnd.slice(5)}
                </span>
                <button
                  onClick={() => setWeekStart((s) => addDays(s, 7))}
                  disabled={isCurrentWeek || historyFetching}
                  className="rounded-md border px-2.5 py-1 hover:bg-muted/60 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  Next →
                </button>
              </div>
            </div>
            <div className={`transition-opacity duration-150 ${historyFetching ? 'opacity-40 pointer-events-none' : 'opacity-100'}`}>
              {measurements.length > 0 || (bodyCompSource && bodyComp.length > 0) ? (
                <>
                  <TrendChart measurements={measurements} units={units} bodyCompSource={bodyCompSource} bodyComp={bodyComp} />
                  <HistoryTable measurements={measurements} units={units} bodyCompSource={bodyCompSource} bodyComp={bodyComp} />
                </>
              ) : historyFetching ? (
                <div className="h-52 rounded-lg bg-muted/30 animate-pulse" />
              ) : (
                <p className="text-xs text-muted-foreground">No data for this week.</p>
              )}
            </div>
          </section>

          {/* Photo timeline */}
          <PhotoTimeline measurements={measurements} />
        </>
      )}
    </div>
  )
}
