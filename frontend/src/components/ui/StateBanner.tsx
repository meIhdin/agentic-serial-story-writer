import type { ReactNode } from 'react'
import { AlertTriangle, Loader2, RefreshCw } from 'lucide-react'
import { ApiError } from '../../api/client'
import { Button } from './Button'

export function LoadingState({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2.5 rounded-xl border border-slate-200 bg-white py-14 text-sm text-slate-500">
      <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
      <span>{label}</span>
    </div>
  )
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string
  description: string
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center">
      <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
      <p className="mt-1 max-w-md text-xs text-slate-500">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function ErrorBanner({
  error,
  onRetry,
}: {
  error: unknown
  onRetry?: () => void
}) {
  if (!error) return null
  const apiErr = error instanceof ApiError ? error : null
  const message =
    apiErr?.detail ?? (error instanceof Error ? error.message : 'Something went wrong')
  const isOllama =
    apiErr?.status === 503 ||
    apiErr?.code === 'OLLAMA_UNAVAILABLE' ||
    apiErr?.code === 'MODEL_NOT_AVAILABLE'
  const isConflict = apiErr?.status === 409

  return (
    <div
      role="alert"
      className="flex flex-col gap-2 rounded-xl border border-rose-200 bg-rose-50/80 px-4 py-3 text-rose-900 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="flex items-start gap-2.5">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
        <div className="text-xs leading-relaxed">
          <div className="font-semibold">
            {isOllama
              ? 'Local Ollama Model Unavailable (503)'
              : isConflict
                ? `State Conflict (${apiErr?.code ?? '409'})`
                : apiErr
                  ? `Request Failed (${apiErr.status || apiErr.code})`
                  : 'Error'}
          </div>
          <p className="mt-0.5 text-rose-800">{message}</p>
          {isOllama && (
            <p className="mt-1 text-rose-700">
              Recovery: ensure <code className="rounded bg-rose-100 px-1 py-0.5">ollama serve</code>{' '}
              is running and required models are pulled, then retry.
            </p>
          )}
          {isConflict && (
            <p className="mt-1 text-rose-700">
              Recovery: refresh to load the latest version before retrying your action.
            </p>
          )}
        </div>
      </div>
      {onRetry && (
        <Button
          variant="outline"
          size="sm"
          onClick={onRetry}
          className="shrink-0 border-rose-200 bg-white text-rose-800 hover:bg-rose-100"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Retry
        </Button>
      )}
    </div>
  )
}
