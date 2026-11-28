import { useSyncExternalStore } from 'react'

// Minimal history router so that every screen has a real, refreshable URL.

const listeners = new Set<() => void>()

function subscribe(listener: () => void) {
  listeners.add(listener)
  window.addEventListener('popstate', listener)
  return () => {
    listeners.delete(listener)
    window.removeEventListener('popstate', listener)
  }
}

export function navigate(to: string, { replace = false } = {}) {
  if (replace) window.history.replaceState(null, '', to)
  else window.history.pushState(null, '', to)
  listeners.forEach((listener) => listener())
}

export function usePath(): string {
  return useSyncExternalStore(subscribe, () => window.location.pathname)
}

export function matchCase(path: string): string | null {
  const found = /^\/cases\/([^/]+)\/?$/.exec(path)
  return found ? decodeURIComponent(found[1]) : null
}
