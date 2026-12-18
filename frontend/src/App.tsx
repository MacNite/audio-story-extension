import { QueryClientProvider } from '@tanstack/react-query'
import { lazy, Suspense, useState } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
import { AppShell } from './components/layout/AppShell'
import { PlayerProvider } from './components/player/PlayerContext'
import { ToastProvider } from './components/ui/Toast'
import { TooltipProvider } from './components/ui/Tooltip'
import { PageSpinner } from './components/ui/Spinner'
import { LoginPage } from './features/auth/LoginPage'
import { RequireAdmin, RequireAuth, UnauthorizedRedirect } from './features/auth/RequireAuth'
import { ProjectsPage } from './features/projects/ProjectsPage'
import { NotFoundPage } from './features/projects/NotFoundPage'
import { ThemeProvider } from './hooks/useTheme'
import { createQueryClient } from './queryClient'

const ProjectWorkspace = lazy(() => import('./features/project/ProjectWorkspace'))
const ProjectRedirect = lazy(() => import('./features/project/ProjectRedirect'))
const SetupPage = lazy(() => import('./features/setup/SetupPage'))
const ProjectTextAIPage = lazy(() => import('./features/project/ProjectTextAIPage'))
const UsersPage = lazy(() => import('./features/users/UsersPage'))

export function App() {
  const [client] = useState(createQueryClient)
  return (
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <TooltipProvider delayDuration={350}>
          <ToastProvider>
            <BrowserRouter>
              <UnauthorizedRedirect />
              <Routes>
                <Route path="/anmelden" element={<LoginPage />} />
                <Route
                  element={
                    <RequireAuth>
                      <PlayerProvider>
                        <AppShell />
                      </PlayerProvider>
                    </RequireAuth>
                  }
                >
                  <Route index element={<Navigate to="/projekte" replace />} />
                  <Route path="/projekte" element={<ProjectsPage />} />
                  <Route
                    path="/projekte/:projectId"
                    element={
                      <Suspense fallback={<PageSpinner />}>
                        <ProjectRedirect />
                      </Suspense>
                    }
                  />
                  <Route
                    path="/projekte/:projectId/schritt/:step"
                    element={
                      <Suspense fallback={<PageSpinner />}>
                        <ProjectWorkspace />
                      </Suspense>
                    }
                  />
                  <Route
                    path="/projekte/:projectId/ki"
                    element={
                      <Suspense fallback={<PageSpinner />}>
                        <ProjectTextAIPage />
                      </Suspense>
                    }
                  />
                  <Route
                    path="/einrichtung"
                    element={
                      <RequireAdmin>
                        <Suspense fallback={<PageSpinner />}>
                          <SetupPage />
                        </Suspense>
                      </RequireAdmin>
                    }
                  />
                  <Route
                    path="/benutzer"
                    element={
                      <RequireAdmin>
                        <Suspense fallback={<PageSpinner />}>
                          <UsersPage />
                        </Suspense>
                      </RequireAdmin>
                    }
                  />
                  <Route path="*" element={<NotFoundPage />} />
                </Route>
              </Routes>
            </BrowserRouter>
          </ToastProvider>
        </TooltipProvider>
      </ThemeProvider>
    </QueryClientProvider>
  )
}
