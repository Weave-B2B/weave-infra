import { request, id } from './http.js'

const targetStatuses = new Set(
  (__ENV.TARGET_STATUSES || 'waiting_final_review,completed')
    .split(',')
    .map(status => status.trim().toLowerCase())
    .filter(Boolean),
)

// A·F가 함께 사용할 변경 요청 대상 목록을 수집한다.
export function collectTargets(token, projectId) {
  const list = request('GET', `/api/v1/projects/${id(projectId)}/change-requests?page=0&size=100`, token)
  const rows = list.json()
  const changeRequests = Array.isArray(rows) ? rows : rows.items || []
  const result = { changeRequestIds: [], reviewVersionIds: [], requestItemIds: [] }
  const statusCounts = new Map([...targetStatuses].map(status => [status, 0]))
  let skipped = 0
  for (const row of changeRequests) {
    const changeRequestId = row.changeRequestId
    if (!changeRequestId) {
      skipped += 1
      continue
    }
    const statusResponse = request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/orchestrations/status`, token)
    if (statusResponse.status === 404) {
      skipped += 1
      continue
    }
    const status = statusResponse.json('status')
    const normalizedStatus = String(status || '').toLowerCase()
    statusCounts.set(normalizedStatus, (statusCounts.get(normalizedStatus) || 0) + 1)
    if (!targetStatuses.has(normalizedStatus)) {
      skipped += 1
      continue
    }
    const detail = request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}`, token).json()
    const reviewVersionId = detail.reviewVersionId
    if (!reviewVersionId) {
      skipped += 1
      continue
    }
    const review = request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/review-versions/${id(reviewVersionId)}`, token).json()
    result.changeRequestIds.push(changeRequestId)
    result.reviewVersionIds.push(reviewVersionId)
    for (const item of Array.isArray(review.items) ? review.items : []) {
      if (item.requestItemId) result.requestItemIds.push(item.requestItemId)
    }
  }
  const statusSummary = [...statusCounts.entries()].map(([status, count]) => `${status} ${count}`).join(', ')
  console.log(`대상 수집: ${statusSummary || '상태 없음'}, 건너뜀 ${skipped}`)
  return result
}

export function requireTargets(targets, api) {
  if (['orchestration-status', 'view'].includes(api) && !targets.changeRequestIds.length) {
    throw new Error(`F_API=${api}에 사용할 변경 요청 대상이 없습니다.`)
  }
}
