import { useEffect } from 'react'
import { invoke } from '@tauri-apps/api/core'

// Data ingestion and the daily watch pool must outlive workspace navigation.
export function useBackground() {
  useEffect(() => {
    if ((import.meta as ImportMeta & { env: Record<string, string> }).env.VITE_REVERSAL_PREVIEW) return
    function start() {
      invoke('research', { op: 'calendar_start', data: {} }).catch(() => {})
      if (localStorage.getItem('newsPaused') !== '1')
        invoke('research', { op: 'start', data: {} }).catch(() => {})
    }
    start()
    const timer = setInterval(start, 30000)
    return () => clearInterval(timer)
  }, [])
  useEffect(() => {
    if (import.meta.env.VITE_REVERSAL_PREVIEW) return
    let stopped = false
    let timer = 0
    const tick = async () => {
      try {
        const run = (op: string) => invoke('reversal', { data: { version: 7, op, manual: false } })
        await run('tick')
        await run('train')
      } catch {
        /* Failed work leaves the last verified generation intact. */
      } finally {
        if (!stopped) window.dispatchEvent(new Event('channels-updated'))
      }
      if (!stopped) timer = window.setTimeout(tick, 30 * 60_000)
    }
    timer = window.setTimeout(tick, 15_000)
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [])
}
