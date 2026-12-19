import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'

export type Rec = Record<string, any>

// ---- global API reachability store ----
let failures = 0
const listeners = new Set<() => void>()
function setFailures(n: number) {
  if (n !== failures) {
    failures = n
    listeners.forEach((l) => l())
  }
}
export function useApiDown(): boolean {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb)
      return () => listeners.delete(cb)
    },
    () => failures > 0,
  )
}

export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, init)
  } catch (e) {
    setFailures(failures + 1)
    throw new Error('API unreachable')
  }
  setFailures(0)
  if (!res.ok) {
    let detail = ''
    try {
      detail = JSON.stringify(await res.json())
    } catch {
      /* ignore */
    }
    throw new Error(`HTTP ${res.status} ${detail}`)
  }
  return (await res.json()) as T
}

export interface Poll<T> {
  data: T | null
  error: string | null
  loading: boolean
  reload: () => void
  updated: Date | null
}

/** Fetch `path` now and every `ms` milliseconds. Keeps the last good data on error. */
export function usePoll<T = any>(path: string | null, ms = 20000): Poll<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [updated, setUpdated] = useState<Date | null>(null)
  const [tick, setTick] = useState(0)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  useEffect(() => {
    if (!path) return
    let cancelled = false
    setLoading(true)
    const run = () =>
      api<T>(path)
        .then((d) => {
          if (cancelled) return
          setData(d)
          setError(null)
          setUpdated(new Date())
        })
        .catch((e: Error) => {
          if (!cancelled) setError(e.message)
        })
        .finally(() => {
          if (!cancelled) setLoading(false)
        })
    run()
    const id = setInterval(run, ms)
    return () => {
      cancelled = true
      clearInterval(id)
    }
  }, [path, ms, tick])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { data, error, loading, reload, updated }
}
