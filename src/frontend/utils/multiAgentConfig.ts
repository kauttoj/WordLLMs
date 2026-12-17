import type { MultiAgentConfig } from '@/api/types'

export function createDefaultMultiAgentConfig(): MultiAgentConfig {
  return {
    mode: 'parallel',
    maxRounds: 3,
    expertFullHistory: false,
    useExpertParallelization: true,
    experts: [
      { id: 'expert_1', name: 'Expert_1', provider: 'openai', model: '' },
      { id: 'expert_2', name: 'Expert_2', provider: 'anthropic', model: '' },
      { id: 'expert_3', name: 'Expert_3', provider: 'gemini', model: '' },
      { id: 'expert_4', name: 'Expert_4', provider: 'openai', model: '' },
    ],
    overseer: {
      id: 'overseer',
      name: 'Overseer',
      provider: 'anthropic',
      model: '',
    },
  }
}

/**
 * Load and normalize `multiAgentConfig` from localStorage.
 * Drops retired legacy keys (`operatingMode`, `formatter`) so older saved
 * profiles load cleanly without errors, fills missing boolean defaults, and
 * ensures 4 expert slots exist.
 */
export function readMultiAgentConfig(): MultiAgentConfig | null {
  const stored = localStorage.getItem('multiAgentConfig')
  if (!stored) return null

  try {
    const parsed = JSON.parse(stored) as Record<string, any>
    // Drop retired legacy collaborative mode keys if present in saved profiles
    delete parsed.operatingMode
    delete parsed.formatter

    if (parsed.useExpertParallelization === undefined) {
      parsed.useExpertParallelization = true
    }
    if (parsed.expertFullHistory === undefined) {
      parsed.expertFullHistory = false
    }
    if (!Array.isArray(parsed.experts)) {
      parsed.experts = []
    }
    while (parsed.experts.length < 4) {
      const idx = parsed.experts.length + 1
      parsed.experts.push({
        id: `expert_${idx}`,
        name: `Expert_${idx}`,
        provider: 'openai',
        model: '',
      })
    }
    return parsed as MultiAgentConfig
  } catch (error) {
    console.error('[multiAgentConfig] Error loading multi-agent config:', error)
    return null
  }
}
