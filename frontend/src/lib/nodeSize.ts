// Node size follows call frequency (node.call_count). Log-scaled so a few
// early calls are already visible, and capped so one hot node never dwarfs
// the graph or clips through its neighbours.
export const BASE_RADIUS = 0.55
export const MAX_RADIUS = 1.1
const GROWTH = 0.12

export function nodeRadius(callCount: number): number {
  if (callCount <= 0) return BASE_RADIUS
  return Math.min(BASE_RADIUS + GROWTH * Math.log2(1 + callCount), MAX_RADIUS)
}
