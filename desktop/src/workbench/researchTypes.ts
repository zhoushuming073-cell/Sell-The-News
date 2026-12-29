/** The host injects the selected symbol and ET cutoff at the IPC boundary. */
export type ResearchProps = {
  symbol: string
  at: string
  request: <T>(params: Record<string, unknown>) => Promise<T>
}
