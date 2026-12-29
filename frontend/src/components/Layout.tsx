import { useQuery } from '@tanstack/react-query'
import {
  Activity,
  BookOpen,
  Brain,
  Cpu,
  FileText,
  LayoutDashboard,
  Sparkles,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { Link, NavLink, useParams } from 'react-router-dom'
import { api } from '../api/client'
import { cn } from '../lib/utils'

function NavItem({
  to,
  end = false,
  icon: Icon,
  label,
}: {
  to: string
  end?: boolean
  icon: typeof LayoutDashboard
  label: string
}) {
  return (
    <NavLink
      to={to}
      end={end}
      className={({ isActive }) =>
        cn(
          'flex items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium transition-colors',
          isActive
            ? 'bg-slate-900 text-white'
            : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900',
        )
      }
    >
      <Icon className="h-4 w-4 shrink-0" />
      <span>{label}</span>
    </NavLink>
  )
}

export function Layout({ children }: { children: ReactNode }) {
  const { storyId } = useParams<{ storyId: string }>()
  const healthQuery = useQuery({
    queryKey: ['models-health'],
    queryFn: api.getModelsHealth,
    retry: false,
    staleTime: 30_000,
  })

  const health = healthQuery.data
  const ollamaOnline = health?.ready ?? false
  const ollamaReachable = health?.reachable ?? false

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900">
      <aside className="hidden w-60 shrink-0 flex-col border-r border-slate-200 bg-white md:flex">
        <div className="flex items-center gap-2.5 border-b border-slate-100 px-5 py-4">
          <Link to="/" className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
              <Sparkles className="h-4 w-4" />
            </div>
            <div>
              <div className="text-sm font-semibold leading-tight text-slate-900">
                Serial Story
              </div>
              <div className="text-[11px] font-medium text-slate-400">V2 Studio</div>
            </div>
          </Link>
        </div>

        <nav className="flex flex-1 flex-col gap-6 px-3 py-4">
          <div className="flex flex-col gap-1">
            <div className="px-3 pb-1 text-[10px] font-semibold tracking-wider text-slate-400 uppercase">
              Workspace
            </div>
            <NavItem to="/" end icon={LayoutDashboard} label="Dashboard" />
            <NavItem to="/models" icon={Cpu} label="Models & Ollama" />
          </div>

          {storyId && (
            <div className="flex flex-col gap-1">
              <div className="px-3 pb-1 text-[10px] font-semibold tracking-wider text-slate-400 uppercase">
                Story
              </div>
              <NavItem to={`/stories/${storyId}`} end icon={BookOpen} label="Overview & Arc" />
              <NavItem
                to={`/stories/${storyId}/episodes`}
                icon={FileText}
                label="Episodes & HITL"
              />
              <NavItem to={`/stories/${storyId}/memory`} icon={Brain} label="Story Memory" />
              <NavItem
                to={`/stories/${storyId}/runs`}
                icon={Activity}
                label="Workflows & Evals"
              />
            </div>
          )}
        </nav>

        <div className="border-t border-slate-100 p-3">
          <Link
            to="/models"
            className="flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs hover:bg-slate-100"
          >
            <span className="font-medium text-slate-700">Ollama</span>
            <span className="flex items-center gap-1.5 text-[11px]">
              <span
                className={cn(
                  'h-2 w-2 rounded-full',
                  healthQuery.isLoading
                    ? 'bg-slate-300'
                    : ollamaOnline
                      ? 'bg-emerald-500'
                      : ollamaReachable
                        ? 'bg-amber-500'
                        : 'bg-rose-500',
                )}
              />
              <span className="text-slate-600">
                {healthQuery.isLoading
                  ? 'Checking'
                  : ollamaOnline
                    ? 'Ready'
                    : ollamaReachable
                      ? 'Missing Model'
                      : 'Offline'}
              </span>
            </span>
          </Link>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3 md:hidden">
          <Link to="/" className="text-sm font-semibold text-slate-900">
            Serial Story V2
          </Link>
          <div className="flex items-center gap-3 text-xs font-medium text-slate-600">
            <Link to="/">Stories</Link>
            {storyId && <Link to={`/stories/${storyId}/episodes`}>Episodes</Link>}
            <Link to="/models">Models</Link>
          </div>
        </header>

        <main className="mx-auto w-full max-w-6xl flex-1 px-5 py-6 sm:px-8">{children}</main>
      </div>
    </div>
  )
}
