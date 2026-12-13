import { smokeConfig, stages, ids } from './lib/config.js'
import { tokenFor } from './lib/http.js'
import { collectTargets } from './lib/targets.js'
import { generalFlow, thinkTime } from './lib/flows.js'

const smokeSettings = smokeConfig()
const sustainedThresholds = {
  'http_req_duration{scenario:sustained}': [{ threshold: 'p(95)<=700', abortOnFail: true, delayAbortEval: '2m' }],
  'server_errors{scenario:sustained}': [{ threshold: 'rate<=0.01', abortOnFail: true, delayAbortEval: '2m' }],
}

export const options = {
  setupTimeout: '10m',
  noCookiesReset: true,
  thresholds: sustainedThresholds,
  scenarios: {
    sustained: {
      executor: 'ramping-vus',
      startVUs: smokeSettings.enabled ? smokeSettings.startVUs : 20,
      stages: smokeSettings.enabled ? smokeSettings.stages : stages(__ENV.G_STAGES, [{ target: 20, duration: __ENV.G_DURATION || '30m' }]),
      gracefulRampDown: '30s',
    },
  },
}

const sessions = {}

// 준비된 변경 요청과 검토 항목을 모은다.
export function setup() {
  const state = {}
  const token = tokenFor(state)
  const targets = collectTargets(token, ids.aiProjectId)
  if (!targets.changeRequestIds.length) throw new Error('G에 필요한 완료된 변경 요청이 없습니다.')
  return { ...ids, ...targets }
}

export default function (targets) {
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  generalFlow(token, targets)
  thinkTime()
}
