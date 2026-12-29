// What the website needs to label fakes (GET /config, final review I-6). No secrets in it.
import { request } from '@/api/decisions'

export type AppConfig = {
  // Who writes the decision explanations: the FAKE draft writer (fixed sentences, no AI
  // model) or a real LLM.
  explanations_by: 'draft' | 'llm'
}

export function getConfig(): Promise<AppConfig> {
  return request<AppConfig>('/api/config')
}
