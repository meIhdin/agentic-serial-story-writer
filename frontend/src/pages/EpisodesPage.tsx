import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Edit3,
  RefreshCw,
  Sparkles,
  X,
} from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useParams } from 'react-router-dom'
import { api } from '../api/client'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/Card'
import { Modal } from '../components/ui/Modal'
import { EmptyState, ErrorBanner, LoadingState } from '../components/ui/StateBanner'
import { newIdempotencyKey, statusBadgeVariant } from '../lib/utils'

export function EpisodesPage() {
  const { storyId = '' } = useParams<{ storyId: string }>()
  const qc = useQueryClient()

  const [selectedNum, setSelectedNum] = useState<number | null>(null)
  const [rejectOpen, setRejectOpen] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [createDirective, setCreateDirective] = useState(true)
  const [editing, setEditing] = useState(false)
  const [editContent, setEditContent] = useState('')
  const [dirtyNotice, setDirtyNotice] = useState<number[] | null>(null)

  const storyQuery = useQuery({
    queryKey: ['story', storyId],
    queryFn: () => api.getStory(storyId),
    enabled: Boolean(storyId),
  })

  const episodesQuery = useQuery({
    queryKey: ['episodes', storyId],
    queryFn: () => api.listEpisodes(storyId),
    enabled: Boolean(storyId),
  })

  const workflowsQuery = useQuery({
    queryKey: ['workflows', storyId],
    queryFn: () => api.listWorkflows(storyId),
    enabled: Boolean(storyId),
  })

  const workflows = workflowsQuery.data ?? []
  const pendingDraftWf = workflows.find(
    (w) => w.kind === 'EPISODE' && w.state === 'AWAITING_APPROVAL',
  )

  const episodes = episodesQuery.data ?? []
  const activeEpisodeNum =
    selectedNum ??
    pendingDraftWf?.episode_num ??
    (episodes.length > 0 ? episodes[episodes.length - 1].episode_num : null)

  const detailQuery = useQuery({
    queryKey: ['episode', storyId, activeEpisodeNum],
    queryFn: () => api.getEpisode(storyId, activeEpisodeNum!),
    enabled: Boolean(storyId && activeEpisodeNum !== null),
  })

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ['story', storyId] })
    qc.invalidateQueries({ queryKey: ['episodes', storyId] })
    qc.invalidateQueries({ queryKey: ['episode', storyId] })
    qc.invalidateQueries({ queryKey: ['workflows', storyId] })
    qc.invalidateQueries({ queryKey: ['evaluations', storyId] })
    qc.invalidateQueries({ queryKey: ['memory', storyId] })
  }

  const generateMutation = useMutation({
    mutationFn: (num: number) => api.generateEpisode(storyId, num, newIdempotencyKey()),
    onSuccess: (res) => {
      if (res.workflow.episode_num) setSelectedNum(res.workflow.episode_num)
      setDirtyNotice(null)
      refreshAll()
    },
  })

  const approveMutation = useMutation({
    mutationFn: ({ num, version }: { num: number; version: number }) =>
      api.approveEpisode(storyId, num, {
        expected_version: version,
        idempotency_key: newIdempotencyKey(),
      }),
    onSuccess: () => {
      setDirtyNotice(null)
      refreshAll()
    },
  })

  const rejectMutation = useMutation({
    mutationFn: ({ num, version }: { num: number; version: number }) =>
      api.rejectEpisode(storyId, num, {
        expected_version: version,
        idempotency_key: newIdempotencyKey(),
        feedback: feedback.trim(),
        create_directive: createDirective,
      }),
    onSuccess: () => {
      setRejectOpen(false)
      setFeedback('')
      refreshAll()
    },
  })

  const editMutation = useMutation({
    mutationFn: ({ num, version }: { num: number; version: number }) =>
      api.editEpisode(storyId, num, {
        expected_version: version,
        idempotency_key: newIdempotencyKey(),
        content: editContent,
      }),
    onSuccess: (res) => {
      setEditing(false)
      setDirtyNotice(res.dirty_episodes.length > 0 ? res.dirty_episodes : null)
      refreshAll()
    },
  })

  const story = storyQuery.data?.story
  const nextEpNum = story?.current_ep_index ?? 1

  // Combine canon episodes + any pending draft episode not yet in canon
  const episodeNums = new Set(episodes.map((e) => e.episode_num))
  const hasUnpromotedDraft =
    pendingDraftWf?.episode_num != null && !episodeNums.has(pendingDraftWf.episode_num)

  const selectedDetail = detailQuery.data
  const activeWfForSelected = workflows.find(
    (w) =>
      w.kind === 'EPISODE' &&
      w.episode_num === activeEpisodeNum &&
      w.state === 'AWAITING_APPROVAL',
  )

  const actionError =
    generateMutation.error ||
    approveMutation.error ||
    rejectMutation.error ||
    editMutation.error

  if (storyQuery.isLoading || episodesQuery.isLoading) {
    return <LoadingState label="Loading episodes…" />
  }
  if (storyQuery.isError) {
    return <ErrorBanner error={storyQuery.error} onRetry={() => storyQuery.refetch()} />
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Episodes & Human Approval</h1>
          <p className="mt-0.5 text-xs text-slate-500">
            Generate drafts, inspect Guard & Critic evaluations, and approve, reject, or edit canon.
          </p>
        </div>
        <Button
          variant="secondary"
          disabled={!story?.arc_approved || Boolean(pendingDraftWf)}
          loading={generateMutation.isPending}
          onClick={() => generateMutation.mutate(nextEpNum)}
        >
          <Sparkles className="h-4 w-4" />
          Generate Episode {nextEpNum}
        </Button>
      </div>

      {!story?.arc_approved && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-800">
          Approve the macro arc in <strong>Overview & Arc</strong> before generating episodes.
        </div>
      )}

      {dirtyNotice && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
          Retroactive edit saved. Downstream episodes flagged <strong>DIRTY</strong>:{' '}
          {dirtyNotice.map((n) => `Ep ${n}`).join(', ')}.
        </div>
      )}

      {actionError && <ErrorBanner error={actionError} onRetry={refreshAll} />}

      {episodes.length === 0 && !hasUnpromotedDraft ? (
        <EmptyState
          title="No episodes drafted yet"
          description="Click Generate Episode 1 to run the Writer, Guard, and Critic pipeline."
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-12">
          {/* Episode list */}
          <Card className="lg:col-span-4">
            <CardHeader>
              <CardTitle>Episodes ({episodes.length + (hasUnpromotedDraft ? 1 : 0)})</CardTitle>
            </CardHeader>
            <div className="max-h-[620px] divide-y divide-slate-100 overflow-y-auto">
              {hasUnpromotedDraft && pendingDraftWf?.episode_num && (
                <button
                  type="button"
                  onClick={() => {
                    setEditing(false)
                    setSelectedNum(pendingDraftWf.episode_num!)
                  }}
                  className={`flex w-full items-center justify-between px-4 py-3 text-left transition-colors cursor-pointer ${
                    activeEpisodeNum === pendingDraftWf.episode_num
                      ? 'bg-indigo-50/70'
                      : 'hover:bg-slate-50'
                  }`}
                >
                  <div>
                    <div className="text-xs font-semibold text-slate-900">
                      Episode {pendingDraftWf.episode_num}
                    </div>
                    <div className="text-[11px] text-slate-500">In review</div>
                  </div>
                  <Badge variant="warning">DRAFT</Badge>
                </button>
              )}

              {[...episodes].reverse().map((ep) => (
                <button
                  key={ep.id}
                  type="button"
                  onClick={() => {
                    setEditing(false)
                    setSelectedNum(ep.episode_num)
                  }}
                  className={`flex w-full items-center justify-between gap-2 px-4 py-3 text-left transition-colors cursor-pointer ${
                    activeEpisodeNum === ep.episode_num ? 'bg-indigo-50/70' : 'hover:bg-slate-50'
                  }`}
                >
                  <div className="min-w-0">
                    <div className="truncate text-xs font-semibold text-slate-900">
                      Ep {ep.episode_num}: {ep.title}
                    </div>
                    <div className="text-[11px] text-slate-500">{ep.word_count} words</div>
                  </div>
                  <Badge variant={statusBadgeVariant(ep.status)}>{ep.status}</Badge>
                </button>
              ))}
            </div>
          </Card>

          {/* Episode detail & HITL panel */}
          <div className="flex flex-col gap-4 lg:col-span-8">
            {detailQuery.isLoading ? (
              <LoadingState label="Loading episode…" />
            ) : detailQuery.isError ? (
              <ErrorBanner error={detailQuery.error} onRetry={() => detailQuery.refetch()} />
            ) : selectedDetail ? (
              <>
                <Card>
                  <CardHeader className="flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <CardTitle className="text-base">
                          Episode {selectedDetail.episode.episode_num}:{' '}
                          {selectedDetail.episode.title}
                        </CardTitle>
                        <Badge variant={statusBadgeVariant(selectedDetail.episode.status)}>
                          {selectedDetail.episode.status}
                        </Badge>
                      </div>
                      <CardDescription className="mt-1">
                        {selectedDetail.episode.word_count} words • Version{' '}
                        {selectedDetail.episode.version}
                      </CardDescription>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {activeWfForSelected ? (
                        <>
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => {
                              setEditing(true)
                              setEditContent(selectedDetail.episode.content)
                            }}
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                            Edit
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => setRejectOpen(true)}
                          >
                            <X className="h-3.5 w-3.5" />
                            Reject
                          </Button>
                          <Button
                            variant="secondary"
                            size="sm"
                            loading={approveMutation.isPending}
                            onClick={() =>
                              approveMutation.mutate({
                                num: selectedDetail.episode.episode_num,
                                version: activeWfForSelected.version,
                              })
                            }
                          >
                            <Check className="h-3.5 w-3.5" />
                            Approve & Reconcile
                          </Button>
                        </>
                      ) : (
                        <>
                          {selectedDetail.episode.status === 'DIRTY' && (
                            <Button
                              variant="secondary"
                              size="sm"
                              loading={generateMutation.isPending}
                              onClick={() =>
                                generateMutation.mutate(selectedDetail.episode.episode_num)
                              }
                            >
                              <RefreshCw className="h-3.5 w-3.5" />
                              Regenerate
                            </Button>
                          )}
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => {
                              setEditing(true)
                              setEditContent(selectedDetail.episode.content)
                            }}
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                            Retroactive Edit
                          </Button>
                        </>
                      )}
                    </div>
                  </CardHeader>

                  <CardContent>
                    {editing ? (
                      <form
                        onSubmit={(e: FormEvent) => {
                          e.preventDefault()
                          const version = activeWfForSelected
                            ? activeWfForSelected.version
                            : selectedDetail.episode.version
                          editMutation.mutate({
                            num: selectedDetail.episode.episode_num,
                            version,
                          })
                        }}
                        className="flex flex-col gap-3"
                      >
                        {!activeWfForSelected && (
                          <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                            Editing an approved episode will flag downstream episodes as{' '}
                            <strong>DIRTY</strong>.
                          </div>
                        )}
                        <textarea
                          rows={14}
                          required
                          value={editContent}
                          onChange={(e) => setEditContent(e.target.value)}
                          className="w-full rounded-lg border border-slate-200 p-3 text-sm leading-relaxed text-slate-900 focus:border-indigo-500 focus:outline-none"
                        />
                        <div className="flex justify-end gap-2">
                          <Button variant="outline" size="sm" onClick={() => setEditing(false)}>
                            Cancel
                          </Button>
                          <Button type="submit" size="sm" loading={editMutation.isPending}>
                            {activeWfForSelected ? 'Save & Approve' : 'Save Retroactive Edit'}
                          </Button>
                        </div>
                      </form>
                    ) : (
                      <div className="whitespace-pre-wrap text-sm leading-relaxed text-slate-800">
                        {selectedDetail.episode.content}
                      </div>
                    )}
                  </CardContent>
                </Card>

                {/* Guard & Critic Evaluations */}
                <Card>
                  <CardHeader>
                    <CardTitle>Guard & Critic Checks</CardTitle>
                    <CardDescription>
                      Deterministic pre-critic guard and LLM critic results for this episode.
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-3">
                    {selectedDetail.evaluations.length === 0 ? (
                      <p className="text-xs text-slate-500">
                        No automated evaluations recorded (e.g. imported from V1).
                      </p>
                    ) : (
                      selectedDetail.evaluations.map((ev) => (
                        <div
                          key={ev.id}
                          className="rounded-lg border border-slate-200 bg-slate-50/70 p-3"
                        >
                          <div className="flex items-center justify-between">
                            <div className="flex items-center gap-2">
                              {ev.passed ? (
                                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                              ) : (
                                <AlertCircle className="h-4 w-4 text-rose-600" />
                              )}
                              <span className="text-xs font-semibold text-slate-900">
                                {ev.evaluator} (Attempt {ev.attempt})
                              </span>
                            </div>
                            <Badge variant={ev.passed ? 'success' : 'danger'}>
                              {ev.passed ? 'PASSED' : 'FAILED'}
                            </Badge>
                          </div>
                          {ev.issues.length > 0 && (
                            <ul className="mt-2 flex flex-col gap-1 pl-6 text-xs text-slate-700">
                              {ev.issues.map((issue, idx) => (
                                <li key={`${ev.id}-${idx}`} className="list-disc">
                                  <span className="font-mono text-[11px] font-semibold text-slate-500">
                                    [{issue.code}]
                                  </span>{' '}
                                  {issue.message}
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      ))
                    )}
                  </CardContent>
                </Card>
              </>
            ) : null}
          </div>
        </div>
      )}

      {/* Reject Episode Modal */}
      <Modal
        open={rejectOpen}
        onClose={() => setRejectOpen(false)}
        title={`Reject Episode ${activeEpisodeNum ?? ''}`}
        description="Provide feedback for the Writer to regenerate this draft."
      >
        <form
          onSubmit={(e: FormEvent) => {
            e.preventDefault()
            if (!activeWfForSelected || !activeEpisodeNum || !feedback.trim()) return
            rejectMutation.mutate({ num: activeEpisodeNum, version: activeWfForSelected.version })
          }}
          className="flex flex-col gap-4"
        >
          <textarea
            required
            rows={3}
            value={feedback}
            onChange={(e) => setFeedback(e.target.value)}
            placeholder="e.g. Increase tension in the stairwell and end with a sharper cliffhanger."
            className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
          />
          <label className="flex items-center gap-2 text-xs text-slate-700">
            <input
              type="checkbox"
              checked={createDirective}
              onChange={(e) => setCreateDirective(e.target.checked)}
              className="rounded border-slate-300"
            />
            Also save as a forward-propagating Steering Directive
          </label>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setRejectOpen(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant="danger"
              loading={rejectMutation.isPending}
              disabled={!feedback.trim()}
            >
              Reject & Regenerate
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
