import { thresholds, smokeConfig, stages, ids } from './lib/config.js'
import { tokenFor } from './lib/http.js'
import { collectTargets } from './lib/targets.js'
import { arrivalView, generalFlow, thinkTime } from './lib/flows.js'

const smokeSettings = smokeConfig()

export const options = {
  noCookiesReset: true,
  thresholds,
  scenarios: {
    spike: {
      executor: 'ramping-vus',
      startVUs: smokeSettings.enabled ? smokeSettings.startVUs : 5,
      stages: smokeSettings.enabled ? smokeSettings.stages : stages(__ENV.E_STAGES, [
        { target: 5, duration: '2m' },
        { target: 40, duration: '10s' },
        { target: 40, duration: '3m' }, { target: 5, duration: '10s' },
        { target: 5, duration: '10m' },
      ]),
      gracefulRampDown: '30s',
    },
  },
}

const sessions = {}

// 준비된 변경 요청과 검토 항목을 모은다.
export function setup() {
  if (smokeSettings.enabled) {
    console.log('E 단계 예정: 스모크라 단계 없음')
  } else {
    const baselineEnd = new Date(Date.now() + 2 * 60 * 1000)
    const spikeEnd = new Date(baselineEnd.getTime() + 10 * 1000 + 3 * 60 * 1000)
    console.log(`E 단계 예정: 기준 구간 끝(몰림 시작)=${baselineEnd.toISOString()}, 몰림 끝=${spikeEnd.toISOString()}`)
  }
  const state = {}
  const token = tokenFor(state)
  const targets = collectTargets(token, ids.aiProjectId)
  if (!targets.changeRequestIds.length) console.warn('완료된 변경 요청이 없어 E의 관련 조회를 건너뜁니다.')
  return { ...ids, ...targets }
}

export default function (targets) {
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  if (!state.arrivalCompleted) {
    arrivalView(token, targets.aiProjectId)
    state.arrivalCompleted = true
  } else generalFlow(token, targets)
  thinkTime()
}
