import { sleep } from 'k6'
import exec from 'k6/execution'
import { aiSentences, fail, runAiJob } from './lib/aijob.js'
import { aiThresholds, ids, smoke, thresholds } from './lib/config.js'
import { request, tokenFor, id } from './lib/http.js'
import { generalFlow, thinkTime } from './lib/flows.js'
import { collectTargets } from './lib/targets.js'

const sessions = {}
const H_MINUTES = 20
const AI_VUS = 2
const H_COUNT = Number(__ENV.H_COUNT || 20)
// 설계 상한: H의 AI 판정은 최대 20건 (비용·팀 공용 OpenAI 한도)
if (!Number.isInteger(H_COUNT) || H_COUNT < 1 || H_COUNT > 20) throw new Error(`H_COUNT는 1~20 정수여야 한다 (지금 ${H_COUNT})`)
// 판정을 쉬지 않고 넣으면 20건이 5~7분 만에 끝나 나머지 시간은 일반 사용자만 남는다.
// 그래서 AI 가상 사용자마다 판정 1건을 이 간격(초)에 맞춰 넣어 20분 동안 고르게 섞는다.
// 기본은 20분 × 2명 ÷ 20건 = 120초의 90% (마지막 판정이 20분 안에 끝나게 여유를 둠).
const AI_INTERVAL_SECONDS = Number(__ENV.H_AI_INTERVAL || Math.floor((H_MINUTES * 60 * AI_VUS / H_COUNT) * 0.9))

export const options = {
  setupTimeout: '10m',
  noCookiesReset: true,
  thresholds: { ...thresholds, ...aiThresholds },
  scenarios: {
    general: { executor: 'ramping-vus', startVUs: smoke() ? 1 : 20, stages: smoke() ? [{ target: 1, duration: '1m' }] : [{ target: 20, duration: `${H_MINUTES}m` }], tags: { scenario: 'general' } },
    // 마지막 판정이 끝날 때까지 기다리도록 일반 흐름보다 3분 더 둔다
    ai: { executor: 'shared-iterations', vus: smoke() ? 1 : AI_VUS, iterations: smoke() ? 1 : H_COUNT, maxDuration: `${H_MINUTES + 3}m`, tags: { scenario: 'ai' } },
  },
}

function createChangeRequest(projectId, token, text) {
  return request('POST', `/api/v1/projects/${id(projectId)}/change-requests`, token, { title: text.slice(0, 80), originalText: text, channel: 'EMAIL', requester: '고객 담당자', receivedAt: new Date().toISOString(), priority: 'NORMAL', fileObjectIds: [] }, { tags: { kind: 'user' } })
}

export function setup() {
  const state = {}
  const token = tokenFor(state)
  const targets = collectTargets(token, ids.aiProjectId)
  if (!targets.changeRequestIds.length) throw new Error('H 일반 흐름에 필요한 완료된 변경 요청이 없습니다.')
  if (!smoke()) console.log(`H AI 판정: ${H_COUNT}건, 가상 사용자 ${AI_VUS}명, 1명당 ${AI_INTERVAL_SECONDS}초에 1건`)
  return { aiProjectId: ids.aiProjectId, targets }
}

export default function (data) {
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  if (exec.scenario.name === 'ai') {
    const started = Date.now()
    const text = aiSentences[exec.scenario.iterationInTest % aiSentences.length]
    const response = createChangeRequest(data.aiProjectId, token, text)
    let changeRequestId
    try { if (response.status >= 200 && response.status < 300) changeRequestId = response.json('changeRequestId') } catch (_) { console.error('H 변경 요청 응답이 JSON이 아님') }
    // 저장 대조용: 테스트 뒤 verify/storage.js가 이 줄로 만든 변경 요청이 DB에 정확히 한 번 있는지 본다
    if (changeRequestId) console.log(`CREATED cr ${data.aiProjectId} ${changeRequestId}`)
    if (changeRequestId) runAiJob(data.aiProjectId, changeRequestId, token, 'H')
    else fail('H', '--------', 0, 0, `변경 요청 등록 실패 ${response.status}`)
    const lastRound = exec.scenario.iterationInTest >= H_COUNT - AI_VUS
    if (!smoke() && !lastRound) sleep(Math.max(0, AI_INTERVAL_SECONDS - (Date.now() - started) / 1000))
    return
  }
  generalFlow(token, { ...ids, ...data.targets })
  thinkTime()
}
