import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, RefreshCw, XCircle } from 'lucide-react'
import { api } from '../api/client'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/Card'
import { ErrorBanner, LoadingState } from '../components/ui/StateBanner'

export function ModelsPage() {
  const configQuery = useQuery({
    queryKey: ['models-config'],
    queryFn: api.getModelsConfig,
  })

  const healthQuery = useQuery({
    queryKey: ['models-health'],
    queryFn: api.getModelsHealth,
    retry: false,
  })

  if (configQuery.isLoading) return <LoadingState label="Loading model configuration…" />
  if (configQuery.isError) {
    return <ErrorBanner error={configQuery.error} onRetry={() => configQuery.refetch()} />
  }

  const cfg = configQuery.data
  const health = healthQuery.data

  const agentRows = cfg
    ? [
        { role: 'Planner', model: cfg.planner_model, purpose: 'Macro 200-beat outline in batches' },
        { role: 'Writer', model: cfg.writer_model, purpose: 'Episode prose & rewrites' },
        { role: 'Critic', model: cfg.critic_model, purpose: 'Semantic consistency & cliffhanger' },
        {
          role: 'Reconciler',
          model: cfg.reconciler_model,
          purpose: 'Story Bible, threads & directive expiry',
        },
        { role: 'Summarizer', model: cfg.summarizer_model, purpose: 'Rolling history compression' },
      ]
    : []

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Model Configuration & Health</h1>
          <p className="mt-0.5 text-xs text-slate-500">
            Local Ollama inference only (zero paid API fallbacks).
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          loading={healthQuery.isFetching}
          onClick={() => healthQuery.refetch()}
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Check Ollama Health
        </Button>
      </div>

      {/* Live Ollama Health */}
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-2">
            <div>
              <CardTitle>Live Ollama Status</CardTitle>
              <CardDescription>{health?.base_url ?? cfg?.ollama_base_url}</CardDescription>
            </div>
            {health && (
              <Badge variant={health.ready ? 'success' : health.reachable ? 'warning' : 'danger'}>
                {health.ready ? 'READY' : health.reachable ? 'MISSING MODELS' : 'OFFLINE (503)'}
              </Badge>
            )}
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {healthQuery.isError ? (
            <ErrorBanner error={healthQuery.error} onRetry={() => healthQuery.refetch()} />
          ) : health ? (
            <>
              <div className="flex items-center gap-2 text-xs text-slate-700">
                {health.ready ? (
                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                ) : (
                  <XCircle className="h-4 w-4 text-rose-600" />
                )}
                <span>{health.message}</span>
              </div>

              {health.installed_models.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] font-medium text-slate-500">Installed:</span>
                  {health.installed_models.map((m) => (
                    <Badge key={m} variant="default">
                      {m}
                    </Badge>
                  ))}
                </div>
              )}

              {Object.keys(health.missing).length > 0 && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                  Missing models for roles:{' '}
                  {Object.entries(health.missing)
                    .map(([role, model]) => `${role} (${model})`)
                    .join(', ')}
                </div>
              )}
            </>
          ) : null}
        </CardContent>
      </Card>

      {/* Per-Agent Mapping */}
      {cfg && (
        <Card>
          <CardHeader>
            <CardTitle>Per-Agent Model Mapping</CardTitle>
            <CardDescription>
              Episode target: {cfg.episode_min_words}–{cfg.episode_max_words} words • Arc length:{' '}
              {cfg.total_episodes} episodes
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500">
                    <th className="py-2 pr-4 font-medium">Agent</th>
                    <th className="py-2 pr-4 font-medium">Model</th>
                    <th className="py-2 font-medium">Responsibility</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {agentRows.map((row) => (
                    <tr key={row.role}>
                      <td className="py-2.5 pr-4 font-semibold text-slate-900">{row.role}</td>
                      <td className="py-2.5 pr-4">
                        <code className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-800">
                          {row.model}
                        </code>
                      </td>
                      <td className="py-2.5 text-slate-600">{row.purpose}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  )
}
