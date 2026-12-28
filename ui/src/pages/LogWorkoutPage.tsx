import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { CalendarDays, Trash2 } from "lucide-react";
import { Calendar } from "@/components/ui/calendar";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { getProfile, getSyncStatus, parseHevyWorkout, saveHevyWorkout } from "@/lib/api";
import { HevyExercisePicker } from "@/components/training/HevyExercisePicker";
import type {
  HevyExerciseTemplate,
  ParsedWorkoutSet,
  ParsedWorkoutExercise,
  ParsedWorkout,
  WeightUnit,
} from "@/types";

// ─── Unit helpers ────────────────────────────────────────────────────────────
// Weights are always held as weight_kg (full precision) in state; the per-exercise
// unit only controls how they're displayed and how typed values are interpreted.

const LB_TO_KG = 0.45359237;

function kgToDisplay(kg: number | null, unit: WeightUnit): number | "" {
  if (kg == null) return "";
  const value = unit === "lbs" ? kg / LB_TO_KG : kg;
  // Round for display only; 2dp preserves anything a user would realistically type
  return Math.round(value * 100) / 100;
}

function displayToKg(raw: string, unit: WeightUnit): number | null {
  if (raw === "") return null;
  const value = Number(raw);
  if (Number.isNaN(value)) return null;
  return unit === "lbs" ? value * LB_TO_KG : value;
}

// ─── Date helpers ────────────────────────────────────────────────────────────
// workout.date is a calendar date ("YYYY-MM-DD"). Convert via local date parts:
// new Date("2026-12-22") would parse as UTC midnight and show the previous day in the Americas.

function todayIso(): string {
  return toIsoDate(new Date());
}

