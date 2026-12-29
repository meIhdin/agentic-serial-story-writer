import { useQuery } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { api } from '../api/client'
import { Badge } from '../components/ui/Badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/Card'
import { EmptyState, ErrorBanner, LoadingState } from '../components/ui/StateBanner'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '../components/ui/Tabs'
import { formatTimestamp, statusBadgeVariant } from '../lib/utils'

export function RunsPage() {
  const { storyId = '' } = useParams<{ storyId: string }>()

  const workflowsQuery = useQuery({
    queryKey: ['workflows', storyId],
    queryFn: () => api.listWorkflows(storyId),
    enabled: Boolean(storyId),
  })

  const evalsQuery = useQuery({
    queryKey: ['evaluations', storyId],
    queryFn: () => api.listEvaluations(storyId),
    enabled: Boolean(storyId),
  })

  if (workflowsQuery.isLoading || evalsQuery.isLoading) {
    return <LoadingState label="Loading workflows and evaluations…" />
  }
  if (workflowsQuery.isError) {
    return <ErrorBanner error={workflowsQuery.error} onRetry={() => workflowsQuery.refetch()} />
  }
  if (evalsQuery.isError) {
    return <ErrorBanner error={evalsQuery.error} onRetry={() => evalsQuery.refetch()} />
  }

  const workflows = workflowsQuery.data ?? []
  const evaluations = evalsQuery.data ?? []

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Workflows & Evaluations</h1>
        <p className="mt-0.5 text-xs text-slate-500">
          Persisted state-machine executions, bounded retries, and Guard/Critic evaluation history.
        </p>
      </div>

      <Tabs defaultValue="workflows">
        <TabsList>
          <TabsTrigger value="workflows">Workflows ({workflows.length})</TabsTrigger>
          <TabsTrigger value="evaluations">Evaluations ({evaluations.length})</TabsTrigger>
        </TabsList>

        <TabsContent value="workflows">
          <Card>
            <CardHeader>
              <CardTitle>Workflow Executions</CardTitle>
              <CardDescription>
                Every step commits to SQLite for crash-resume recovery.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {workflows.length === 0 ? (
                <EmptyState
                  title="No workflow runs yet"
                  description="Plan an arc or generate an episode to see state-machine executions."
                />
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-slate-500">
                        <th className="py-2 pr-4 font-medium">Kind</th>
                        <th className="py-2 pr-4 font-medium">Episode</th>
                        <th className="py-2 pr-4 font-medium">State</th>
                        <th className="py-2 pr-4 font-medium">Retries</th>
                        <th className="py-2 pr-4 font-medium">Error</th>
                        <th className="py-2 font-medium">Updated</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {[...workflows].reverse().map((wf) => (
                        <tr key={wf.id}>
                          <td className="py-2.5 pr-4 font-medium text-slate-900">{wf.kind}</td>
                          <td className="py-2.5 pr-4 text-slate-600">
                            {wf.episode_num ? `Ep ${wf.episode_num}` : '—'}
                          </td>
                          <td className="py-2.5 pr-4">
                            <Badge variant={statusBadgeVariant(wf.state)}>{wf.state}</Badge>
                          </td>
                          <td className="py-2.5 pr-4 font-mono text-slate-600">
                            {wf.retry_count} / {wf.max_retries}
                          </td>
                          <td className="max-w-xs truncate py-2.5 pr-4 text-rose-600">
                            {wf.last_error || '—'}
                          </td>
                          <td className="py-2.5 text-slate-500">
                            {formatTimestamp(wf.updated_at)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="evaluations">
          <Card>
            <CardHeader>
              <CardTitle>Evaluation Results</CardTitle>
              <CardDescription>
                Deterministic pre-critic Guard and LLM Critic verdicts.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {evaluations.length === 0 ? (
                <EmptyState
                  title="No evaluations recorded"
                  description="Generate an episode draft to run the Guard and Critic."
                />
              ) : (
                <div className="divide-y divide-slate-100 rounded-lg border border-slate-200">
                  {[...evaluations].reverse().map((ev) => (
                    <div key={ev.id} className="px-4 py-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 text-xs">
                          <span className="font-semibold text-slate-900">
                            Ep {ev.episode_num}
                          </span>
                          <Badge variant="muted">{ev.evaluator}</Badge>
                          <span className="text-slate-500">Attempt {ev.attempt}</span>
                          {ev.word_count !== null && (
                            <span className="text-slate-500">• {ev.word_count} words</span>
                          )}
                        </div>
                        <Badge variant={ev.passed ? 'success' : 'danger'}>
                          {ev.passed ? 'PASSED' : 'FAILED'}
                        </Badge>
                      </div>
                      {ev.issues.length > 0 && (
                        <ul className="mt-2 flex flex-col gap-1 pl-5 text-xs text-slate-600">
                          {ev.issues.map((issue, idx) => (
                            <li key={`${ev.id}-${idx}`} className="list-disc">
                              <span className="font-mono text-[11px] font-semibold">
                                [{issue.code}]
                              </span>{' '}
                              {issue.message}
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  )
}
