import { useEffect, useRef } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { TopNav } from '@/components/nav/TopNav'
import { getProfile, getSyncStatus, triggerSync } from '@/lib/api'

export function AppLayout() {
  const { pathname } = useLocation()

  // Prime the profile cache for all authenticated routes (e.g. StarterPrompts greeting)
  useQuery({ queryKey: ['profile'], queryFn: getProfile })

  const queryClient = useQueryClient()
  const { data: integrations } = useQuery({ queryKey: ['sync-status'], queryFn: getSyncStatus })
  const hasSynced = useRef(false)

  useEffect(() => {
    if (hasSynced.current || !integrations) return

    const syncSources = integrations.filter(
      (i) => i.auth_type !== 'upload' && i.authorized && i.is_active
    )
    if (syncSources.length === 0) return

    const stale = syncSources.some(
      (s) => !s.last_synced_at || Date.now() - new Date(s.last_synced_at).getTime() > 12 * 60 * 60 * 1000
    )
    if (!stale) return

    hasSynced.current = true
    triggerSync()
      .then(() => {
        queryClient.invalidateQueries({ queryKey: ['sync-status'] })
      })
      .catch(() => {
        hasSynced.current = false
      })
  }, [integrations, queryClient])

  return (
    <div className="flex flex-col h-screen">
      <TopNav />
      <main className="flex-1 overflow-hidden">
        <ErrorBoundary resetKey={pathname}>
          <Outlet />
        </ErrorBoundary>
      </main>
    </div>
  )
}
