import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { getAvailableIntegrations, createIntegrations, saveDataImports, getProfile, updateProfile, startOAuth } from '@/lib/api'
import { useAuthStore } from '@/stores/authStore'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { HeightInput } from '@/components/profile/HeightInput'
import { DateOfBirthPicker } from '@/components/profile/DateOfBirthPicker'
import { cn } from '@/lib/utils'
import { RefreshCw, Upload } from 'lucide-react'

interface Integration {
  source: string
  data_types: string[]
  auth_type: 'oauth' | 'api_key' | 'upload'
  label: string
  description: string
  env_key: string | null
}

const SETUP_NOTES: Record<string, { text: string; inputLabel?: string; inputPlaceholder?: string; oauthProvider?: string }> = {
  hevy: {
    text: 'Connect your Hevy account to sync workouts automatically.',
    oauthProvider: 'hevy',
    // DEV-only API key fallback is rendered separately via import.meta.env.DEV
  },
  // DISABLED: oura — uncomment to re-enable
  // oura: {
  //   text: 'Once setup is complete, connect your Oura account from the sidebar.',
  //   oauthProvider: 'oura',
  // },
  // DISABLED: strong — uncomment to re-enable
  // strong: {
  //   text: 'Export your workout history from the Strong app as a CSV and upload via the sidebar.',
  // },
  whoop: {
    text: 'Once setup is complete, connect your Whoop account from the sidebar.',
  },
  withings: {
    text: 'Once setup is complete, connect your Withings account from the sidebar.',
  },
  cronometer: {
    text: 'Upload a Daily Summary or Servings CSV from Cronometer via the sidebar.',
  },
}

const DATA_TYPE_LABELS: Record<string, string> = {
  sleep:             'Sleep',
  hrv_recovery:      'HRV & Recovery',
  strength_workouts: 'Strength Training',
  activities:        'Activities',
  body_composition:  'Body Composition',
  nutrition:         'Nutrition',
}

interface ProfileFormState {
  name: string
  date_of_birth: string
  sex: string
  height_cm: string
  units: string
}

