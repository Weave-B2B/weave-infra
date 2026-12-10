import { throughputThresholds, smokeConfig, stages, ids } from './lib/config.js'
import { request, login, id } from './lib/http.js'
import { collectTargets, requireTargets } from './lib/targets.js'

const smokeSettings = smokeConfig()
const fStages = smokeSettings.enabled ? smokeSettings.stages : stages(__ENV.F_STAGES, [
  { target: 5, duration: '3m' }, { target: 10, duration: '30s' },
  { target: 10, duration: '3m' }, { target: 15, duration: '30s' },
  { target: 15, duration: '3m' }, { target: 20, duration: '30s' },
  { target: 20, duration: '3m' }, { target: 30, duration: '30s' },
  { target: 30, duration: '3m' }, { target: 40, duration: '30s' },
  { target: 40, duration: '3m' }, { target: 60, duration: '30s' },
  { target: 60, duration: '3m' }, { target: 80, duration: '30s' },
  { target: 80, duration: '3m' },
])

export const options = {
  thresholds: throughputThresholds,
  scenarios: {
    throughput: {
      executor: 'ramping-arrival-rate',
      startRate: smokeSettings.enabled ? 1 : 5,
      timeUnit: '1s',
      preAllocatedVUs: smokeSettings.enabled ? smokeSettings.preAllocatedVUs : 10,
      maxVUs: smokeSettings.enabled ? smokeSettings.maxVUs : 300,
      stages: fStages,
    },
  },
}

function durationSeconds(duration) {
  const match = /^([0-9]+(?:\.[0-9]+)?)(ms|s|m|h)$/.exec(duration)
  if (!match) throw new Error(`F_STAGES duration 형식이 잘못되었습니다: ${duration}`)
  const units = { ms: 0.001, s: 1, m: 60, h: 3600 }
  return Number(match[1]) * units[match[2]]
}

// 실제 대상 목록을 모으고, 대상이 필요한 API를 검증한다.
export function setup() {
  const totalSeconds = fStages.reduce((total, stage) => total + durationSeconds(stage.duration), 0)
  if (totalSeconds > 50 * 60) {
    throw new Error('토큰이 1시간이면 만료되므로 F는 API 하나당 50분 안에 끝나게 F_STAGES를 나눠 돌린다')
  }
  const session = login()
  const targets = collectTargets(session, ids.aiProjectId)
  const api = __ENV.F_API || 'projects'
  requireTargets(targets, api)
  return { ...ids, ...targets, session }
}

// 상태 API를 사용자 화면처럼 호출한다.
function orchestrationStatus(token, projectId, changeRequestId) {
  request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/orchestrations/status`, token)
}

// 변경 요청 목록을 조회한다.
function changeRequests(token) {
  request('GET', '/api/v1/change-requests?page=0&size=100&sort=NEWEST', token)
}

// 변경 요청 열람 처리를 기록한다.
function view(token, projectId, changeRequestId) {
  request('PUT', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/view`, token)
}

// 프로젝트 목록을 조회한다.
function projects(token) {
  request('GET', '/api/v1/projects?scope=ALL&page=0&size=100', token)
}

export default function (data) {
  const api = __ENV.F_API || 'projects'
  const targetIndex = Math.floor(Math.random() * data.changeRequestIds.length)
  const changeRequestId = data.changeRequestIds[targetIndex]
  if (api === 'orchestration-status') orchestrationStatus(data.session, data.aiProjectId, changeRequestId)
  else if (api === 'change-requests') changeRequests(data.session)
  else if (api === 'view') view(data.session, data.aiProjectId, changeRequestId)
  else projects(data.session)
}
