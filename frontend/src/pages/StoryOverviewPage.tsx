import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Download, Edit3, RefreshCw, Sparkles, X } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../api/client'
import type { ArcBeat } from '../api/types'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/Card'
import { Modal } from '../components/ui/Modal'
import { EmptyState, ErrorBanner, LoadingState } from '../components/ui/StateBanner'
import { newIdempotencyKey } from '../lib/utils'

export function StoryOverviewPage() {
  const { storyId = '' } = useParams<{ storyId: string }>()
  const qc = useQueryClient()

  const [actFilter, setActFilter] = useState<number | 'ALL'>('ALL')
  const [search, setSearch] = useState('')
  const [rejectOpen, setRejectOpen] = useState(false)
  const [rejectFeedback, setRejectFeedback] = useState('')
  const [editingBeat, setEditingBeat] = useState<ArcBeat | null>(null)
  const [beatTitle, setBeatTitle] = useState('')
  const [beatConflict, setBeatConflict] = useState('')
  const [beatHook, setBeatHook] = useState('')

  const storyQuery = useQuery({
    queryKey: ['story', storyId],
    queryFn: () => api.getStory(storyId),
    enabled: Boolean(storyId),
  })

  const outlineQuery = useQuery({
    queryKey: ['outline', storyId],
    queryFn: () => api.getOutline(storyId),
    enabled: Boolean(storyId),
  })

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ['story', storyId] })
    qc.invalidateQueries({ queryKey: ['outline', storyId] })
    qc.invalidateQueries({ queryKey: ['workflows', storyId] })
  }

  const planMutation = useMutation({
    mutationFn: () => api.planArc(storyId, newIdempotencyKey()),
    onSuccess: refreshAll,
  })

  const approveMutation = useMutation({
    mutationFn: () =>
      api.decideArc(storyId, {
        decision: 'APPROVED',
        idempotency_key: newIdempotencyKey(),
      }),
    onSuccess: refreshAll,
  })

  const rejectMutation = useMutation({
    mutationFn: () =>
      api.decideArc(storyId, {
        decision: 'REJECTED',
        feedback: rejectFeedback.trim(),
        idempotency_key: newIdempotencyKey(),
      }),
    onSuccess: () => {
      setRejectOpen(false)
      setRejectFeedback('')
      refreshAll()
    },
  })

  const editBeatMutation = useMutation({
    mutationFn: () => {
      if (!editingBeat) throw new Error('No beat selected')
      return api.decideArc(storyId, {
        decision: 'EDITED',
        episode_num: editingBeat.episode_num,
        expected_version: editingBeat.version,
        title: beatTitle.trim(),
        core_conflict: beatConflict.trim(),
        cliffhanger_hook: beatHook.trim(),
      })
    },
    onSuccess: () => {
      setEditingBeat(null)
      refreshAll()
    },
  })

  const openBeatEditor = (beat: ArcBeat) => {
    setEditingBeat(beat)
    setBeatTitle(beat.title)
    setBeatConflict(beat.core_conflict)
    setBeatHook(beat.cliffhanger_hook)
  }

  if (storyQuery.isLoading) return <LoadingState label="Loading story overview…" />
  if (storyQuery.isError) {
    return <ErrorBanner error={storyQuery.error} onRetry={() => storyQuery.refetch()} />
  }
  if (!storyQuery.data) return null

  const { story, characters, open_threads, active_directives } = storyQuery.data
  const beats = outlineQuery.data?.beats ?? []
  const filteredBeats = beats.filter((b) => {
    if (actFilter !== 'ALL' && b.act !== actFilter) return false
    if (search.trim()) {
      const q = search.toLowerCase()
      return (
        b.title.toLowerCase().includes(q) ||
        b.core_conflict.toLowerCase().includes(q) ||
        String(b.episode_num) === q.trim()
      )
    }
    return true
  })

  const actionError =
    planMutation.error || approveMutation.error || rejectMutation.error || editBeatMutation.error

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex flex-col gap-4 rounded-xl border border-slate-200 bg-white p-5 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-xl font-semibold text-slate-900">
              {story.title || 'Untitled Serial'}
            </h1>
            <Badge variant={story.arc_approved ? 'success' : 'warning'}>
              {story.arc_approved ? 'Arc Approved' : 'Gate 1: Arc Review'}
            </Badge>
          </div>
          <p className="mt-1.5 text-sm leading-relaxed text-slate-600">{story.premise}</p>
          <div className="mt-3 flex flex-wrap gap-4 text-xs text-slate-500">
            <span>Next Episode: #{story.current_ep_index}</span>
            <span>•</span>
            <span>Cast: {characters.length}</span>
            <span>•</span>
            <span>Open Threads: {open_threads.length}</span>
            <span>•</span>
            <span>Active Directives: {active_directives.length}</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <a
            href={api.exportStoryUrl(storyId)}
            download={`story-${storyId}.md`}
            className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Download className="h-3.5 w-3.5" />
            Export Markdown
          </a>
          <Link to={`/stories/${storyId}/episodes`}>
            <Button variant="secondary" size="sm" className="h-9 px-3.5">
              Go to Episodes
            </Button>
          </Link>
        </div>
      </div>

      {actionError && <ErrorBanner error={actionError} />}

      {/* Gate 1: Arc / Outline */}
      <Card>
        <CardHeader className="flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>Macro Arc Outline ({beats.length} beats)</CardTitle>
            <CardDescription>
              Gate 1: Review, edit individual beats, or approve the outline before writing episodes.
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {beats.length === 0 ? (
              <Button loading={planMutation.isPending} onClick={() => planMutation.mutate()}>
                <Sparkles className="h-4 w-4" />
                Generate Arc Plan
              </Button>
            ) : !story.arc_approved ? (
              <>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setRejectOpen(true)}
                  disabled={approveMutation.isPending}
                >
                  <X className="h-3.5 w-3.5" />
                  Reject & Replan
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={approveMutation.isPending}
                  onClick={() => approveMutation.mutate()}
                >
                  <Check className="h-3.5 w-3.5" />
                  Approve Arc
                </Button>
              </>
            ) : null}
          </div>
        </CardHeader>

        <CardContent>
          {outlineQuery.isLoading ? (
            <LoadingState label="Loading outline…" />
          ) : outlineQuery.isError ? (
            <ErrorBanner error={outlineQuery.error} onRetry={() => outlineQuery.refetch()} />
          ) : beats.length === 0 ? (
            <EmptyState
              title="No outline generated yet"
              description="Run the Planner agent to generate the 200-episode macro arc and opening story bible."
              action={
                <Button loading={planMutation.isPending} onClick={() => planMutation.mutate()}>
                  <RefreshCw className="h-4 w-4" />
                  Generate Arc Plan
                </Button>
              }
            />
          ) : (
            <div className="flex flex-col gap-4">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex flex-wrap items-center gap-1.5">
                  {(['ALL', 1, 2, 3, 4] as const).map((act) => (
                    <button
                      key={String(act)}
                      type="button"
                      onClick={() => setActFilter(act)}
                      className={`rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer ${
                        actFilter === act
                          ? 'bg-slate-900 text-white'
                          : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                      }`}
                    >
                      {act === 'ALL' ? `All (${beats.length})` : `Act ${act}`}
                    </button>
                  ))}
                </div>
                <input
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Filter beats by # or keyword…"
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-xs text-slate-900 sm:w-64 focus:border-indigo-500 focus:outline-none"
                />
              </div>

              <div className="max-h-[540px] divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200">
                {filteredBeats.map((beat) => (
                  <div
                    key={beat.id}
                    className="flex items-start justify-between gap-4 px-4 py-3 hover:bg-slate-50/70"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-xs font-semibold text-indigo-600">
                          Ep {beat.episode_num}
                        </span>
                        <Badge variant="muted">Act {beat.act}</Badge>
                        <span className="truncate text-xs font-semibold text-slate-900">
                          {beat.title}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-slate-600">{beat.core_conflict}</p>
                      <p className="mt-1 text-[11px] text-slate-400">
                        Hook: {beat.cliffhanger_hook}
                      </p>
                    </div>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => openBeatEditor(beat)}
                      aria-label={`Edit beat ${beat.episode_num}`}
                    >
                      <Edit3 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Reject Arc Modal */}
      <Modal
        open={rejectOpen}
        onClose={() => setRejectOpen(false)}
        title="Reject & Replan Arc"
        description="Provide steering feedback for the Planner agent."
      >
        <form
          onSubmit={(e: FormEvent) => {
            e.preventDefault()
            if (rejectFeedback.trim()) rejectMutation.mutate()
          }}
          className="flex flex-col gap-4"
        >
          <textarea
            required
            rows={3}
            value={rejectFeedback}
            onChange={(e) => setRejectFeedback(e.target.value)}
            placeholder="e.g. Escalate the mystery earlier in Act 1 and make Act 2 darker."
            className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
          />
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setRejectOpen(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant="danger"
              loading={rejectMutation.isPending}
              disabled={!rejectFeedback.trim()}
            >
              Replan Arc
            </Button>
          </div>
        </form>
      </Modal>

      {/* Edit Beat Modal */}
      <Modal
        open={Boolean(editingBeat)}
        onClose={() => setEditingBeat(null)}
        title={editingBeat ? `Edit Beat — Episode ${editingBeat.episode_num}` : 'Edit Beat'}
      >
        <form
          onSubmit={(e: FormEvent) => {
            e.preventDefault()
            editBeatMutation.mutate()
          }}
          className="flex flex-col gap-3"
        >
          <div>
            <label className="block text-xs font-medium text-slate-700">Title</label>
            <input
              type="text"
              required
              value={beatTitle}
              onChange={(e) => setBeatTitle(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-700">Core Conflict</label>
            <textarea
              rows={3}
              required
              value={beatConflict}
              onChange={(e) => setBeatConflict(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-700">Cliffhanger Hook</label>
            <textarea
              rows={2}
              required
              value={beatHook}
              onChange={(e) => setBeatHook(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => setEditingBeat(null)}>
              Cancel
            </Button>
            <Button type="submit" loading={editBeatMutation.isPending}>
              Save Beat
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
