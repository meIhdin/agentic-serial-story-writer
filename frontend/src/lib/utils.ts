import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
import type { BadgeVariant } from '../components/ui/Badge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `key-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

export function formatTimestamp(iso: string): string {
  try {
    return new Date(iso).toLocaleString(undefined, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return iso
  }
}

export function statusBadgeVariant(status: string): BadgeVariant {
  switch (status) {
    case 'APPROVED':
    case 'ALIVE':
    case 'COMPLETED':
    case 'FULFILLED':
    case 'RESOLVED':
      return 'success'
    case 'DIRTY':
    case 'AWAITING_APPROVAL':
    case 'MISSING':
    case 'REGENERATING':
    case 'RECONCILING':
      return 'warning'
    case 'FAILED':
    case 'DEAD':
    case 'REJECTED':
      return 'danger'
    case 'ACTIVE':
    case 'OPEN':
    case 'PLANNING':
    case 'GENERATING':
    case 'CRITIQUING':
      return 'info'
    default:
      return 'muted'
  }
}
