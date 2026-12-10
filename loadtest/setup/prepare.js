import http from 'k6/http'
import { sha256 } from 'k6/crypto'
import { login, request, id, wait } from '../lib/http.js'

const monoDir = __ENV.MONO_DIR || ''
const pdfNames = { CONTRACT: 'CTR-A-001-v1.0.pdf', SOW: 'SOW-A-001-v1.0.pdf', FUNCTIONAL_SPEC: 'FSP-A-001-v1.0.pdf', QUOTATION: 'QUO-A-001-v1.0.pdf', CHANGE_ORDER: 'CO-A-001-v1.0.pdf' }
const workbookName = 'MM-IMPACT-001-v1.0.xlsx'
const files = {}
for (const [type, name] of Object.entries(pdfNames)) files[type] = { filename: name, bytes: open(`${monoDir}/${name}`, 'b'), documentType: type }
files.IMPACT_WORKBOOK = { filename: workbookName, bytes: open(`${monoDir}/${workbookName}`, 'b'), documentType: 'IMPACT_WORKBOOK' }

export const options = { scenarios: { setup: { executor: 'shared-iterations', vus: 1, iterations: 1 } }, thresholds: {} }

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

export function setup() {
  const session = login()
  const aiProjectId = project(session, '부하테스트-AI판정')
  const indexProjectIds = [1, 2, 3, 4].map(number => project(session, `부하테스트-색인-${number}`))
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
  console.log(`저장 경로: ${outputPath}`)
  return { [outputPath]: JSON.stringify(data.setup_data || {}, null, 2) }
}
