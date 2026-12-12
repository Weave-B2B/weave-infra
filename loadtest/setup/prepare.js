// 처음 한 번(전체 준비): k6 run -e OUTPUT_IDS="$LOADTEST_IDS" setup/prepare.js
// 2회차 이후 C를 다시 돌릴 때: 같은 프로젝트에 같은 PDF는 중복으로 막히므로 색인용 프로젝트 4개만 새로 만든다.
// AI 판정용 프로젝트·기준선은 그대로 다시 쓰고, ID 파일의 indexProjectIds만 바꾼다(예전 값은 previousIndexProjectIds에 남김).
// ONLY_INDEX=1 ROUND=2회차 k6 run -e OUTPUT_IDS="$LOADTEST_IDS" setup/prepare.js

import http from 'k6/http'
import { sha256 } from 'k6/crypto'
import { login, request, id, wait } from '../lib/http.js'

const onlyIndex = __ENV.ONLY_INDEX === '1'
const monoDir = __ENV.MONO_DIR || ''
const pdfNames = { CONTRACT: 'CTR-A-001-v1.0.pdf', SOW: 'SOW-A-001-v1.0.pdf', FUNCTIONAL_SPEC: 'FSP-A-001-v1.0.pdf', QUOTATION: 'QUO-A-001-v1.0.pdf', CHANGE_ORDER: 'CO-A-001-v1.0.pdf' }
const workbookName = 'MM-IMPACT-001-v1.0.xlsx'
const files = {}
if (!onlyIndex) {
  for (const [type, name] of Object.entries(pdfNames)) files[type] = { filename: name, bytes: open(`${monoDir}/${name}`, 'b'), documentType: type }
  files.IMPACT_WORKBOOK = { filename: workbookName, bytes: open(`${monoDir}/${workbookName}`, 'b'), documentType: 'IMPACT_WORKBOOK' }
}

let existingIds = null
if (onlyIndex) {
  const idsPath = __ENV.LOADTEST_IDS
  if (!idsPath) throw new Error('ONLY_INDEX=1 실행에는 LOADTEST_IDS(절대 경로)가 필요하다.')
  try {
    existingIds = JSON.parse(open(idsPath, 't'))
  } catch (error) {
    throw new Error(`LOADTEST_IDS 파일을 읽을 수 없다: ${idsPath} (${error.message})`)
  }
  if (!existingIds.aiProjectId) throw new Error(`LOADTEST_IDS 파일에 aiProjectId가 없다: ${idsPath}`)
}

export const options = { setupTimeout: '10m', scenarios: { setup: { executor: 'shared-iterations', vus: 1, iterations: 1 } }, thresholds: {} }

function project(session, name) {
  const response = request('POST', '/api/v1/projects', session, { projectName: name, customerName: '부하테스트(가상)', companyRoleName: 'SI 업체', contractType: 'FIXED_PRICE', projectCurrency: 'KRW', projectDescription: 'dev 부하 테스트 데이터' })
  requireSuccess(name, response, '프로젝트 생성')
  return response.json('projectId')
}

function requireSuccess(filename, response, label) {
  if (response.status < 200 || response.status >= 300) throw new Error(`${label} 실패: ${filename} (${response.status}) ${response.body}`)
}

function upload(session, projectId, file, purpose) {
  const digest = sha256(file.bytes, 'hex')
  const mimeType = purpose === 'IMPACT_WORKBOOK' ? 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' : 'application/pdf'
  const signed = request('POST', `/api/v1/projects/${id(projectId)}/files/upload-url`, session, { originalFilename: file.filename, mimeType, sizeBytes: file.bytes.byteLength, sha256: digest, filePurpose: purpose })
  requireSuccess(file.filename, signed, 'upload-url')
  const info = signed.json()
  const put = http.put(info.uploadUrl, file.bytes, { headers: info.requiredHeaders })
  requireSuccess(file.filename, put, 'S3 업로드')
  const complete = request('POST', `/api/v1/projects/${id(projectId)}/files/${id(info.fileObjectId)}/complete`, session, {})
  requireSuccess(file.filename, complete, 'complete')
  const body = { documentTitle: file.filename, documentType: file.documentType, fileObjectId: info.fileObjectId, documentApprovalStatus: 'APPROVED', documentEffectiveDate: new Date().toISOString().slice(0, 10) }
  const document = request('POST', `/api/v1/projects/${id(projectId)}/documents`, session, body)
  requireSuccess(file.filename, document, '문서 등록')
  return document.json()
}

