import { smokeConfig, stages, ids } from './lib/config.js'
import { tokenFor } from './lib/http.js'
import { collectTargets } from './lib/targets.js'
import { arrivalView, generalFlow, thinkTime } from './lib/flows.js'
import { stagePlan, stageThresholds, tagStage } from './lib/stage.js'

const smokeSettings = smokeConfig()
const startVUs = smokeSettings.enabled ? smokeSettings.startVUs : 5
const eStages = smokeSettings.enabled ? smokeSettings.stages : stages(__ENV.E_STAGES, [
  { target: 5, duration: '2m' },
  { target: 40, duration: '10s' },
  { target: 40, duration: '3m' }, { target: 5, duration: '10s' },
  { target: 5, duration: '10m' },
])
// 유지 구간 이름: p1_5 = 몰리기 전 5명, p2_40 = 몰린 40명, p3_5 = 몰림이 끝난 뒤 5명
const plan = stagePlan(eStages, startVUs)

export const options = {
  setupTimeout: '10m',
  noCookiesReset: true,
  thresholds: {
    // 합격 기준은 설계대로 5xx 1% 이하만. 단계별 p95는 비교용으로 찍기만 한다.
    'server_errors{scenario:spike}': ['rate<=0.01'],
    ...stageThresholds('spike', plan, 'p(95)>=0', 'rate<=0.01'),
  },
  scenarios: {
    spike: {
      executor: 'ramping-vus',
      startVUs,
      stages: eStages,
      gracefulRampDown: '30s',
    },
  },
}

const sessions = {}

// 준비된 변경 요청과 검토 항목을 모은다.
export function setup() {
  if (smokeSettings.enabled || plan.length < 3) {
    console.log('E 단계 예정: 스모크이거나 단계를 바꿔서 시각 안내 없음')
  } else {
    // setup이 끝난 뒤 시작하므로 실제 시각은 몇 초 늦을 수 있다. 정확한 값은 CSV의 stage 태그로 본다.
    const baselineEnd = new Date(Date.now() + plan[0].to * 1000)
    const spikeEnd = new Date(Date.now() + plan[2].to * 1000)
    console.log(`E 단계 예정: 기준 구간 끝(몰림 시작)=${baselineEnd.toISOString()}, 몰림 끝=${spikeEnd.toISOString()}`)
  }
  const state = {}
  const token = tokenFor(state)
  const targets = collectTargets(token, ids.aiProjectId)
  if (!targets.changeRequestIds.length) throw new Error('E에 필요한 완료된 변경 요청이 없습니다.')
  return { ...ids, ...targets }
}

export default function (targets) {
  tagStage(plan)
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  if (!state.arrivalCompleted) {
    arrivalView(token, targets.aiProjectId)
    state.arrivalCompleted = true
  } else generalFlow(token, targets)
  thinkTime()
}
