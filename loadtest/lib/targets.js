import { request, id } from './http.js'

const targetStatuses = new Set(
  (__ENV.TARGET_STATUSES || 'waiting_final_review,completed')
    .split(',')
    .map(status => status.trim().toLowerCase())
    .filter(Boolean),
)

// A·F가 함께 사용할 변경 요청 대상 목록을 수집한다.
export function collectTargets(token, projectId) {
  const changeRequests = []
  for (let page = 0; ; page += 1) {
    const list = request('GET', `/api/v1/projects/${id(projectId)}/change-requests?page=${page}&size=100`, token)
    if (list.status !== 200) throw new Error(`대상 목록 조회 실패: ${list.status}`)
    const rows = list.json()
    const items = Array.isArray(rows) ? rows : rows.items
    if (!Array.isArray(items)) throw new Error('대상 목록 응답 형식 오류')
    changeRequests.push(...items)
    if (Array.isArray(rows) || !rows.hasNext) break
    if (page >= 999) throw new Error('대상 목록 페이지 제한 초과')
  }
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
