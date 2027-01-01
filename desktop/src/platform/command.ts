import { invoke } from '@tauri-apps/api/core'

/** Stable command domains exposed by the desktop shell. */
export type CommandDomain = 'research' | 'lab' | 'reversal' | 'app'

export class CommandError extends Error {
  readonly domain: CommandDomain
  readonly operation: string
  readonly cause: unknown

  constructor(domain: CommandDomain, operation: string, cause: unknown) {
    const message = cause instanceof Error ? cause.message : String(cause || '未知错误')
    super(message)
    this.name = 'CommandError'
    this.domain = domain
    this.operation = operation
    this.cause = cause
  }
}

/**
 * Single invocation boundary for renderer-to-native calls.
 * It preserves the existing Tauri payload shape while giving every caller
 * the same error type and operation context.
 */
export async function command<T>(
  domain: CommandDomain,
  operation: string,
  data: object = {},
): Promise<T> {
  try {
    if (domain === 'app') return await invoke<T>(operation, data as Record<string, unknown>)
    return await invoke<T>(domain, { op: operation, data })
  } catch (error) {
    throw new CommandError(domain, operation, error)
  }
}

export function messageOf(error: unknown, fallback = '操作失败') {
  return error instanceof CommandError || error instanceof Error
    ? error.message || fallback
    : String(error || fallback)
}
