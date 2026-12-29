import type {
  ApprovalDecision,
  ArcDecisionResponse,
  Directive,
  Episode,
  EpisodeDetailResponse,
  EpisodeEditResponse,
  EvaluationResult,
  MemoryResponse,
  ModelsConfigResponse,
  ModelsHealthResponse,
  OutlineResponse,
  Story,
  StoryDetailResponse,
  WorkflowExecution,
  WorkflowResponse,
} from './types'

export const API_BASE_URL =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, '') ||
  'http://localhost:8000'

export class ApiError extends Error {
  status: number
  code: string
  detail: string

  constructor(status: number, code: string, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.detail = detail
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const url = `${API_BASE_URL}${path}`
  let res: Response
  try {
    res = await fetch(url, {
      ...init,
      headers: {
        'Content-Type': 'application/json',
        ...(init?.headers ?? {}),
      },
    })
  } catch (err) {
    const msg = err instanceof Error ? err.message : 'Network error'
    throw new ApiError(0, 'NETWORK_ERROR', `Cannot reach backend at ${API_BASE_URL}: ${msg}`)
  }

  if (!res.ok) {
    let code = `HTTP_${res.status}`
    let detail = res.statusText || 'Request failed'
    try {
      const body = (await res.json()) as {
        code?: string
        detail?: string
        message?: string
      }
      if (body.code) code = body.code
      if (body.detail) detail = body.detail
      else if (body.message) detail = body.message
    } catch {
      // non-JSON error body
    }
    throw new ApiError(res.status, code, detail)
  }

  return (await res.json()) as T
}

export const api = {
  // Stories
  listStories: () => request<Story[]>('/api/stories'),
  createStory: (body: { premise: string; title?: string | null }) =>
    request<Story>('/api/stories', { method: 'POST', body: JSON.stringify(body) }),
  getStory: (storyId: string) => request<StoryDetailResponse>(`/api/stories/${storyId}`),
  exportStoryUrl: (storyId: string) => `${API_BASE_URL}/api/stories/${storyId}/export`,

  // Arc / Outline
  planArc: (storyId: string, idempotency_key?: string) =>
    request<WorkflowResponse>(`/api/stories/${storyId}/plan`, {
      method: 'POST',
      body: JSON.stringify(idempotency_key ? { idempotency_key } : {}),
    }),
  getOutline: (storyId: string) => request<OutlineResponse>(`/api/stories/${storyId}/outline`),
  decideArc: (
    storyId: string,
    body: {
      decision: ApprovalDecision
      feedback?: string
      idempotency_key?: string
      episode_num?: number
      title?: string
      core_conflict?: string
      cliffhanger_hook?: string
      expected_version?: number
    },
  ) =>
    request<ArcDecisionResponse>(`/api/stories/${storyId}/arc/decision`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Episodes & HITL
  listEpisodes: (storyId: string) => request<Episode[]>(`/api/stories/${storyId}/episodes`),
  getEpisode: (storyId: string, num: number) =>
    request<EpisodeDetailResponse>(`/api/stories/${storyId}/episodes/${num}`),
  generateEpisode: (storyId: string, num: number, idempotency_key: string) =>
    request<WorkflowResponse>(`/api/stories/${storyId}/episodes/${num}/generate`, {
      method: 'POST',
      body: JSON.stringify({ episode_num: num, idempotency_key }),
    }),
  approveEpisode: (
    storyId: string,
    num: number,
    body: { expected_version: number; idempotency_key: string; notes?: string },
  ) =>
    request<WorkflowResponse>(`/api/stories/${storyId}/episodes/${num}/approve`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  rejectEpisode: (
    storyId: string,
    num: number,
    body: {
      expected_version: number
      idempotency_key: string
      feedback: string
      create_directive?: boolean
    },
  ) =>
    request<WorkflowResponse>(`/api/stories/${storyId}/episodes/${num}/reject`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  editEpisode: (
    storyId: string,
    num: number,
    body: { expected_version: number; idempotency_key: string; content: string },
  ) =>
    request<EpisodeEditResponse>(`/api/stories/${storyId}/episodes/${num}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),

  // Memory, Directives, Workflows, Evals
  getMemory: (storyId: string) => request<MemoryResponse>(`/api/stories/${storyId}/memory`),
  createDirective: (
    storyId: string,
    body: { text: string; expires_after_ep?: number | null; idempotency_key?: string },
  ) =>
    request<Directive>(`/api/stories/${storyId}/directives`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listWorkflows: (storyId: string) =>
    request<WorkflowExecution[]>(`/api/stories/${storyId}/workflows`),
  listEvaluations: (storyId: string) =>
    request<EvaluationResult[]>(`/api/stories/${storyId}/evaluations`),

  // Models
  getModelsConfig: () => request<ModelsConfigResponse>('/api/models/config'),
  getModelsHealth: async (): Promise<ModelsHealthResponse> => {
    const res = await fetch(`${API_BASE_URL}/api/models/health`)
    const data = (await res.json()) as ModelsHealthResponse
    if (!res.ok && res.status !== 503) {
      throw new ApiError(res.status, `HTTP_${res.status}`, data.message || res.statusText)
    }
    return data
  },
}
