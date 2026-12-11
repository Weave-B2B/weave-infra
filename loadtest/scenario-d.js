import exec from 'k6/execution'
import { reviewThresholds, smoke, ids, reviewSeconds, reviewFailures } from './lib/config.js'
import { request, tokenFor, id, wait } from './lib/http.js'

const sessions = {}

const stageFiles = {
  1: [['CTR-A-001-v1.0.pdf', 'SOW-A-001-v1.0.pdf', 'FSP-A-001-v1.0.pdf', 'QUO-A-001-v1.0.pdf', 'CO-A-001-v1.0.pdf']],
  2: [['v01-', 'v04-'], ['v06-', 'v07-', 'v08-', 'v09-', 'v10-'], ['long-30p-01.pdf'], ['long-30p-01.pdf', 'v01-', 'v02-', 'v03-', 'v04-', 'v05-', 'v06-', 'v07-', 'v08-', 'v09-']],
  3: [['v01-', 'v02-', 'v03-', 'v04-', 'v05-'], ['v06-', 'v07-', 'v08-', 'v09-', 'v10-']],
}

const stage = Number(__ENV.D_STAGE || 1)
const stageIterations = { 1: 3, 2: 4, 3: 2 }

function project(stage) {
  return stage === 1 ? ids.aiProjectId : __ENV.D_PROJECT_ID || ids.indexProjectIds[1]
}

function findVersion(rows, needle) {
  const matches = rows.filter(item => {
    const title = String(item.documentTitle || '')
    return needle.endsWith('-') ? title.startsWith(needle) : title === needle
  })
  if (matches.length !== 1) {
    throw new Error(`문서 파일 매칭이 ${matches.length === 1 ? '유일하지 않습니다' : '없습니다'}: ${needle}`)
  }
  return matches[0].latestVersion?.documentVersionId
}

function collectVersions(rows, names) {
  return names.flatMap(name => {
    const version = findVersion(rows, name)
    if (!version) throw new Error(`문서 버전을 찾지 못했습니다: ${name}`)
    return [version]
  })
}

function runReview(data, token, versions) {
  const started = Date.now()
  const log = (reviewId, status) => console.log(`D ${String(reviewId || '--------').slice(0, 8)} ${Math.round((Date.now() - started) / 1000)}s ${status} docs=${versions.length}`)
  const created = request('POST', `/api/v1/projects/${id(data.projectId)}/document-reviews`, token, { documentVersionIds: versions, asOf: null, force: true }, { tags: { kind: 'user' } })
  if (created.status < 200 || created.status >= 300) {
    reviewFailures.add(1)
    log('', `CREATE_FAILED_${created.status}`)
    return
  }
  let reviewId
  try { reviewId = created.json('documentReviewId') } catch (_) { log('', 'CREATE_INVALID_JSON') }
  if (!reviewId) {
    reviewFailures.add(1)
    log('', 'CREATE_FAILED_NO_ID')
    return
  }
  let status = 'QUEUED'
  while (Date.now() - started < 15 * 60 * 1000 && status === 'QUEUED') {
    const response = request('GET', `/api/v1/projects/${id(data.projectId)}/document-reviews/${id(reviewId)}`, token, undefined, { tags: { purpose: 'measure' } })
    try {
      if (response.status !== 200) throw new Error(`HTTP_${response.status}`)
      status = String(response.json('status') || '').toUpperCase()
    } catch (error) {
      reviewFailures.add(1)
      log(reviewId, `STATUS_FAILED_${error.message}`)
      return
    }
    if (status === 'QUEUED') wait(3)
  }
  if (status === 'QUEUED') status = 'TIMEOUT'
  if (status === 'COMPLETED') reviewSeconds.add(Date.now() - started)
  else reviewFailures.add(1)
  log(reviewId, status || 'UNKNOWN')
}

export const options = {
  thresholds: reviewThresholds,
  scenarios: { review: { executor: 'shared-iterations', vus: smoke() ? 1 : Number(__ENV.D_VUS || (stage === 3 ? 2 : 1)), iterations: smoke() ? 1 : stageIterations[stage], maxDuration: '30m' },
  },
}

export function setup() {
  const state = {}
  const token = tokenFor(state)
  const rows = []
  let page = 0
  let totalPages = 1
  do {
    const response = request('GET', `/api/v1/projects/${id(project(stage))}/documents?page=${page}&size=100`, token)
    const body = response.json()
    rows.push(...(Array.isArray(body) ? body : body.content || body.items || []))
    totalPages = Number(body?.totalPages || 1)
    page += 1
  } while (page < totalPages)
  const values = stageFiles[stage].map(names => collectVersions(rows, names))
  const oversized = values.findIndex(versions => versions.length > 10)
  if (oversized !== -1) {
    throw new Error(`문서 검토 조합 ${oversized + 1}의 문서 수가 최대 허용 수(10개)를 초과했습니다: ${values[oversized].length}개`)
  }
  return { projectId: project(stage), values }
}

export default function (data) {
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  runReview(data, token, data.values[exec.scenario.iterationInTest % data.values.length])
}
