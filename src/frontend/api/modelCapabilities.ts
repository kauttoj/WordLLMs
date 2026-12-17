/**
 * Client fetch + cache for the backend model-capabilities endpoint
 * (`GET /api/model-capabilities?provider=<p>&model=<m>`).
 *
 * Dependency order: mirrors `toolManifest.ts` — it must NOT import `./backend`
 * (circular dependency — `backend.ts` re-exports `getBackendUrl` from
 * `./config` instead, so importing from here would create a circular import).
 * Depend only on `./config` for `getBackendUrl()`.
 */

import { getBackendUrl } from './config'

export interface ModelCapability {
  provider: string
  model: string
  base_model: string | null
  supported_efforts: string[]
  default_effort: string
  source: 'override' | 'litellm' | 'inferred' | 'fallback'
  warnings: string[]
}

// Providers whose backend factory actually sends `reasoning_effort`
// (mirrors `send_effort` in src/backend/providers/base.py).
export const EFFORT_PLATFORMS: readonly string[] = ['openai', 'anthropic', 'azure', 'gemini', 'togetherai']

// Full ordered tier ladder matching `EFFORT_LADDER` in src/backend/providers/effort.py.
export const EFFORT_TIER_ORDER: readonly string[] = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']

// Conservative fallback ladder shown when the endpoint is unreachable or the
// model is unrecognized — never a silent guess at the full ladder.
export const CONSERVATIVE_EFFORTS = ['none', 'low', 'medium', 'high']

// Unconfirmed (`inferred` / `fallback`) results may come from the brief window
// before litellm finishes its async model_cost refresh at startup, so expire
// them quickly instead of pinning a stale fallback for the whole session.
const UNCONFIRMED_TTL_MS = 15_000

interface CacheEntry {
  capability: ModelCapability
  expiresAt: number
}

const cache = new Map<string, CacheEntry>()

export async function fetchEffortCapability(provider: string, model: string): Promise<ModelCapability> {
  const key = `${provider}:${model}`
  const cached = cache.get(key)
  if (cached && Date.now() < cached.expiresAt) return cached.capability

  const res = await fetch(
    `${getBackendUrl()}/api/model-capabilities?provider=${encodeURIComponent(provider)}&model=${encodeURIComponent(model)}`,
  )
  if (!res.ok) {
    throw new Error(`Failed to load model capabilities: ${res.status} ${await res.text()}`)
  }
  const capability: ModelCapability = await res.json()
  const isConfirmed = capability.source === 'litellm' || capability.source === 'override'
  cache.set(key, {
    capability,
    expiresAt: isConfirmed ? Number.POSITIVE_INFINITY : Date.now() + UNCONFIRMED_TTL_MS,
  })
  return capability
}

/** Return the dropdown effort options for a fetched capability (falling back conservatively). */
export function resolveEffortOptions(capability: ModelCapability | null | undefined): string[] {
  return capability?.supported_efforts.length ? capability.supported_efforts : CONSERVATIVE_EFFORTS
}

/**
 * Clamp a saved effort tier against a newly-fetched model capability ladder.
 * Mirrors the backend clamp in `providers/effort.py` — nearest LOWER tier first,
 * then nearest higher, then the model's default. Returns `null` when unchanged.
 */
export function clampEffortTier(current: string, capability: ModelCapability): string | null {
  const ladder = capability.supported_efforts
  if (ladder.length === 0 || ladder.includes(current)) return null

  const idx = EFFORT_TIER_ORDER.indexOf(current)
  let next = ''
  if (idx !== -1) {
    for (let i = idx - 1; i >= 0 && !next; i--) {
      if (ladder.includes(EFFORT_TIER_ORDER[i])) next = EFFORT_TIER_ORDER[i]
    }
    for (let i = idx + 1; i < EFFORT_TIER_ORDER.length && !next; i++) {
      if (ladder.includes(EFFORT_TIER_ORDER[i])) next = EFFORT_TIER_ORDER[i]
    }
  }
  return next || (ladder.includes(capability.default_effort) ? capability.default_effort : ladder[0])
}

/** Format an amber warning notice when capabilities are unconfirmed or carry override warnings. */
export function formatEffortNotice(capability: ModelCapability | null | undefined, fallbackNotice: string): string {
  if (capability === null) return fallbackNotice
  if (!capability) return ''
  if (capability.warnings.length) return capability.warnings.join(' ')
  if (capability.source === 'inferred' || capability.source === 'fallback') return fallbackNotice
  return ''
}
