import { smokeConfig, stages, ids } from './lib/config.js'
import { request, login, id } from './lib/http.js'
import { collectTargets, requireTargets } from './lib/targets.js'
import { durationSeconds, stagePlan, stageThresholds, tagStage } from './lib/stage.js'

const api = __ENV.F_API || 'projects'
const smokeSettings = smokeConfig()
const startRate = smokeSettings.enabled ? 1 : 5
// 프로젝트 목록 20 RPS에서 약 2.9초 지연이 겹쳐 사전 할당 50 VU로는 예정 요청을 놓쳤다.
const preAllocatedVUs = api === 'projects' ? 80 : 50

// 조회 API: 초당 5 → 80건, 각 3분 유지
const readStages = [
  { target: 5, duration: '3m' }, { target: 10, duration: '30s' },
  { target: 10, duration: '3m' }, { target: 15, duration: '30s' },
  { target: 15, duration: '3m' }, { target: 20, duration: '30s' },
  { target: 20, duration: '3m' }, { target: 30, duration: '30s' },
  { target: 30, duration: '3m' }, { target: 40, duration: '30s' },
  { target: 40, duration: '3m' }, { target: 60, duration: '30s' },
  { target: 60, duration: '3m' }, { target: 80, duration: '30s' },
  { target: 80, duration: '3m' },
]
// 쓰기 API(view)는 DB에 쓰므로 설계대로 초당 5·10·20건만, 각 3분
const writeStages = [
  { target: 5, duration: '3m' }, { target: 10, duration: '30s' },
  { target: 10, duration: '3m' }, { target: 20, duration: '30s' },
  { target: 20, duration: '3m' },
]
const fStages = smokeSettings.enabled ? smokeSettings.stages : stages(__ENV.F_STAGES, api === 'view' ? writeStages : readStages)
// 유지 구간 이름: p<순번>_<초당 건수> (예: p4_20 = 초당 20건). 설계대로 단계마다 첫 1분은 판정에서 뺀다
const plan = stagePlan(fStages, startRate, () => (smokeSettings.enabled ? 0 : 60))

export const options = {
  setupTimeout: '10m',
  thresholds: {
    ...stageThresholds('throughput', plan),
    // 예정 요청을 시작하지 못하면 해당 단계의 목표 요청률을 충족하지 못한 것으로 판정한다.
    dropped_iterations: ['count<1'],
  },
  scenarios: {
    throughput: {
      executor: 'ramping-arrival-rate',
      startRate,
      timeUnit: '1s',
      preAllocatedVUs: smokeSettings.enabled ? smokeSettings.preAllocatedVUs : preAllocatedVUs,
      maxVUs: smokeSettings.enabled ? smokeSettings.maxVUs : 300,
      stages: fStages,
    },
  },
}

// 실제 대상 목록을 모으고, 대상이 필요한 API를 검증한다.
export function setup() {
  const totalSeconds = fStages.reduce((total, stage) => total + durationSeconds(stage.duration), 0)
  if (totalSeconds > 50 * 60) {
    throw new Error('토큰이 1시간이면 만료되므로 F는 API 하나당 50분 안에 끝나게 F_STAGES를 나눠 돌린다')
  }
  const session = login()
  const targets = collectTargets(session, ids.aiProjectId)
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
  tagStage(plan)
  const targetIndex = Math.floor(Math.random() * data.changeRequestIds.length)
  const changeRequestId = data.changeRequestIds[targetIndex]
  if (api === 'orchestration-status') orchestrationStatus(data.session, data.aiProjectId, changeRequestId)
  else if (api === 'change-requests') changeRequests(data.session)
  else if (api === 'view') view(data.session, data.aiProjectId, changeRequestId)
  else projects(data.session)
}
