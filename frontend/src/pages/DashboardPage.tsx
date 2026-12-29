import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, BookOpen, Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card, CardContent } from '../components/ui/Card'
import { Modal } from '../components/ui/Modal'
import { EmptyState, ErrorBanner, LoadingState } from '../components/ui/StateBanner'
import { formatTimestamp } from '../lib/utils'

export function DashboardPage() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [modalOpen, setModalOpen] = useState(false)
  const [title, setTitle] = useState('')
  const [premise, setPremise] = useState('')

  const storiesQuery = useQuery({
    queryKey: ['stories'],
    queryFn: api.listStories,
  })

  const createMutation = useMutation({
    mutationFn: () =>
      api.createStory({
        premise: premise.trim(),
        title: title.trim() || null,
      }),
    onSuccess: (story) => {
      qc.invalidateQueries({ queryKey: ['stories'] })
      setModalOpen(false)
      setTitle('')
      setPremise('')
      navigate(`/stories/${story.id}`)
    },
  })

  const handleCreate = (e: FormEvent) => {
    e.preventDefault()
    if (!premise.trim()) return
    createMutation.mutate()
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">Stories</h1>
          <p className="mt-0.5 text-xs text-slate-500">
            Manage serialized story projects, macro arcs, and human-in-the-loop episodes.
          </p>
        </div>
        <Button onClick={() => setModalOpen(true)}>
          <Plus className="h-4 w-4" />
          Create New Story
        </Button>
      </div>

      {storiesQuery.isError && (
        <ErrorBanner error={storiesQuery.error} onRetry={() => storiesQuery.refetch()} />
      )}

      {storiesQuery.isLoading ? (
        <LoadingState label="Loading stories…" />
      ) : storiesQuery.data && storiesQuery.data.length === 0 ? (
        <EmptyState
          title="No stories yet"
          description="Create your first serial story from a one-line premise to generate a 200-episode arc."
          action={
            <Button onClick={() => setModalOpen(true)}>
              <Plus className="h-4 w-4" />
              Create New Story
            </Button>
          }
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2">
          {storiesQuery.data?.map((story) => (
            <Card key={story.id} className="transition-shadow hover:shadow-sm">
              <CardContent className="flex h-full flex-col justify-between gap-4">
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-2">
                      <BookOpen className="h-4 w-4 shrink-0 text-indigo-600" />
                      <h2 className="text-sm font-semibold text-slate-900">
                        {story.title || 'Untitled Serial'}
                      </h2>
                    </div>
                    <Badge variant={story.arc_approved ? 'success' : 'warning'}>
                      {story.arc_approved ? 'Arc Approved' : 'Arc Pending'}
                    </Badge>
                  </div>
                  <p className="mt-2 line-clamp-3 text-xs leading-relaxed text-slate-600">
                    {story.premise}
                  </p>
                </div>

                <div className="flex items-center justify-between border-t border-slate-100 pt-3 text-xs">
                  <div className="flex items-center gap-3 text-slate-500">
                    <span>Next: Ep {story.current_ep_index}</span>
                    <span>•</span>
                    <span>Updated {formatTimestamp(story.updated_at)}</span>
                  </div>
                  <Link
                    to={`/stories/${story.id}`}
                    className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-500"
                  >
                    Open
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title="Create New Story"
        description="Start a new 200-episode serial from a one-line premise."
      >
        <form onSubmit={handleCreate} className="flex flex-col gap-4">
          {createMutation.isError && <ErrorBanner error={createMutation.error} />}
          <div>
            <label htmlFor="story-title" className="block text-xs font-medium text-slate-700">
              Title (optional)
            </label>
            <input
              id="story-title"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. The Last Route"
              className="mt-1.5 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>
          <div>
            <label htmlFor="story-premise" className="block text-xs font-medium text-slate-700">
              Premise <span className="text-rose-500">*</span>
            </label>
            <textarea
              id="story-premise"
              required
              rows={3}
              value={premise}
              onChange={(e) => setPremise(e.target.value)}
              placeholder="A delivery rider realizes every address on today's route belongs to someone who died in the same building."
              className="mt-1.5 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => setModalOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={createMutation.isPending} disabled={!premise.trim()}>
              Create Story
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
