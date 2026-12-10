import { check } from 'k6'
import { request, id, wait } from './http.js'

export function judgeStatus(status, readySince) {
  const s = String(status || '').toLowerCase()
  if (['running', 'ready'].includes(s)) return s === 'ready' && readySince && Date.now() - readySince > 10 * 60 * 1000 ? 'failed' : 'continue'
  if (['waiting_final_review', 'completed'].includes(s)) return 'done'
  if (s === 'waiting_input') return 'question'
  if (s === 'waiting') return 'hold'
  if (s === 'error') return 'failed'
  return 'failed'
}
export function waitOrchestration(projectId, changeRequestId, token, limit = 10 * 60 * 1000) {
  const started = Date.now(); let readySince = null
  while (Date.now() - started < limit) {
    const r = request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/orchestrations/status`, token)
    check(r, { '오케스트레이션 상태 조회': x => x.status === 200 })
    const v = r.json(); if (v.status === 'ready' && !readySince) readySince = Date.now()
    const result = judgeStatus(v.status, readySince)
    if (result !== 'continue') return { result, view: v }
    wait(3)
  }
  return { result: 'failed', view: null }
}
