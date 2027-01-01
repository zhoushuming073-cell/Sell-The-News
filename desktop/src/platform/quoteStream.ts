import { listen } from '@tauri-apps/api/event'

export type QuoteChannel = 'stn:stock-quote' | 'stn:macro-quote'

// Install listeners before subscribing. Invocations can synchronously return
// a cached snapshot from the long-lived calendar worker.
export async function watchQuotes<T>(
  channel: QuoteChannel,
  onQuote: (data: T) => void,
): Promise<() => void> {
  return listen<T>(channel, (event) => onQuote(event.payload))
}
