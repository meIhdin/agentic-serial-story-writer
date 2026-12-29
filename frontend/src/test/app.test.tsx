import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Story } from '../api/types'
import { AppRoutes } from '../App'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderAt(route: string) {
  const qc = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[route]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const IMPORTED_STORY: Story = {
  id: 'story-v1-15',
  premise:
    "A delivery rider realizes every address on today's route belongs to someone who died in the same building.",
  title: 'Aldercrest Route',
  arc_approved: true,
  current_ep_index: 16,
  rolling_summary: 'Alex discovered the ledger and Vikram died in the elevator.',
  version: 1,
  created_at: '2026-09-29T11:00:00Z',
  updated_at: '2026-09-29T12:00:00Z',
}

const HEALTH_OK = {
  ready: true,
  reachable: true,
  base_url: 'http://localhost:11434',
  installed_models: ['qwen2.5:7b', 'qwen2.5:3b'],
  missing: {},
  message: 'Ollama is ready.',
}

describe('Serial Story Writer V2 Frontend', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders stories on Dashboard and creates a new story via modal', async () => {
    const stories: Story[] = [IMPORTED_STORY]
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/models/health')) return jsonResponse(HEALTH_OK)
      if (url.endsWith('/api/stories') && (!init?.method || init.method === 'GET')) {
        return jsonResponse(stories)
      }
      if (url.endsWith('/api/stories') && init?.method === 'POST') {
        const payload = JSON.parse(String(init.body)) as { premise: string; title?: string }
        const created = {
          ...IMPORTED_STORY,
          id: 'story-new-1',
          premise: payload.premise,
          title: payload.title ?? null,
          arc_approved: false,
          current_ep_index: 1,
        }
        stories.push(created)
        return jsonResponse(created, 201)
      }
      if (url.endsWith('/api/stories/story-new-1')) {
        return jsonResponse({
          story: stories[1],
          characters: [],
          open_threads: [],
          active_directives: [],
        })
      }
      if (url.endsWith('/api/stories/story-new-1/outline')) {
        return jsonResponse({ story_id: 'story-new-1', beats: [] })
      }
      return jsonResponse({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderAt('/')

    expect(await screen.findByText('Aldercrest Route')).toBeInTheDocument()
    expect(screen.getByText(/Next: Ep 16/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Create New Story/i }))
    fireEvent.change(screen.getByLabelText(/Title/i), { target: { value: 'Night Shift' } })
    fireEvent.change(screen.getByLabelText(/Premise/i), {
      target: { value: 'A night-shift archivist finds her own death certificate.' },
    })
    fireEvent.click(screen.getByRole('button', { name: /^Create Story$/i }))

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/api/stories/story-new-1'),
        expect.anything(),
      )
    })
    expect(await screen.findByText('Night Shift')).toBeInTheDocument()
    expect(screen.getByText(/Macro Arc Outline/i)).toBeInTheDocument()
  })

  it('reviews Guard/Critic issues and approves an episode draft', async () => {
    let approved = false
    const wfPending = {
      id: 'wf-ep-16',
      story_id: IMPORTED_STORY.id,
      kind: 'EPISODE',
      episode_num: 16,
      state: 'AWAITING_APPROVAL',
      retry_count: 1,
      max_retries: 1,
      last_error: null,
      idempotency_key: 'gen-16',
      version: 4,
      created_at: '2026-12-29T10:00:00Z',
      updated_at: '2026-12-29T10:01:00Z',
    }

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/models/health')) return jsonResponse(HEALTH_OK)
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}`)) {
        return jsonResponse({
          story: { ...IMPORTED_STORY, current_ep_index: approved ? 17 : 16 },
          characters: [],
          open_threads: [],
          active_directives: [],
        })
      }
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/episodes`)) {
        return jsonResponse(
          approved
            ? [
                {
                  id: 16,
                  story_id: IMPORTED_STORY.id,
                  episode_num: 16,
                  title: 'Floor Four',
                  content: 'Approved prose.',
                  word_count: 512,
                  cliffhanger: 'The elevator stopped.',
                  summary: 'Alex reached Floor 4.',
                  human_notes: '',
                  status: 'APPROVED',
                  idempotency_key: null,
                  version: 1,
                  created_at: '2026-12-29T10:00:00Z',
                  updated_at: '2026-12-29T10:02:00Z',
                },
              ]
            : [],
        )
      }
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/workflows`)) {
        return jsonResponse([
          approved ? { ...wfPending, state: 'COMPLETED', version: 6 } : wfPending,
        ])
      }
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/episodes/16`)) {
        return jsonResponse({
          episode: {
            id: 16,
            story_id: IMPORTED_STORY.id,
            episode_num: 16,
            title: 'Floor Four',
            content: 'Alex stepped onto Floor Four and heard the radio crackle.',
            word_count: 512,
            cliffhanger: 'The radio crackled.',
            summary: '',
            human_notes: '',
            status: approved ? 'APPROVED' : 'DRAFT',
            idempotency_key: null,
            version: 1,
            created_at: '2026-12-29T10:00:00Z',
            updated_at: '2026-12-29T10:01:00Z',
          },
          evaluations: [
            {
              id: 1,
              story_id: IMPORTED_STORY.id,
              episode_num: 16,
              episode_id: null,
              draft_id: 16,
              workflow_id: 'wf-ep-16',
              evaluator: 'GUARD',
              passed: true,
              word_count: 512,
              score: null,
              attempt: 1,
              issues: [],
              created_at: '2026-12-29T10:00:30Z',
            },
            {
              id: 2,
              story_id: IMPORTED_STORY.id,
              episode_num: 16,
              episode_id: null,
              draft_id: 16,
              workflow_id: 'wf-ep-16',
              evaluator: 'CRITIC',
              passed: false,
              word_count: null,
              score: null,
              attempt: 1,
              issues: [
                {
                  code: 'NO_CLIFFHANGER',
                  message: 'Ending feels slightly resolved.',
                  severity: 'ERROR',
                },
              ],
              created_at: '2026-12-29T10:00:45Z',
            },
          ],
          approvals: [],
        })
      }
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/episodes/16/approve`) && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as {
          expected_version: number
          idempotency_key: string
        }
        expect(body.expected_version).toBe(4)
        expect(body.idempotency_key.length).toBeGreaterThanOrEqual(8)
        approved = true
        return jsonResponse({ workflow: { ...wfPending, state: 'COMPLETED', version: 6 } })
      }
      return jsonResponse({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderAt(`/stories/${IMPORTED_STORY.id}/episodes`)

    expect(await screen.findByText(/Episode 16: Floor Four/)).toBeInTheDocument()
    expect(screen.getByText(/Ending feels slightly resolved\./)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Approve & Reconcile/i }))

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/episodes/16/approve'),
        expect.objectContaining({ method: 'POST' }),
      )
    })
  })

  it('displays 503 Ollama offline recovery guidance when generation fails', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/models/health')) {
        return jsonResponse(
          {
            ready: false,
            reachable: false,
            base_url: 'http://localhost:11434',
            installed_models: [],
            missing: {},
            message: 'Cannot reach Ollama at http://localhost:11434. Start it with `ollama serve`.',
          },
          503,
        )
      }
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}`)) {
        return jsonResponse({
          story: IMPORTED_STORY,
          characters: [],
          open_threads: [],
          active_directives: [],
        })
      }
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/episodes`)) return jsonResponse([])
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/workflows`)) return jsonResponse([])
      if (
        url.endsWith(`/api/stories/${IMPORTED_STORY.id}/episodes/16/generate`) &&
        init?.method === 'POST'
      ) {
        return jsonResponse(
          {
            code: 'OLLAMA_UNAVAILABLE',
            detail: 'Cannot reach Ollama at http://localhost:11434. Start it with `ollama serve`.',
          },
          503,
        )
      }
      return jsonResponse({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderAt(`/stories/${IMPORTED_STORY.id}/episodes`)

    const genBtn = await screen.findByRole('button', { name: /Generate Episode 16/i })
    fireEvent.click(genBtn)

    expect(await screen.findByText(/Local Ollama Model Unavailable \(503\)/i)).toBeInTheDocument()
    expect(screen.getByText(/Recovery: ensure/i)).toBeInTheDocument()
  })

  it('displays 409 stale-version conflict recovery banner on approval conflict', async () => {
    const wfPending = {
      id: 'wf-ep-16',
      story_id: IMPORTED_STORY.id,
      kind: 'EPISODE',
      episode_num: 16,
      state: 'AWAITING_APPROVAL',
      retry_count: 0,
      max_retries: 1,
      last_error: null,
      idempotency_key: 'gen-16',
      version: 2,
      created_at: '2026-12-29T10:00:00Z',
      updated_at: '2026-12-29T10:01:00Z',
    }
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/models/health')) return jsonResponse(HEALTH_OK)
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}`)) {
        return jsonResponse({
          story: IMPORTED_STORY,
          characters: [],
          open_threads: [],
          active_directives: [],
        })
      }
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/episodes`)) return jsonResponse([])
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/workflows`)) return jsonResponse([wfPending])
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/episodes/16`)) {
        return jsonResponse({
          episode: {
            id: 16,
            story_id: IMPORTED_STORY.id,
            episode_num: 16,
            title: 'Floor Four',
            content: 'Draft text.',
            word_count: 450,
            cliffhanger: 'Hook.',
            summary: '',
            human_notes: '',
            status: 'DRAFT',
            idempotency_key: null,
            version: 1,
            created_at: '2026-12-29T10:00:00Z',
            updated_at: '2026-12-29T10:01:00Z',
          },
          evaluations: [],
          approvals: [],
        })
      }
      if (url.endsWith(`/api/stories/${IMPORTED_STORY.id}/episodes/16/approve`) && init?.method === 'POST') {
        return jsonResponse(
          { code: 'VERSION_CONFLICT', detail: 'WorkflowExecutionRow is at version 3, expected 2' },
          409,
        )
      }
      return jsonResponse({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderAt(`/stories/${IMPORTED_STORY.id}/episodes`)

    fireEvent.click(await screen.findByRole('button', { name: /Approve & Reconcile/i }))
    expect(await screen.findByText(/State Conflict \(VERSION_CONFLICT\)/i)).toBeInTheDocument()
  })

  it('renders ModelsPage with live Ollama health and per-agent model mapping', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/models/health')) return jsonResponse(HEALTH_OK)
      if (url.endsWith('/api/models/config')) {
        return jsonResponse({
          ollama_base_url: 'http://localhost:11434',
          planner_model: 'qwen2.5:7b',
          writer_model: 'qwen2.5:7b',
          critic_model: 'qwen2.5:3b',
          reconciler_model: 'qwen2.5:3b',
          summarizer_model: 'qwen2.5:3b',
          episode_min_words: 400,
          episode_max_words: 700,
          total_episodes: 200,
        })
      }
      return jsonResponse({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderAt('/models')

    expect(await screen.findByText('Per-Agent Model Mapping')).toBeInTheDocument()
    expect(screen.getAllByText('qwen2.5:7b').length).toBeGreaterThanOrEqual(2)
    expect(screen.getAllByText('qwen2.5:3b').length).toBeGreaterThanOrEqual(3)
    expect(screen.getByText('Ollama is ready.')).toBeInTheDocument()
  })
})
