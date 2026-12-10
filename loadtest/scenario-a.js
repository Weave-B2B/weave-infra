import { sleep } from 'k6'
import { thresholds, smoke, stages, ids } from './lib/config.js'
import { request, tokenFor, id } from './lib/http.js'
import { collectTargets } from './lib/targets.js'

export const options = {
  noCookiesReset: true,
  thresholds,
  scenarios: {
    general: {
      executor: 'ramping-vus',
      startVUs: 1,
      stages: smoke() ? [{ target: 1, duration: '1m' }] : stages(__ENV.A_STAGES, [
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

// 프로젝트·변경 요청 목록을 조회한다.
function listView(token, projectId) {
  request('GET', '/api/v1/projects?scope=ALL&page=0&size=100', token)
  request('GET', '/api/v1/change-requests?page=0&size=100&sort=NEWEST', token)
  request('GET', `/api/v1/projects/${id(projectId)}/change-requests`, token)
}

// AI 분석 진행 상태를 사용자 화면처럼 조회한다.
function waitView(token, projectId, changeRequestId) {
  for (let attempt = 0; attempt < 5; attempt += 1) {
    request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/orchestrations/status`, token)
    sleep(smoke() ? 1 : 3)
  }
}

// 변경 요청과 검토 화면을 조회한다.
function changeRequestView(token, projectId, targets) {
  const index = Math.floor(Math.random() * targets.changeRequestIds.length)
  const changeRequestId = targets.changeRequestIds[index]
  const reviewVersionId = targets.reviewVersionIds[index]
  const requestItemId = targets.requestItemIds[Math.floor(Math.random() * targets.requestItemIds.length)]
  request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}`, token)
  if (reviewVersionId) request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/review-versions/${id(reviewVersionId)}`, token)
  if (requestItemId) request('GET', `/api/v1/projects/${id(projectId)}/request-items/${id(requestItemId)}/judgments`, token)
  request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/scope-analysis`, token)
}

// 프로젝트 상세 화면을 조회한다.
function projectView(token, projectId) {
  request('GET', `/api/v1/projects/${id(projectId)}`, token)
  request('GET', `/api/v1/projects/${id(projectId)}/access`, token)
  request('GET', `/api/v1/projects/${id(projectId)}/baselines/current`, token)
  request('GET', `/api/v1/projects/${id(projectId)}/documents?page=0&size=100`, token)
}

// 내 화면을 조회한다.
function meView(token) {
  request('GET', '/api/v1/users/me', token)
}

export default function (targets) {
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  const chance = Math.random() * 100
  if (chance < 35) listView(token, targets.aiProjectId)
  else if (chance < 55 && targets.changeRequestIds.length) {
    const index = Math.floor(Math.random() * targets.changeRequestIds.length)
    waitView(token, targets.aiProjectId, targets.changeRequestIds[index])
  }
  else if (chance < 75 && targets.changeRequestIds.length) changeRequestView(token, targets.aiProjectId, targets)
  else if (chance < 90) projectView(token, targets.aiProjectId)
  else meView(token)
  sleep(smoke() ? 1 : 3 + Math.random() * 5)
}
