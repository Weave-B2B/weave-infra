import { smokeConfig, stages, ids } from './lib/config.js'
import { tokenFor } from './lib/http.js'
import { collectTargets } from './lib/targets.js'
import { generalFlow, thinkTime } from './lib/flows.js'
import { stagePlan, stageThresholds, tagStage } from './lib/stage.js'

const smokeSettings = smokeConfig()
const startVUs = smokeSettings.enabled ? smokeSettings.startVUs : 1

// 30초 동안 올리고 그 인원으로 유지한다. 유지 구간이 있어야 "몇 명에서 깨졌나"를 읽을 수 있다.
// 20명은 10분, 나머지는 5분. 깨지면 Ctrl+C로 멈춘다 (k6는 기준이 깨져도 스스로 멈추지 않는다).
const aStages = smokeSettings.enabled ? smokeSettings.stages : stages(__ENV.A_STAGES, [
  { target: 5, duration: '30s' }, { target: 5, duration: '5m' },
  { target: 10, duration: '30s' }, { target: 10, duration: '5m' },
  { target: 20, duration: '30s' }, { target: 20, duration: '10m' },
  { target: 40, duration: '30s' }, { target: 40, duration: '5m' },
  { target: 60, duration: '30s' }, { target: 60, duration: '5m' },
  { target: 80, duration: '30s' }, { target: 80, duration: '5m' },
  { target: 100, duration: '30s' }, { target: 100, duration: '5m' },
])
// 판정에서 뺄 유지 구간 앞부분: 설계대로 20명은 앞 2분, 나머지 인원은 1분 (막 올린 직후라 흔들림)
const plan = stagePlan(aStages, startVUs, target => (smokeSettings.enabled ? 0 : target === 20 ? 120 : 60))

export const options = {
  setupTimeout: '10m',
  noCookiesReset: true,
  thresholds: stageThresholds('general', plan),
  scenarios: {
    general: {
      executor: 'ramping-vus',
      startVUs,
      stages: aStages,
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
  if (!targets.changeRequestIds.length) throw new Error('A에 필요한 완료된 변경 요청이 없습니다.')
  return { ...ids, ...targets }
}

export default function (targets) {
  tagStage(plan)
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  generalFlow(token, targets)
  thinkTime()
}
