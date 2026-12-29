import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { DashboardPage } from './pages/DashboardPage'
import { EpisodesPage } from './pages/EpisodesPage'
import { MemoryPage } from './pages/MemoryPage'
import { ModelsPage } from './pages/ModelsPage'
import { RunsPage } from './pages/RunsPage'
import { StoryOverviewPage } from './pages/StoryOverviewPage'

export function AppRoutes() {
  return (
    <Routes>
      <Route
        path="/"
        element={
          <Layout>
            <DashboardPage />
          </Layout>
        }
      />
      <Route
        path="/models"
        element={
          <Layout>
            <ModelsPage />
          </Layout>
        }
      />
      <Route
        path="/stories/:storyId"
        element={
          <Layout>
            <StoryOverviewPage />
          </Layout>
        }
      />
      <Route
        path="/stories/:storyId/episodes"
        element={
          <Layout>
            <EpisodesPage />
          </Layout>
        }
      />
      <Route
        path="/stories/:storyId/memory"
        element={
          <Layout>
            <MemoryPage />
          </Layout>
        }
      />
      <Route
        path="/stories/:storyId/runs"
        element={
          <Layout>
            <RunsPage />
          </Layout>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}

const defaultQueryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
})

export default function App() {
  return (
    <QueryClientProvider client={defaultQueryClient}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  )
}
