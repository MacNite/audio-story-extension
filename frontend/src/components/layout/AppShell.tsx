import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, KeyRound, LogOut, Settings2, ShieldCheck, UserRound, UsersRound } from 'lucide-react'
import { useState } from 'react'
import { Link, NavLink, Outlet, useMatch, useNavigate } from 'react-router'
import { authApi } from '../../api/endpoints'
import { useMe } from '../../features/auth/RequireAuth'
import { ChangePasswordDialog } from '../../features/auth/ChangePasswordDialog'
import { cn } from '../../lib/cn'
import { BottomPlayer } from '../player/BottomPlayer'
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from '../ui/Menu'
import { Logo } from './Logo'
import { SystemStatusIndicator } from './SystemStatusIndicator'
import { TestModeBanner } from './TestModeBanner'
import { ThemeToggle } from './ThemeToggle'

function NavItem({ to, children, className }: { to: string; children: React.ReactNode; className?: string }) {
  return (
    <NavLink
      to={to}
      className={({ isActive }) =>
        cn(
          'rounded-lg px-2.5 py-1.5 text-sm font-medium transition-colors',
          className,
          isActive ? 'bg-surface-3 text-fg' : 'text-muted hover:bg-surface-2 hover:text-fg',
        )
      }
    >
      {children}
    </NavLink>
  )
}

export function AppShell() {
  const me = useMe()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [pwOpen, setPwOpen] = useState(false)
  const inProject = useMatch('/projekte/:projectId/*')
  const isAdmin = !!me.data?.is_admin
  const logout = useMutation({
    mutationFn: authApi.logout,
    onSettled: () => {
      qc.clear()
      navigate('/anmelden', { replace: true })
    },
  })
  return (
    <div className="flex h-dvh flex-col">
      <a
        href="#hauptinhalt"
        className="sr-only z-[80] rounded-lg bg-accent px-3 py-2 text-accent-fg focus:not-sr-only focus:absolute focus:top-2 focus:left-2"
      >
        Zum Inhalt springen
      </a>
      <TestModeBanner />
      <header className="flex h-14 shrink-0 items-center gap-2 border-b border-line bg-surface-1 px-3 md:px-5">
        <Link to="/projekte" className="flex items-center gap-2.5 rounded-lg pr-2" aria-label="Hörwerk Studio – Projektübersicht">
          <Logo className="size-8" />
          <span className="hidden font-display text-lg font-semibold sm:inline">Hörwerk Studio</span>
        </Link>
        <nav aria-label="Hauptnavigation" className="ml-2 flex items-center gap-1">
          <NavItem to="/projekte">Projekte</NavItem>
          {isAdmin ? <NavItem to="/einrichtung">Einrichtung</NavItem> : null}
          {/* Auf schmalen Bildschirmen nur über das Benutzermenü, damit die Kopfzeile nicht überläuft */}
          {isAdmin ? (
            <NavItem to="/benutzer" className="hidden sm:inline-block">
              Benutzer
            </NavItem>
          ) : null}
        </nav>
        <div className="ml-auto flex items-center gap-1">
          <SystemStatusIndicator />
          <ThemeToggle />
          <Menu>
            <MenuTrigger asChild>
              <button
                type="button"
                className="inline-flex h-9 items-center gap-1.5 rounded-lg px-2 text-sm text-muted hover:bg-surface-3 hover:text-fg"
                aria-label="Benutzermenü"
              >
                <UserRound className="size-4" aria-hidden />
                <span className="hidden md:inline">{me.data?.username}</span>
                {isAdmin ? <ShieldCheck className="hidden size-3.5 text-accent-text md:inline" aria-label="Administration" /> : null}
                <ChevronDown className="size-3.5" aria-hidden />
              </button>
            </MenuTrigger>
            <MenuContent>
              {isAdmin ? (
                <>
                  <MenuItem icon={<Settings2 className="size-4" aria-hidden />} onSelect={() => navigate('/einrichtung')}>
                    Einrichtung
                  </MenuItem>
                  <MenuItem icon={<UsersRound className="size-4" aria-hidden />} onSelect={() => navigate('/benutzer')}>
                    Benutzer
                  </MenuItem>
                </>
              ) : null}
              <MenuItem icon={<KeyRound className="size-4" aria-hidden />} onSelect={() => setPwOpen(true)}>
                Passwort ändern
              </MenuItem>
              <MenuSeparator />
              <MenuItem icon={<LogOut className="size-4" aria-hidden />} onSelect={() => logout.mutate()}>
                Abmelden
              </MenuItem>
            </MenuContent>
          </Menu>
        </div>
      </header>
      <div id="hauptinhalt" className="min-h-0 flex-1" tabIndex={-1}>
        <Outlet />
      </div>
      <BottomPlayer alwaysVisible={!!inProject} />
      <ChangePasswordDialog open={pwOpen} onOpenChange={setPwOpen} />
    </div>
  )
}