export function OnboardingPage() {
  const navigate = useNavigate()
  const completeOnboarding = useAuthStore((s) => s.completeOnboarding)
  const onboardingComplete = useAuthStore((s) => s.onboardingComplete)

  const [step, setStep] = useState<1 | 2 | 3>(1)
  const [integrations, setIntegrations] = useState<Integration[]>([])
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [credentials, setCredentials] = useState<Record<string, string>>({})
  const [dataAssignments, setDataAssignments] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [profile, setProfile] = useState<ProfileFormState>({
    name: '',
    date_of_birth: '',
    sex: '',
    height_cm: '',
    units: 'metric',
  })

  useEffect(() => {
    if (onboardingComplete) {
      navigate('/', { replace: true })
      return
    }
    Promise.all([
      getAvailableIntegrations(),
      getProfile(),
    ])
      .then(([integrationsData, profileData]) => {
        setIntegrations(integrationsData as Integration[])
        setProfile({
          name: String(profileData.name ?? ''),
          date_of_birth: String(profileData.date_of_birth ?? ''),
          sex: String(profileData.sex ?? ''),
          height_cm: profileData.height_cm != null ? String(profileData.height_cm) : '',
          units: String(profileData.units ?? 'metric'),
        })
      })
      .catch(() => setError('Failed to load data'))
      .finally(() => setLoading(false))
  }, [onboardingComplete, navigate])

  useEffect(() => {
    if (step !== 3) return
    // Build map of data_type -> [sources that cover it and are selected]
    const typeToSources: Record<string, string[]> = {}
    for (const i of integrations.filter(i => selected.has(i.source))) {
      for (const dt of i.data_types) {
        if (!typeToSources[dt]) typeToSources[dt] = []
        typeToSources[dt].push(i.source)
      }
    }
    // Auto-assign data types with exactly one source
    const auto: Record<string, string> = {}
    for (const [dt, sources] of Object.entries(typeToSources)) {
      if (sources.length === 1) auto[dt] = sources[0]
    }
    setDataAssignments(prev => ({ ...auto, ...prev }))
  }, [step, integrations, selected])

  async function handleProfileNext() {
    const payload: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(profile)) {
      if (v !== '') payload[k] = v
    }
    if (Object.keys(payload).length > 0) {
      try {
        await updateProfile(payload)
      } catch {
        // Non-fatal — profile save failure shouldn't block onboarding progress
      }
    }
    setStep(2)
  }

  function toggleSource(source: string) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(source)) next.delete(source)
      else next.add(source)
      return next
    })
  }

  async function handleFinish() {
    setSubmitting(true)
    setError(null)
    try {
      await createIntegrations(Array.from(selected), credentials)
      await saveDataImports(dataAssignments)
      completeOnboarding()
      navigate('/')
    } catch {
      setError('Something went wrong. Please try again.')
      setSubmitting(false)
    }
  }

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <RefreshCw className="h-5 w-5 animate-spin text-muted-foreground" />
      </div>
    )
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="w-full max-w-lg space-y-8">

        {/* Step indicator */}
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span className={cn('font-medium', step === 1 && 'text-foreground')}>1. Your profile</span>
          <span>→</span>
          <span className={cn('font-medium', step === 2 && 'text-foreground')}>2. Choose integrations</span>
          <span>→</span>
          <span className={cn('font-medium', step === 3 && 'text-foreground')}>3. Setup notes</span>
        </div>

        {step === 1 && (
          <div className="space-y-6">
            <div>
              <h1 className="text-2xl font-semibold tracking-tight">Your profile</h1>
              <p className="mt-1 text-sm text-muted-foreground">
                Tell us a bit about yourself so the agent can give you personalised insights.
              </p>
            </div>

            <div className="space-y-4">
              <div className="space-y-1.5">
                <Label htmlFor="profile-name">Name</Label>
                <Input
                  id="profile-name"
                  value={profile.name}
                  onChange={(e) => setProfile((prev) => ({ ...prev, name: e.target.value }))}
                  placeholder="Your name"
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="profile-dob">Date of birth</Label>
                <DateOfBirthPicker
                  id="profile-dob"
                  value={profile.date_of_birth}
                  onChange={(v) => setProfile((prev) => ({ ...prev, date_of_birth: v }))}
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="profile-sex">Sex</Label>
                <select
                  id="profile-sex"
                  value={profile.sex}
                  onChange={(e) => setProfile((prev) => ({ ...prev, sex: e.target.value }))}
                  className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                >
                  <option value="">Not specified</option>
                  <option value="male">Male</option>
                  <option value="female">Female</option>
                  <option value="other">Other</option>
                </select>
              </div>

              <HeightInput
                id="profile-height"
                valueCm={profile.height_cm}
                units={profile.units}
                onChange={(cm) => setProfile((prev) => ({ ...prev, height_cm: cm }))}
              />

              <div className="space-y-1.5">
                <Label htmlFor="profile-units">Units</Label>
                <select
                  id="profile-units"
                  value={profile.units}
                  onChange={(e) => setProfile((prev) => ({ ...prev, units: e.target.value }))}
                  className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                >
                  <option value="metric">Metric (kg, cm)</option>
                  <option value="imperial">Imperial (lbs, ft)</option>
                </select>
              </div>
            </div>

            {error && <p className="text-sm text-destructive">{error}</p>}

            <div className="flex justify-end">
              <Button onClick={handleProfileNext}>Next</Button>
            </div>
          </div>
        )}

        {step === 2 && (
          <div className="space-y-6">
            <div>
              <h1 className="text-2xl font-semibold tracking-tight">Connect your data</h1>
              <p className="mt-1 text-sm text-muted-foreground">
                Choose which integrations to enable. You can change these later in Settings.
              </p>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {integrations.map((i) => {
                const isSelected = selected.has(i.source)
                return (
                  <button
                    key={i.source}
                    onClick={() => toggleSource(i.source)}
                    className={cn(
                      'rounded-lg border p-4 text-left transition-colors',
                      isSelected
                        ? 'border-primary bg-primary/5'
                        : 'border-border hover:border-muted-foreground/50',
                    )}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="font-medium text-sm">{i.label}</p>
                        <p className="mt-0.5 text-xs text-muted-foreground">
                          {i.data_types.map(dt => DATA_TYPE_LABELS[dt] ?? dt).join(', ')}
                        </p>
                      </div>
                      <span className={cn(
                        'shrink-0 rounded-full px-2 py-0.5 text-xs font-medium',
                        i.auth_type === 'upload'
                          ? 'bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-400'
                          : 'bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400',
                      )}>
                        {i.auth_type === 'upload'
                          ? <><Upload className="inline h-3 w-3 mr-0.5" />Upload</>
                          : i.auth_type === 'oauth'
                            ? 'OAuth'
                            : 'API Key'
                        }
                      </span>
                    </div>
                    <p className="mt-2 text-xs text-muted-foreground">{i.description}</p>
                  </button>
                )
              })}
            </div>

            {error && <p className="text-sm text-destructive">{error}</p>}

            <div className="flex items-center justify-between">
              <Button variant="ghost" onClick={() => setStep(1)}>Back</Button>
              <div className="flex items-center gap-3">
                <button
                  onClick={handleFinish}
                  className="text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground"
                  disabled={submitting}
                >
                  Skip for now
                </button>
                <Button onClick={() => selected.size > 0 ? setStep(3) : handleFinish()} disabled={submitting}>
                  {selected.size > 0 ? 'Next' : 'Continue without integrations'}
                </Button>
              </div>
            </div>
          </div>
        )}

        {step === 3 && (
          <div className="space-y-6">
            <div>
              <h1 className="text-2xl font-semibold tracking-tight">Setup notes</h1>
              <p className="mt-1 text-sm text-muted-foreground">
                Here's how to connect each integration you selected.
              </p>
            </div>

            <div className="space-y-3">
              {integrations
                .filter((i) => selected.has(i.source))
                .map((i) => {
                  const note = SETUP_NOTES[i.source]
                  return (
                    <div key={i.source} className="rounded-lg border border-border p-4 space-y-3">
                      <div>
                        <p className="font-medium text-sm">{i.label}</p>
                        <p className="mt-0.5 text-xs text-muted-foreground">{note?.text ?? 'Follow the setup guide.'}</p>
                      </div>
                      {note?.oauthProvider && (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => startOAuth(note.oauthProvider!)}
                        >
                          Connect {i.label}
                        </Button>
                      )}
                      {note?.inputLabel && (
                        <div className="space-y-1.5">
                          <Label htmlFor={`cred-${i.source}`} className="text-xs">{note.inputLabel}</Label>
                          <Input
                            id={`cred-${i.source}`}
                            type="password"
                            placeholder={note.inputPlaceholder}
                            value={credentials[i.source] ?? ''}
                            onChange={(e) => setCredentials((prev) => ({ ...prev, [i.source]: e.target.value }))}
                          />
                        </div>
                      )}
                      {import.meta.env.DEV && i.source === 'hevy' && note?.oauthProvider && (
                        <div className="space-y-1.5">
                          <Label htmlFor={`cred-${i.source}`} className="text-xs text-muted-foreground">
                            Hevy API Key (dev only)
                          </Label>
                          <Input
                            id={`cred-${i.source}`}
                            type="password"
                            placeholder="Paste your Hevy API key…"
                            value={credentials[i.source] ?? ''}
                            onChange={(e) => setCredentials((prev) => ({ ...prev, [i.source]: e.target.value }))}
                          />
                        </div>
                      )}
                    </div>
                  )
                })}
            </div>

            {(() => {
              const typeToSources: Record<string, string[]> = {}
              for (const i of integrations.filter(i => selected.has(i.source))) {
                for (const dt of i.data_types) {
                  if (!typeToSources[dt]) typeToSources[dt] = []
                  typeToSources[dt].push(i.source)
                }
              }
              const conflicts = Object.entries(typeToSources).filter(([, sources]) => sources.length > 1)
              if (conflicts.length === 0) return null
              return (
                <div className="space-y-3">
                  <div>
                    <p className="font-medium text-sm">Data routing</p>
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      Multiple sources cover the same data type. Choose which one to use.
                    </p>
                  </div>
                  <div className="rounded-lg border border-border p-4 space-y-3">
                    {conflicts.map(([dt, sources]) => (
                      <div key={dt} className="flex items-center justify-between gap-4">
                        <Label className="text-xs">{DATA_TYPE_LABELS[dt] ?? dt}</Label>
                        <select
                          className="text-xs rounded border border-input bg-transparent px-2 py-1"
                          value={dataAssignments[dt] ?? sources[0]}
                          onChange={e => setDataAssignments(prev => ({ ...prev, [dt]: e.target.value }))}
                        >
                          {sources.map(s => (
                            <option key={s} value={s}>{s.charAt(0).toUpperCase() + s.slice(1)}</option>
                          ))}
                        </select>
                      </div>
                    ))}
                  </div>
                </div>
              )
            })()}

            {error && <p className="text-sm text-destructive">{error}</p>}

            <div className="flex items-center justify-between">
              <Button variant="ghost" onClick={() => setStep(2)}>Back</Button>
              <Button onClick={handleFinish} disabled={submitting}>
                {submitting ? 'Saving…' : 'Go to Chat'}
              </Button>
            </div>
          </div>
        )}

      </div>
    </div>
  )
}
