import exec from 'k6/execution'
import { aiSentences, runAiJob } from './lib/aijob.js'
import { aiThresholds, ids, smoke, thresholds } from './lib/config.js'
import { request, tokenFor, id } from './lib/http.js'
import { generalFlow, thinkTime } from './lib/flows.js'
import { collectTargets } from './lib/targets.js'

const sessions = {}

export const options = {
  noCookiesReset: true,
  thresholds: { ...thresholds, ...aiThresholds },
  scenarios: {
    general: { executor: 'ramping-vus', startVUs: smoke() ? 1 : 20, stages: smoke() ? [{ target: 1, duration: '1m' }] : [{ target: 20, duration: '20m' }], tags: { scenario: 'general' } },
    ai: { executor: 'shared-iterations', vus: smoke() ? 1 : 2, iterations: smoke() ? 1 : Number(__ENV.H_COUNT || 20), maxDuration: '20m', tags: { scenario: 'ai' } },
  },
}

function createChangeRequest(projectId, token, text) {
  return request('POST', `/api/v1/projects/${id(projectId)}/change-requests`, token, { title: text.slice(0, 80), originalText: text, channel: 'EMAIL', requester: '고객 담당자', receivedAt: new Date().toISOString(), priority: 'NORMAL', fileObjectIds: [] }, { tags: { kind: 'user' } })
}

export function setup() {
  const state = {}
  const token = tokenFor(state)
  const targets = collectTargets(token, ids.aiProjectId)
  return { aiProjectId: ids.aiProjectId, targets }
}

export default function (data) {
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  if (exec.scenario.name === 'ai') {
    const text = aiSentences[exec.scenario.iterationInTest % aiSentences.length]
    const response = createChangeRequest(data.aiProjectId, token, text)
    const changeRequestId = response.json('changeRequestId')
    if (changeRequestId) runAiJob(data.aiProjectId, changeRequestId, token, 'H')
    return
  }
  generalFlow(token, { ...ids, ...data.targets })
  thinkTime()
}
