// 테스트 뒤 저장 대조: 만든 수 = 저장 수, 유실·중복·다른 곳 저장 0건 (설계 공통 기준)
// B·H·C가 로그에 남긴 "CREATED" 줄을 모아 넘긴다.
//   grep -h "CREATED " results/*.log | sed 's/.*CREATED /CREATED /; s/".*//' > results/created.txt
//   k6 run -e CREATED_FILE="$PWD/results/created.txt" verify/storage.js

import { Counter } from 'k6/metrics'
import { login, request, id } from '../lib/http.js'

const createdFile = __ENV.CREATED_FILE || ''
if (!createdFile) throw new Error('CREATED_FILE(절대 경로)가 필요하다')

// "CREATED cr <프로젝트 ID> <변경 요청 ID>" / "CREATED doc <프로젝트 ID> <문서 ID>"
const uuid = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const pattern = new RegExp(`CREATED (cr|doc) (${uuid}) (${uuid})`)
const created = open(createdFile).split(/\r?\n/).map(line => pattern.exec(line)).filter(Boolean)
  .map(([, kind, projectId, itemId]) => ({ kind, projectId, itemId }))

const missing = new Counter('storage_missing')
const duplicates = new Counter('storage_duplicates')
const wrongPlace = new Counter('storage_wrong_place')

export const options = {
  scenarios: { verify: { executor: 'shared-iterations', vus: 1, iterations: 1 } },
  thresholds: {
    storage_missing: ['count<1'],
    storage_duplicates: ['count<1'],
    storage_wrong_place: ['count<1'],
  },
}

// 프로젝트의 변경 요청 전부 (100개씩 나눠 받음)
function changeRequests(session, projectId) {
  const rows = []
  for (let page = 0; ; page += 1) {
    const body = request('GET', `/api/v1/projects/${id(projectId)}/change-requests?page=${page}&size=100`, session).json()
    rows.push(...(body.items || []))
    if (!body.hasNext) return rows
  }
}

// 프로젝트의 문서 전부 (100개씩 나눠 받음)
function documents(session, projectId) {
  const rows = []
  for (let page = 0; ; page += 1) {
    const body = request('GET', `/api/v1/projects/${id(projectId)}/documents?page=${page}&size=100`, session).json()
    rows.push(...(body.content || []))
    if (page + 1 >= Number(body.totalPages || 1)) return rows
  }
}

function count(rows, key) {
  const result = new Map()
  for (const row of rows) result.set(key(row), (result.get(key(row)) || 0) + 1)
  return result
}

export default function () {
  if (!created.length) throw new Error(`CREATED 줄이 없다: ${createdFile}`)
  const session = login()
  const projects = [...new Set(created.map(item => item.projectId))]
  const result = { cr: 0, doc: 0, missing: 0, duplicates: 0, wrongPlace: 0 }

  for (const projectId of projects) {
    // 다른 곳 저장: 이 프로젝트가 테스트 회사 소속으로 보이는지 (계정이 하나라 다른 회사 쪽을 직접 볼 수는 없음)
    const project = request('GET', `/api/v1/projects/${id(projectId)}`, session, undefined, { expected: [200, 403, 404] })
    if (project.status !== 200) {
      wrongPlace.add(1); result.wrongPlace += 1
      console.error(`테스트 회사에서 프로젝트가 안 보임: ${projectId} (${project.status})`)
      continue
    }
    const mine = created.filter(item => item.projectId === projectId)

    const crIds = mine.filter(item => item.kind === 'cr').map(item => item.itemId)
    if (crIds.length) {
      const rows = changeRequests(session, projectId)
      const byId = new Map(rows.map(row => [row.changeRequestId, row]))
      // 중복: 같은 제목·같은 접수 시각이 두 건 이상 (k6는 요청마다 접수 시각을 새로 넣음)
      const sameKey = count(rows, row => `${row.title}|${row.receivedAt}`)
      for (const crId of crIds) {
        result.cr += 1
        const row = byId.get(crId)
        if (!row) { missing.add(1); result.missing += 1; console.error(`유실: 변경 요청 ${crId}`); continue }
        if (row.projectId !== projectId) { wrongPlace.add(1); result.wrongPlace += 1; console.error(`다른 프로젝트에 저장: 변경 요청 ${crId} → ${row.projectId}`) }
        if (sameKey.get(`${row.title}|${row.receivedAt}`) > 1) { duplicates.add(1); result.duplicates += 1; console.error(`중복: 변경 요청 ${crId} (${row.title})`) }
      }
    }

    const docIds = mine.filter(item => item.kind === 'doc').map(item => item.itemId)
    if (docIds.length) {
      const rows = documents(session, projectId)
      const byId = new Map(rows.map(row => [row.documentId, row]))
      // 중복: 같은 파일 이름의 문서가 두 개 이상 (C는 파일마다 한 번만 올림)
      const sameTitle = count(rows, row => row.documentTitle)
      for (const docId of docIds) {
        result.doc += 1
        const row = byId.get(docId)
        if (!row) { missing.add(1); result.missing += 1; console.error(`유실: 문서 ${docId}`); continue }
        if (sameTitle.get(row.documentTitle) > 1) { duplicates.add(1); result.duplicates += 1; console.error(`중복: 문서 ${docId} (${row.documentTitle})`) }
      }
    }
  }
  console.log(`저장 대조: 변경 요청 ${result.cr}건, 문서 ${result.doc}건 확인 → 유실 ${result.missing}, 중복 ${result.duplicates}, 다른 곳 저장 ${result.wrongPlace}`)
}
