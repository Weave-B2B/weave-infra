import { check } from 'k6'
import exec from 'k6/execution'
import { aiSentences, fail, runAiJob } from './lib/aijob.js'
import { aiThresholds, ids, smoke } from './lib/config.js'
import { request, tokenFor, id } from './lib/http.js'

const sessions = {}

export const options = {
  thresholds: aiThresholds,
  scenarios: {
    ai: {
      executor: 'shared-iterations',
      vus: smoke() ? 1 : Number(__ENV.B_CONCURRENCY || 2),
      iterations: smoke() ? 1 : Number(__ENV.B_COUNT || 25),
      // 25건 × 1건 최대 60초 ÷ 동시 2건 ≈ 13분이라 15분은 빠듯하다. 시간을 넘으면 남은 판정이 조용히 빠진다
      maxDuration: __ENV.B_MAX_DURATION || '30m',
    },
  },
}

function createChangeRequest(projectId, token, text) {
  const body = { title: text.slice(0, 80), originalText: text, channel: 'EMAIL', requester: '고객 담당자', receivedAt: new Date().toISOString(), priority: 'NORMAL', fileObjectIds: [] }
  return request('POST', `/api/v1/projects/${id(projectId)}/change-requests`, token, body, { tags: { kind: 'user' } })
}

export function setup() {
  return { projectId: ids.aiProjectId }
}

export default function (data) {
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  const text = aiSentences[exec.scenario.iterationInTest % aiSentences.length]
  const response = createChangeRequest(data.projectId, token, text)
  check(response, { 'change request created': result => result.status >= 200 && result.status < 300 })
  let changeRequestId
  try { if (response.status >= 200 && response.status < 300) changeRequestId = response.json('changeRequestId') } catch (_) { console.error('B 변경 요청 응답이 JSON이 아님') }
  // 저장 대조용: 테스트 뒤 verify/storage.js가 이 줄로 만든 변경 요청이 DB에 정확히 한 번 있는지 본다
  if (changeRequestId) console.log(`CREATED cr ${data.projectId} ${changeRequestId}`)
  if (changeRequestId) runAiJob(data.projectId, changeRequestId, token, 'B')
    else fail('B', '--------', 0, 0, `변경 요청 등록 실패 ${response.status}`)
}
