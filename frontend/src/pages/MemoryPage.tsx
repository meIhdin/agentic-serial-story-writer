import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useParams } from 'react-router-dom'
import { api } from '../api/client'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/Card'
import { ErrorBanner, LoadingState } from '../components/ui/StateBanner'
import { newIdempotencyKey, statusBadgeVariant } from '../lib/utils'

export function MemoryPage() {
  const { storyId = '' } = useParams<{ storyId: string }>()
  const qc = useQueryClient()

  const [directiveText, setDirectiveText] = useState('')
  const [expiresAfterEp, setExpiresAfterEp] = useState('')

  const memoryQuery = useQuery({
    queryKey: ['memory', storyId],
    queryFn: () => api.getMemory(storyId),
    enabled: Boolean(storyId),
  })

  const addDirectiveMutation = useMutation({
    mutationFn: () =>
      api.createDirective(storyId, {
        text: directiveText.trim(),
        expires_after_ep: expiresAfterEp ? Number(expiresAfterEp) : null,
        idempotency_key: newIdempotencyKey(),
      }),
    onSuccess: () => {
      setDirectiveText('')
      setExpiresAfterEp('')
      qc.invalidateQueries({ queryKey: ['memory', storyId] })
      qc.invalidateQueries({ queryKey: ['story', storyId] })
    },
  })

  if (memoryQuery.isLoading) return <LoadingState label="Loading story memory…" />
  if (memoryQuery.isError) {
    return <ErrorBanner error={memoryQuery.error} onRetry={() => memoryQuery.refetch()} />
  }
  if (!memoryQuery.data) return null

  const { rolling_summary, characters, all_threads, directives } = memoryQuery.data

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Story Memory</h1>
        <p className="mt-0.5 text-xs text-slate-500">
          5-tier bounded context: Story Bible, Plot Threads, Steering Directives, and Rolling Summary.
        </p>
      </div>

      {/* Rolling Summary */}
      <Card>
        <CardHeader>
          <CardTitle>Rolling Summary (Tier 4)</CardTitle>
          <CardDescription>Compressed history updated after every approved episode.</CardDescription>
        </CardHeader>
        <CardContent>
          <p className="text-sm leading-relaxed text-slate-700">
            {rolling_summary || 'No rolling summary recorded yet.'}
          </p>
        </CardContent>
      </Card>

      {/* Steering Directives */}
      <Card>
        <CardHeader>
          <CardTitle>Steering Directives (Tier 5)</CardTitle>
          <CardDescription>
            ACTIVE directives propagate into future writer calls until FULFILLED or EXPIRED.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {addDirectiveMutation.isError && <ErrorBanner error={addDirectiveMutation.error} />}
          <form
            onSubmit={(e: FormEvent) => {
              e.preventDefault()
              if (directiveText.trim()) addDirectiveMutation.mutate()
            }}
            className="flex flex-col gap-2 sm:flex-row"
          >
            <input
              type="text"
              value={directiveText}
              onChange={(e) => setDirectiveText(e.target.value)}
              placeholder="Add a steering directive (e.g. Introduce a rival courier)…"
              className="flex-1 rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
            <input
              type="number"
              min={1}
              value={expiresAfterEp}
              onChange={(e) => setExpiresAfterEp(e.target.value)}
              placeholder="Expires ep # (opt)"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-900 sm:w-36 focus:border-indigo-500 focus:outline-none"
            />
            <Button
              type="submit"
              size="sm"
              className="h-9"
              loading={addDirectiveMutation.isPending}
              disabled={!directiveText.trim()}
            >
              <Plus className="h-3.5 w-3.5" />
              Add Directive
            </Button>
          </form>

          {directives.length === 0 ? (
            <p className="text-xs text-slate-500">No directives yet.</p>
          ) : (
            <div className="divide-y divide-slate-100 rounded-lg border border-slate-200">
              {directives.map((d) => (
                <div key={d.id} className="flex items-start justify-between gap-4 px-4 py-3">
                  <div>
                    <p className="text-xs font-medium text-slate-900">{d.text}</p>
                    <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-slate-500">
                      <span>Issued at Ep {d.issued_at_ep}</span>
                      {d.fulfilled_at_ep && <span>Fulfilled at Ep {d.fulfilled_at_ep}</span>}
                      {d.expires_after_ep && <span>Expires after Ep {d.expires_after_ep}</span>}
                    </div>
                  </div>
                  <Badge variant={statusBadgeVariant(d.status)}>{d.status}</Badge>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Characters */}
      <Card>
        <CardHeader>
          <CardTitle>Story Bible — Characters ({characters.length})</CardTitle>
        </CardHeader>
        <CardContent>
          {characters.length === 0 ? (
            <p className="text-xs text-slate-500">No characters in the bible yet.</p>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              {characters.map((c) => (
                <div key={c.id} className="rounded-lg border border-slate-200 p-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <div className="text-xs font-semibold text-slate-900">{c.name}</div>
                      <div className="text-[11px] text-slate-500">
                        {c.role} • {c.last_known_location}
                      </div>
                    </div>
                    <Badge variant={statusBadgeVariant(c.status)}>{c.status}</Badge>
                  </div>
                  {c.known_secrets.length > 0 && (
                    <div className="mt-2 text-[11px] text-slate-600">
                      <span className="font-medium text-slate-700">Secrets:</span>{' '}
                      {c.known_secrets.join('; ')}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Plot Threads */}
      <Card>
        <CardHeader>
          <CardTitle>Plot Threads ({all_threads.length})</CardTitle>
        </CardHeader>
        <CardContent>
          {all_threads.length === 0 ? (
            <p className="text-xs text-slate-500">No plot threads yet.</p>
          ) : (
            <div className="divide-y divide-slate-100 rounded-lg border border-slate-200">
              {all_threads.map((t) => (
                <div key={t.id} className="flex items-start justify-between gap-4 px-4 py-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-semibold text-indigo-600">
                        {t.key}
                      </span>
                      <span className="text-[11px] text-slate-500">
                        Introduced Ep {t.introduced_ep}
                        {t.resolved_ep ? ` • Resolved Ep ${t.resolved_ep}` : ''}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-700">{t.description}</p>
                  </div>
                  <Badge variant={statusBadgeVariant(t.status)}>{t.status}</Badge>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
