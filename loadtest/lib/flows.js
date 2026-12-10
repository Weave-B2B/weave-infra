import { sleep } from 'k6'
import { request, id } from './http.js'
import { smoke } from './config.js'

// 프로젝트·변경 요청 목록을 조회한다.
export function listView(token, projectId) {
  request('GET', '/api/v1/projects?scope=ALL&page=0&size=100', token)
  request('GET', '/api/v1/change-requests?page=0&size=100&sort=NEWEST', token)
  request('GET', `/api/v1/projects/${id(projectId)}/change-requests`, token)
}

// AI 분석 진행 상태를 사용자 화면처럼 조회한다.
export function waitView(token, projectId, changeRequestId) {
  for (let attempt = 0; attempt < 5; attempt += 1) {
    request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/orchestrations/status`, token)
    sleep(smoke() ? 1 : 3)
  }
}

// 변경 요청과 검토 화면을 조회한다.
export function changeRequestView(token, projectId, targets) {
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
export function projectView(token, projectId) {
  request('GET', `/api/v1/projects/${id(projectId)}`, token)
  request('GET', `/api/v1/projects/${id(projectId)}/access`, token)
  request('GET', `/api/v1/projects/${id(projectId)}/baselines/current`, token)
  request('GET', `/api/v1/projects/${id(projectId)}/documents?page=0&size=100`, token)
}

// 내 화면을 조회한다.
export function meView(token) {
  request('GET', '/api/v1/users/me', token)
}

// 새 사용자가 들어오자마자 보는 화면을 조회한다.
export function arrivalView(token, projectId) {
  meView(token)
  request('GET', '/api/v1/projects?scope=ALL&page=0&size=100', token)
  request('GET', '/api/v1/change-requests?page=0&size=100&sort=NEWEST', token)
}

// A와 같은 비율로 일반 사용자 동작을 실행한다.
export function generalFlow(token, targets) {
  const chance = Math.random() * 100
  if (chance < 35) listView(token, targets.aiProjectId)
  else if (chance < 55 && targets.changeRequestIds.length) {
    const index = Math.floor(Math.random() * targets.changeRequestIds.length)
    waitView(token, targets.aiProjectId, targets.changeRequestIds[index])
  }
  else if (chance < 75 && targets.changeRequestIds.length) changeRequestView(token, targets.aiProjectId, targets)
  else if (chance < 90) projectView(token, targets.aiProjectId)
  else meView(token)
}

// 사람처럼 다음 동작까지 쉰다.
export function thinkTime() {
  sleep(smoke() ? 1 : 3 + Math.random() * 5)
}