function toIsoDate(d: Date): string {
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${mm}-${dd}`;
}

function fromIsoDate(iso: string | null | undefined): Date {
  const m = iso?.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : new Date();
}

/** Title used when the parsed workout has none; follows the workout date until edited. */
function defaultTitle(date: string | null | undefined): string {
  return `WOD-${fromIsoDate(date).toLocaleDateString()}`;
}

function WorkoutDatePicker({ value, onChange }: { value: string; onChange: (iso: string) => void }) {
  const [open, setOpen] = useState(false);
  const selected = fromIsoDate(value);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        aria-label="Workout date"
        className="flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
      >
        <CalendarDays size={14} className="shrink-0" />
        {selected.toLocaleDateString(undefined, {
          weekday: "short",
          month: "short",
          day: "numeric",
          year: "numeric",
        })}
      </PopoverTrigger>
      <PopoverContent className="w-auto p-0">
        <Calendar
          mode="single"
          selected={selected}
          defaultMonth={selected}
          // Hevy logs completed workouts, so future dates aren't selectable
          disabled={{ after: new Date() }}
          endMonth={new Date()}
          onSelect={(d) => {
            if (d) {
              onChange(toIsoDate(d));
              setOpen(false);
            }
          }}
        />
      </PopoverContent>
    </Popover>
  );
}

function UnitToggle({
  unit,
  onChange,
}: {
  unit: WeightUnit;
  onChange: (u: WeightUnit) => void;
}) {
  return (
    <div
      className="flex items-center rounded border p-0.5 shrink-0"
      role="group"
      aria-label="Weight unit"
    >
      {(["kg", "lbs"] as const).map((u) => (
        <button
          key={u}
          type="button"
          onClick={() => onChange(u)}
          aria-pressed={unit === u}
          className={`rounded px-1.5 py-0.5 text-xs transition-colors ${
            unit === u
              ? "bg-muted text-foreground font-medium"
              : "text-muted-foreground hover:text-foreground"
          }`}
        >
          {u}
        </button>
      ))}
    </div>
  );
}

// ─── Sub-components ──────────────────────────────────────────────────────────

function EditableWorkoutCard({
  initialParsed,
  defaultUnit,
  saving,
  saved,
  onSave,
  onClear,
}: {
  initialParsed: ParsedWorkout;
  defaultUnit: WeightUnit;
  saving: boolean;
  saved: boolean;
  onSave: (parsed: ParsedWorkout) => void;
  onClear: () => void;
}) {
  const [workout, setWorkout] = useState<ParsedWorkout>(() => ({
    ...initialParsed,
    // Seed the default into state (not just the input's display) so it's what gets saved
    date: initialParsed.date || todayIso(),
    title: initialParsed.title?.trim()
      ? initialParsed.title
      : defaultTitle(initialParsed.date || todayIso()),
    exercises: initialParsed.exercises.map((ex) => ({
      ...ex,
      weight_unit: ex.weight_unit ?? defaultUnit,
      sets: ex.sets.map((s) => ({ ...s })),
    })),
  }));

  function updateExerciseUnit(exIdx: number, weight_unit: WeightUnit) {
    setWorkout((w) => ({
      ...w,
      exercises: w.exercises.map((ex, i) =>
        i === exIdx ? { ...ex, weight_unit } : ex,
      ),
    }));
  }

  function updateTitle(title: string) {
    setWorkout((w) => ({ ...w, title }));
  }

  function updateDate(date: string) {
    setWorkout((w) => ({
      ...w,
      date,
      title: w.title === defaultTitle(w.date) ? defaultTitle(date) : w.title,
    }));
  }

  function updateExerciseName(exIdx: number, name: string) {
    setWorkout((w) => ({
      ...w,
      exercises: w.exercises.map((ex, i) =>
        i === exIdx ? { ...ex, name } : ex,
      ),
    }));
  }

  function selectTemplate(exIdx: number, t: HevyExerciseTemplate) {
    setWorkout((w) => ({
      ...w,
      exercises: w.exercises.map((ex, i) =>
        i === exIdx
          ? {
              ...ex,
              name: ex.name.trim() ? ex.name : t.title,
              matched_template_id: t.template_id,
              matched_title: t.title,
              match_score: 1, // user-confirmed
            }
          : ex,
      ),
    }));
  }

  const unmatchedCount = workout.exercises.filter(
    (ex) => !ex.matched_template_id,
  ).length;

  function removeExercise(exIdx: number) {
    setWorkout((w) => ({
      ...w,
      exercises: w.exercises.filter((_, i) => i !== exIdx),
    }));
  }

  function addExercise() {
    const newEx: ParsedWorkoutExercise = {
      name: "",
      weight_unit: defaultUnit,
      sets: [
        {
          set_index: 0,
          set_type: "normal",
          weight_kg: null,
          reps: null,
          rpe: null,
        },
      ],
    };
    setWorkout((w) => ({ ...w, exercises: [...w.exercises, newEx] }));
  }

  function updateSet(
    exIdx: number,
    setIdx: number,
    field: "weight_kg" | "reps" | "rpe",
    raw: string,
  ) {
    setWorkout((w) => ({
      ...w,
      exercises: w.exercises.map((ex, i) => {
        if (i !== exIdx) return ex;
        const value =
          field === "weight_kg"
            ? displayToKg(raw, ex.weight_unit ?? defaultUnit)
            : raw === ""
              ? null
              : Number(raw);
        return {
          ...ex,
          sets: ex.sets.map((s, j) =>
            j === setIdx ? { ...s, [field]: value } : s,
          ),
        };
      }),
    }));
  }

  function addSet(exIdx: number) {
    setWorkout((w) => ({
      ...w,
      exercises: w.exercises.map((ex, i) => {
        if (i !== exIdx) return ex;
        const last = ex.sets[ex.sets.length - 1];
        const newSet: ParsedWorkoutSet = {
          set_index: ex.sets.length,
          set_type: last?.set_type ?? "normal",
          weight_kg: last?.weight_kg ?? null,
          reps: last?.reps ?? null,
          rpe: null,
        };
        return { ...ex, sets: [...ex.sets, newSet] };
      }),
    }));
  }

  function removeSet(exIdx: number, setIdx: number) {
    setWorkout((w) => ({
      ...w,
      exercises: w.exercises.map((ex, i) => {
        if (i !== exIdx) return ex;
        return {
          ...ex,
          sets: ex.sets
            .filter((_, j) => j !== setIdx)
            .map((s, j) => ({ ...s, set_index: j })),
        };
      }),
    }));
  }

  const inputCls =
    "bg-transparent border-b border-border focus:outline-none focus:border-ring text-sm w-full";

  return (
    <div className="rounded-lg border bg-card p-4 space-y-4">
      {/* Title + date */}
      <div className="flex items-start justify-between gap-2">
        <div className="flex-1 space-y-1.5">
          <input
            value={workout.title ?? ""}
            onChange={(e) => updateTitle(e.target.value)}
            placeholder="Workout title"
            className="font-semibold text-sm bg-transparent border-b border-border focus:outline-none focus:border-ring w-full"
          />
          <WorkoutDatePicker
            value={workout.date || todayIso()}
            onChange={updateDate}
          />
        </div>
        <button
          onClick={onClear}
          className="text-xs text-muted-foreground hover:text-foreground transition-colors shrink-0"
        >
          Clear
        </button>
      </div>

      {/* Warnings */}
      {workout.warnings.length > 0 && (
        <div className="space-y-1">
          {workout.warnings.map((w, i) => (
            <p key={i} className="text-sm text-amber-600 dark:text-amber-400">
              ⚠️ {w}
            </p>
          ))}
        </div>
      )}

      {/* Exercises */}
      {workout.exercises.length === 0 ? (
        <p className="text-sm text-muted-foreground">No exercises detected.</p>
      ) : (
        <div className="space-y-5">
          {workout.exercises.map((ex, exIdx) => {
            const unit = ex.weight_unit ?? defaultUnit;
            return (
              <div key={exIdx} className="space-y-2">
                {/* Exercise name row */}
                <div className="flex items-center gap-2">
                  <div className="flex-1 space-y-0.5">
                    <input
                      value={ex.name}
                      onChange={(e) =>
                        updateExerciseName(exIdx, e.target.value)
                      }
                      placeholder="Exercise name"
                      className="w-full text-sm font-medium bg-transparent border-b border-border focus:outline-none focus:border-ring"
                    />
                    <HevyExercisePicker
                      parsedName={ex.name}
                      matchedTitle={
                        ex.matched_template_id ? ex.matched_title : null
                      }
                      matchScore={ex.match_score}
                      onSelect={(t) => selectTemplate(exIdx, t)}
                    />
                  </div>
                  <UnitToggle
                    unit={unit}
                    onChange={(u) => updateExerciseUnit(exIdx, u)}
                  />
                  <button
                    onClick={() => removeExercise(exIdx)}
                    aria-label="Remove exercise"
                    className="text-muted-foreground hover:text-destructive transition-colors shrink-0"
                  >
                    <Trash2 size={14} />
                  </button>
                </div>

                {/* Sets table */}
                <table className="w-full text-left">
                  <thead>
                    <tr className="border-b">
                      <th className="pb-1 pr-3 text-xs font-medium text-muted-foreground uppercase tracking-wide">
                        Set
                      </th>
                      <th className="pb-1 pr-3 text-xs font-medium text-muted-foreground uppercase tracking-wide">
                        {unit}
                      </th>
                      <th className="pb-1 pr-3 text-xs font-medium text-muted-foreground uppercase tracking-wide">
                        Reps
                      </th>
                      <th className="pb-1 pr-3 text-xs font-medium text-muted-foreground uppercase tracking-wide">
                        RPE
                      </th>
                      <th className="pb-1" />
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {ex.sets.map((s, setIdx) => (
                      <tr key={setIdx}>
                        <td className="py-1.5 pr-3 text-sm">{setIdx + 1}</td>
                        <td className="py-1.5 pr-3">
                          <input
                            type="number"
                            value={kgToDisplay(s.weight_kg, unit)}
                            onChange={(e) =>
                              updateSet(
                                exIdx,
                                setIdx,
                                "weight_kg",
                                e.target.value,
                              )
                            }
                            aria-label={`Weight (${unit})`}
                            placeholder="—"
                            min="0"
                            step="any"
                            className={`${inputCls} w-16`}
                          />
                        </td>
                        <td className="py-1.5 pr-3">
                          <input
                            type="number"
                            value={s.reps ?? ""}
                            onChange={(e) =>
                              updateSet(exIdx, setIdx, "reps", e.target.value)
                            }
                            placeholder="—"
                            min="0"
                            step="1"
                            className={`${inputCls} w-12`}
                          />
                        </td>
                        <td className="py-1.5 pr-3">
                          <input
                            type="number"
                            value={s.rpe ?? ""}
                            onChange={(e) =>
                              updateSet(exIdx, setIdx, "rpe", e.target.value)
                            }
                            placeholder="—"
                            min="1"
                            max="10"
                            step="0.5"
                            className={`${inputCls} w-12`}
                          />
                        </td>
                        <td className="py-1.5">
                          <button
                            onClick={() => removeSet(exIdx, setIdx)}
                            aria-label="Remove set"
                            className="text-muted-foreground hover:text-destructive transition-colors"
                          >
                            <Trash2 size={12} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>

                <button
                  onClick={() => addSet(exIdx)}
                  className="text-xs text-muted-foreground hover:text-foreground transition-colors"
                >
                  + Add set
                </button>
              </div>
            );
          })}
        </div>
      )}

      <button
        onClick={addExercise}
        className="text-sm text-muted-foreground hover:text-foreground transition-colors"
      >
        + Add exercise
      </button>

      {unmatchedCount > 0 && !saved && (
        <p className="text-xs text-destructive">
          Choose a Hevy exercise for{" "}
          {unmatchedCount === 1 ? "1 lift" : `${unmatchedCount} lifts`} to save.
        </p>
      )}

      <button
        onClick={() => onSave(workout)}
        disabled={
          saving ||
          saved ||
          unmatchedCount > 0 ||
          workout.exercises.length === 0
        }
        className="block rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-opacity disabled:opacity-60 hover:opacity-90"
      >
        {saved ? (
          "Saved to Hevy!"
        ) : saving ? (
          <span className="flex items-center gap-2">
            <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-primary-foreground border-t-transparent" />
            Saving to Hevy…
          </span>
        ) : (
          "Looks good — save to Hevy"
        )}
      </button>
    </div>
  );
}

// ─── Page ─────────────────────────────────────────────────────────────────────

type Mode = "text" | "photo";

export function LogWorkoutPage() {
  const [mode, setMode] = useState<Mode>("text");
  const [input, setInput] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [parsing, setParsing] = useState(false);
  const [parsed, setParsed] = useState<ParsedWorkout | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saveNotes, setSaveNotes] = useState<string[]>([]);

  const fileInputRef = useRef<HTMLInputElement>(null);

  // Profile is already primed by AppLayout; used as the fallback unit for new lifts
  const { data: profile } = useQuery({
    queryKey: ["profile"],
    queryFn: getProfile,
  });
  const defaultUnit: WeightUnit = profile?.units === "imperial" ? "lbs" : "kg";

  // Parse and save both go through the user's Hevy account (the backend rejects
  // them otherwise), so gate the form on an authorised Hevy connection.
  const { data: syncStatus, isLoading: syncStatusLoading } = useQuery({
    queryKey: ["sync-status"],
    queryFn: getSyncStatus,
  });
  const hevyConnected = (syncStatus ?? []).some(
    (s) => s.source === "hevy" && s.is_active && s.authorized && !s.needs_reauth,
  );

  function resetParseState() {
    setParsed(null);
    setSaved(false);
    setError(null);
    setSaveNotes([]);
  }

  function handleModeSwitch(next: Mode) {
    setMode(next);
    setInput("");
    setFile(null);
    resetParseState();
  }

  async function handleParse(text: string | null, photoFile: File | null) {
    setError(null);
    setParsed(null);
    setSaved(false);
    setParsing(true);
    try {
      const result = await parseHevyWorkout(text, photoFile);
      setParsed(result.parsed);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Parse failed");
    } finally {
      setParsing(false);
    }
  }

  async function handlePhotoFile(selected: File) {
    setFile(selected);
    await handleParse(null, selected);
  }

  function onFileInputChange(e: React.ChangeEvent<HTMLInputElement>) {
    const selected = e.target.files?.[0];
    if (selected) handlePhotoFile(selected);
    e.target.value = "";
  }

  function onDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragging(false);
    const dropped = e.dataTransfer.files[0];
    if (dropped) handlePhotoFile(dropped);
  }

  async function handleSave(editedParsed: ParsedWorkout) {
    setSaving(true);
    setError(null);
    try {
      const result = await saveHevyWorkout(editedParsed);
      setSaveNotes(result.warnings);
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(false);
    }
  }

  if (syncStatusLoading) {
    return (
      <div className="flex justify-center py-16">
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-primary border-t-transparent" />
      </div>
    );
  }

  if (!hevyConnected) {
    return (
      <div className="mx-auto max-w-2xl px-4 py-8 space-y-4">
        <h1 className="text-xl font-semibold">Log Workout</h1>
        <div className="rounded-lg border px-4 py-6 text-center space-y-3">
          <p className="text-sm font-medium">Connect Hevy to log workouts</p>
          <p className="text-sm text-muted-foreground">
            Workouts you log here are saved straight to your Hevy account.
          </p>
          <Link
            to="/settings"
            className="inline-block rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90"
          >
            Go to Settings
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-2xl px-4 py-8 space-y-6">
      {/* Header + mode toggle */}
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Log Workout</h1>
          <p className="text-sm text-muted-foreground mt-1">
            Describe your workout as text or upload a photo of your log.
          </p>
        </div>
        <div className="flex items-center rounded-md border p-0.5 shrink-0">
          <button
            onClick={() => handleModeSwitch("text")}
            className={`rounded px-3 py-1 text-sm transition-colors ${
              mode === "text"
                ? "bg-muted text-foreground font-medium"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            Text
          </button>
          <button
            onClick={() => handleModeSwitch("photo")}
            className={`rounded px-3 py-1 text-sm transition-colors ${
              mode === "photo"
                ? "bg-muted text-foreground font-medium"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            Photo
          </button>
        </div>
      </div>

      {/* Input area */}
      {mode === "text" ? (
        <div className="space-y-3">
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="e.g. Bench press 4x8 at 100kg, Squat 3x5 at 140kg, RDL 3x10 at 80kg"
            rows={5}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm shadow-sm resize-none focus:outline-none focus:ring-2 focus:ring-ring"
          />
          <button
            onClick={() => handleParse(input, null)}
            disabled={parsing || !input.trim()}
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-opacity disabled:opacity-60 hover:opacity-90"
          >
            {parsing ? (
              <span className="flex items-center gap-2">
                <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-primary-foreground border-t-transparent" />
                Parsing…
              </span>
            ) : (
              "Parse workout"
            )}
          </button>
        </div>
      ) : (
        /* Photo drop zone — mirrors FormCheckPage.tsx pattern */
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          onClick={() => !parsing && fileInputRef.current?.click()}
          className={[
            "relative flex flex-col items-center justify-center rounded-lg border-2 border-dashed px-6 py-10 text-center transition-colors cursor-pointer select-none",
            dragging
              ? "border-primary bg-primary/5"
              : "border-muted-foreground/30 hover:border-muted-foreground/60 hover:bg-muted/30",
            parsing ? "pointer-events-none opacity-60" : "",
          ].join(" ")}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept="image/jpeg,image/png,image/heic,image/webp"
            className="hidden"
            onChange={onFileInputChange}
          />
          {parsing ? (
            <div className="flex flex-col items-center gap-2">
              <div className="h-6 w-6 animate-spin rounded-full border-2 border-primary border-t-transparent" />
              <span className="text-sm text-muted-foreground">
                Parsing your workout log…
              </span>
            </div>
          ) : (
            <>
              <svg
                className="mb-3 h-8 w-8 text-muted-foreground"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
                aria-hidden="true"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={1.5}
                  d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z"
                />
              </svg>
              {file ? (
                <p className="text-sm font-medium">{file.name}</p>
              ) : (
                <>
                  <p className="text-sm font-medium">
                    Drop photo here or click to upload
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    JPEG, PNG, HEIC, WebP
                  </p>
                </>
              )}
            </>
          )}
        </div>
      )}

      {/* Error */}
      {error && (
        <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </p>
      )}

      {/* Notes from a successful save, e.g. values adjusted to fit Hevy */}
      {saved && saveNotes.length > 0 && (
        <div className="space-y-1 rounded-md bg-muted px-3 py-2">
          {saveNotes.map((note, i) => (
            <p key={i} className="text-sm text-muted-foreground">
              {note}
            </p>
          ))}
        </div>
      )}

      {/* Parse result — editable before saving */}
      {parsed && (
        <EditableWorkoutCard
          initialParsed={parsed}
          defaultUnit={defaultUnit}
          saving={saving}
          saved={saved}
          onSave={handleSave}
          onClear={resetParseState}
        />
      )}
    </div>
  );
}
