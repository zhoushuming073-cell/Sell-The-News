import { api } from './types'
import type { BuilderDraft, SignalCatalog } from './planBuilder'

// This reads summary metadata only. Only a confirmed submit may freeze daily signal frames.
// Share an in-flight request across screens, but never persist a stale catalog after settlement.
type Scope = BuilderDraft['signalSource']
const requests = new Map<Scope, Promise<SignalCatalog>>()
export function readCatalog(source: Scope) {
  const current = requests.get(source)
  if (current) return current
  const next = api<SignalCatalog>('channel_catalog', { signalSource: source }).finally(() =>
    requests.delete(source),
  )
  requests.set(source, next)
  return next
}
