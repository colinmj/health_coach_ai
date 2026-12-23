import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronDown } from 'lucide-react'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { searchHevyTemplates } from '@/lib/api'
import type { HevyExerciseTemplate } from '@/types'

function useDebounced<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delayMs)
    return () => clearTimeout(id)
  }, [value, delayMs])
  return debounced
}

interface HevyExercisePickerProps {
  /** The parsed exercise name; used as the initial search when nothing is matched yet */
  parsedName: string
  matchedTitle: string | null | undefined
  matchScore: number | null | undefined
  onSelect: (template: HevyExerciseTemplate) => void
}

/** Shows the current Hevy match for a lift and lets the user search the Hevy library to change it. */
export function HevyExercisePicker({ parsedName, matchedTitle, matchScore, onSelect }: HevyExercisePickerProps) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const debouncedQuery = useDebounced(query, 250)

  const { data: results = [], isFetching, error } = useQuery({
    queryKey: ['hevy-templates', debouncedQuery],
    queryFn: () => searchHevyTemplates(debouncedQuery),
    enabled: open,
    staleTime: 5 * 60 * 1000,
  })

  function handleOpenChange(next: boolean) {
    // Seed the search with the parsed name so the first results are relevant
    if (next) setQuery(matchedTitle ? '' : parsedName)
    setOpen(next)
  }

  const lowConfidence = matchedTitle != null && (matchScore ?? 0) < 0.7

  return (
    <Popover open={open} onOpenChange={handleOpenChange}>
      <PopoverTrigger
        className={`flex items-center gap-1 text-xs text-left transition-colors hover:text-foreground ${
          matchedTitle == null
            ? 'text-destructive font-medium'
            : lowConfidence
              ? 'text-amber-600 dark:text-amber-400'
              : 'text-muted-foreground'
        }`}
      >
        {matchedTitle == null ? (
          'Choose a Hevy exercise (required)'
        ) : (
          <>
            Hevy: {matchedTitle}
            {lowConfidence && ' (low confidence, please check)'}
          </>
        )}
        <ChevronDown size={12} className="shrink-0" />
      </PopoverTrigger>
      <PopoverContent className="w-80 p-2">
        <input
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search Hevy exercises…"
          aria-label="Search Hevy exercises"
          className="w-full rounded-md border bg-background px-2 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
        />
        <div className="mt-2 max-h-64 overflow-y-auto">
          {error ? (
            <p className="px-2 py-1.5 text-xs text-destructive">
              {error instanceof Error ? error.message : 'Search failed'}
            </p>
          ) : results.length === 0 ? (
            <p className="px-2 py-1.5 text-xs text-muted-foreground">
              {isFetching ? 'Searching…' : debouncedQuery ? 'No exercises found' : 'Type to search'}
            </p>
          ) : (
            <ul role="listbox" aria-label="Hevy exercises">
              {results.map((t) => (
                <li key={t.template_id}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={t.title === matchedTitle}
                    onClick={() => {
                      onSelect(t)
                      setOpen(false)
                    }}
                    className="flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-muted"
                  >
                    <span className="truncate">{t.title}</span>
                    <span className="shrink-0 text-[10px] text-muted-foreground">
                      {t.used ? 'logged before' : t.is_custom ? 'custom' : ''}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </PopoverContent>
    </Popover>
  )
}
