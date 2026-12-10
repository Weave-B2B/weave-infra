import { thresholds, smokeConfig, stages, ids } from './lib/config.js'
import { tokenFor } from './lib/http.js'
import { collectTargets } from './lib/targets.js'
import { generalFlow, thinkTime } from './lib/flows.js'

const smokeSettings = smokeConfig()

export const options = {
  noCookiesReset: true,
  thresholds,
  scenarios: {
    general: {
      executor: 'ramping-vus',
      startVUs: smokeSettings.enabled ? smokeSettings.startVUs : 1,
      stages: smokeSettings.enabled ? smokeSettings.stages : stages(__ENV.A_STAGES, [
        { target: 5, duration: '5m' }, { target: 10, duration: '5m' },
        { target: 20, duration: '10m' }, { target: 40, duration: '5m' },
        { target: 60, duration: '5m' }, { target: 80, duration: '5m' },
        { target: 100, duration: '5m' },
      ]),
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
  if (!targets.changeRequestIds.length) console.warn('완료된 변경 요청이 없어 A의 관련 조회를 건너뜁니다.')
  return { ...ids, ...targets }
}

export default function (targets) {
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  generalFlow(token, targets)
  thinkTime()
}