function waitForProcessingMany(session, projectId, entries, acceptedStatuses) {
  const pending = entries.slice()
  const started = Date.now()
  while (pending.length && Date.now() - started < 10 * 60 * 1000) {
    for (let index = pending.length - 1; index >= 0; index -= 1) {
      const entry = pending[index]
      const status = request('GET', `/api/v1/projects/${id(projectId)}/documents/${id(entry.result.documentId)}/versions/${id(entry.result.documentVersionId)}/processing`, session)
      const value = String(status.json('processingStatus') || '').toUpperCase()
      if (acceptedStatuses.includes(value)) pending.splice(index, 1)
      else if (['FAILED', 'STOPPED'].includes(value)) throw new Error(`색인 실패: ${entry.file.filename} (${value})`)
    }
    if (pending.length) wait(10)
  }
  if (pending.length) throw new Error(`색인 대기 시간 초과: ${pending.map(entry => entry.file.filename).join(', ')}`)
}

// 같은 이름의 프로젝트가 이미 있으면 멈춘다. 다시 돌리면 같은 이름이 또 생겨 ID 파일과 실제 데이터가 어긋난다.
// 색인용 프로젝트만 새로 만들 때는 ONLY_INDEX=1 (ROUND로 이름이 달라짐)
function requireNewNames(session, names) {
  const existing = new Set()
  let page = 0
  let totalPages = 1
  do {
    const response = request('GET', `/api/v1/projects?scope=ALL&page=${page}&size=100`, session)
    requireSuccess('프로젝트 목록', response, '프로젝트 목록 조회')
    const body = response.json()
    for (const item of body.content || []) existing.add(item.projectName)
    totalPages = Number(body.totalPages || 1)
    page += 1
  } while (page < totalPages)
  const duplicated = names.filter(name => existing.has(name))
  if (duplicated.length) throw new Error(`이미 있는 프로젝트라 멈춘다: ${duplicated.join(', ')} (준비는 한 번만. 색인용만 새로 만들려면 ONLY_INDEX=1 ROUND=<회차>)`)
}

export function setup() {
  const session = login()
  if (onlyIndex) {
    const previousIndexProjectIds = [...(existingIds.previousIndexProjectIds || []), ...(existingIds.indexProjectIds || [])]
    const round = __ENV.ROUND || new Date().toISOString().slice(0, 10).replaceAll('-', '')
    const names = [1, 2, 3, 4].map(number => `부하테스트-색인-${number}-${round}`)
    requireNewNames(session, names)
    const indexProjectIds = names.map(name => project(session, name))
    return { ...existingIds, indexProjectIds, previousIndexProjectIds }
  }

  const indexNames = [1, 2, 3, 4].map(number => `부하테스트-색인-${number}`)
  requireNewNames(session, ['부하테스트-AI판정', ...indexNames])
  const aiProjectId = project(session, '부하테스트-AI판정')
  const indexProjectIds = indexNames.map(name => project(session, name))
  const contractDocuments = Object.keys(pdfNames).map(type => ({ file: files[type], result: upload(session, aiProjectId, files[type], 'CONTRACT_DOCUMENT') }))
  waitForProcessingMany(session, aiProjectId, contractDocuments, ['READY'])
  const baseline = request('POST', `/api/v1/projects/${id(aiProjectId)}/baselines`, session, {
    documents: contractDocuments.map(({ result }) => ({ documentVersionId: result.documentVersionId, judgmentRole: 'BASELINE' })),
    baselineEffectiveDate: new Date().toISOString().slice(0, 10),
    confirmBaselineDocuments: true
  })
  requireSuccess('계약 기준선', baseline, '기준선 생성')
  const workbook = upload(session, aiProjectId, files.IMPACT_WORKBOOK, 'IMPACT_WORKBOOK')
  waitForProcessingMany(session, aiProjectId, [{ file: files.IMPACT_WORKBOOK, result: workbook }], ['STORED', 'READY'])
  return { aiProjectId, indexProjectIds, baselineId: baseline.json('baselineId'), companyId: session.companyId, changeRequestIds: [], reviewVersionIds: [], requestItemIds: [] }
}

export default function () {}

export function handleSummary(data) {
  const outputPath = __ENV.OUTPUT_IDS || 'loadtest-ids.json'
  // setup이 중간에 멈추면 setup_data가 비어 있다. 그때 쓰면 기존 ID 파일을 빈 값으로 덮어쓰므로 쓰지 않는다
  if (!data.setup_data?.aiProjectId) {
    console.error(`준비가 끝나지 않아 ID 파일을 쓰지 않았다: ${outputPath}`)
    return {}
  }
  console.log(`저장 경로: ${outputPath}`)
  return { [outputPath]: JSON.stringify(data.setup_data, null, 2) }
}
