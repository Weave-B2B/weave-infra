import http from 'k6/http'
import { SharedArray } from 'k6/data'
import exec from 'k6/execution'
import { indexThresholds, smoke, ids, indexSeconds, s3UploadSeconds, indexFailures, indexSuccess, uploadFailures } from './lib/config.js'
import { request, tokenFor, id, wait } from './lib/http.js'

const dir = __ENV.PDF_DIR || ''
const manifest = new SharedArray('pdf manifest', () => {
  if (!dir) throw new Error('PDF_DIR가 필요합니다.')
  const lines = open(`${dir}/manifest.csv`).split(/\r?\n/).filter(Boolean)
  const header = lines.shift().replace(/^\uFEFF/, '').split(',')
  return lines.map(line => {
    const values = line.split(',')
    const row = Object.fromEntries(header.map((key, index) => [key, values[index]]))
    return row
  })
})

const sessions = {}
const typeMap = { CTR: 'CONTRACT', SOW: 'SOW', FSP: 'FUNCTIONAL_SPEC', QUO: 'QUOTATION', CO: 'CHANGE_ORDER' }

function sizeOf(row) {
  if (row.file.startsWith('big')) return 'big'
  if (row.file.startsWith('long')) return 'long'
  if (row.file.startsWith('mid')) return 'mid'
  return 'short'
}

// 항상 실패하는 파일(AI 앱 청킹 버그, GenAI 파트 전달)은 빼고 다음 파일로 채운다. 넣고 싶으면 C_SKIP= (빈 값)
const skipped = (__ENV.C_SKIP ?? 'long-30p-05.pdf').split(',').map(file => file.trim()).filter(Boolean)

function rowsFor(stage) {
  const mapping = { 1: [['short', 3], ['mid', 3], ['long', 3]], 2: [['long', 10], ['mid', 10], ['short', 10]], 3: [['long', 10]], 5: [['big', 2]] }
  return mapping[stage].flatMap(([size, count]) => manifest.filter(row => sizeOf(row) === size && !skipped.includes(row.file)).slice(0, count))
}

const cStage = Number(__ENV.C_STAGE || 1)
if (cStage === 4) throw new Error('4단계는 12월 11일에 뺐다(색인이 1개씩이라 3단계와 같은 결과)')
const requestedFiles = (__ENV.C_FILES || '').split(',').map(file => file.trim()).filter(Boolean)
const stageRows = rowsFor(cStage).filter(row => !requestedFiles.length || requestedFiles.some(file => row.file === file || row.file.startsWith(file)))
if (requestedFiles.length && !stageRows.length) {
  throw new Error(`C_FILES에 일치하는 파일이 C_STAGE=${cStage} 목록에 없습니다: ${requestedFiles.join(',')}`)
}
const fileBytes = Object.fromEntries(stageRows.map(row => {
  const bytes = open(`${dir}/${row.file}`, 'b')
  if (bytes.byteLength !== Number(row.size_bytes)) {
    throw new Error(`PDF 크기 불일치: ${row.file} manifest=${row.size_bytes} actual=${bytes.byteLength}`)
  }
  return [row.file, bytes]
}))

function documentType(row) {
  const key = Object.keys(typeMap).find(value => row.file.includes(`-${value}-`) || row.file.includes(`-${value}.`))
  return typeMap[key] || 'FUNCTIONAL_SPEC'
}

function fail(file, response, label, started, size) {
  if (response.status >= 200 && response.status < 300) return false
  // 문서 등록 전 단계라 색인 큐에 들어가지 않았다. 색인 성공률 분모에서 빼고 업로드 실패로 따로 센다
  uploadFailures.add(1, { size, step: label })
  const seconds = Math.round((Date.now() - started) / 1000)
  console.log(`C ${file} ${seconds}s FAILED size=${size} step=${label} status=${response.status} body=${String(response.body).slice(0, 200)}`)
  return true
}

function uploadRow(row, projectId, token) {
  const size = sizeOf(row)
  const started = Date.now()
  const bytes = fileBytes[row.file]
  if (!bytes || bytes.byteLength === 0) throw new Error(`빈 PDF 본문: ${row.file}`)
  const signedBody = { originalFilename: row.file, mimeType: 'application/pdf', sizeBytes: Number(row.size_bytes), sha256: row.sha256.toLowerCase(), filePurpose: 'CONTRACT_DOCUMENT' }
  const signed = request('POST', `/api/v1/projects/${id(projectId)}/files/upload-url`, token, signedBody, { tags: { kind: 'user' } })
  if (fail(row.file, signed, 'upload-url', started, size)) return
  let signedData
  try { signedData = signed.json() } catch (_) { uploadFailures.add(1, { size, step: 'upload-url-json' }); console.error(`C ${row.file} upload-url 응답 JSON 오류`); return }
  if (!signedData.uploadUrl || !signedData.fileObjectId) { uploadFailures.add(1, { size, step: 'upload-url-fields' }); console.error(`C ${row.file} 업로드 정보 누락`); return }
  const uploadStarted = Date.now()
  const put = http.request(signedData.method || 'PUT', signedData.uploadUrl, bytes, { headers: signedData.requiredHeaders || {}, tags: { kind: 's3' } })
  s3UploadSeconds.add(Date.now() - uploadStarted, { size })
  if (fail(row.file, put, 's3', started, size)) return
  const fileId = signedData.fileObjectId
  const complete = request('POST', `/api/v1/projects/${id(projectId)}/files/${id(fileId)}/complete`, token, {}, { tags: { kind: 'user' } })
  if (fail(row.file, complete, 'complete', started, size)) return
  const documentBody = { documentTitle: row.file, documentType: documentType(row), fileObjectId: fileId, documentApprovalStatus: 'APPROVED', documentEffectiveDate: new Date().toISOString().slice(0, 10) }
  const document = request('POST', `/api/v1/projects/${id(projectId)}/documents`, token, documentBody, { tags: { kind: 'user' } })
  if (fail(row.file, document, 'document', started, size)) return
  let doc
  try { doc = document.json() } catch (_) { indexFailures.add(1); indexSuccess.add(0); console.error(`C ${row.file} 문서 등록 응답 JSON 오류; 실제 등록 여부 확인 필요`); return }
  const documentId = doc.documentId
  // 저장 대조용: 테스트 뒤 verify/storage.js가 이 줄로 만든 문서가 DB에 정확히 한 번 있는지 본다
  if (documentId) console.log(`CREATED doc ${projectId} ${documentId}`)
  const versionId = doc.documentVersionId
  if (!documentId || !versionId) { indexFailures.add(1); indexSuccess.add(0); console.error(`C ${row.file} 문서 ID 누락; 실제 등록 여부 확인 필요`); return }
  const processingStarted = Date.now()
  let status = ''
  while (Date.now() - processingStarted < 15 * 60 * 1000 && !['READY', 'FAILED'].includes(status)) {
    const processing = request('GET', `/api/v1/projects/${id(projectId)}/documents/${id(documentId)}/versions/${id(versionId)}/processing`, token, undefined, { tags: { purpose: 'measure', size } })
    try {
      if (processing.status !== 200) throw new Error(`HTTP_${processing.status}`)
      const body = processing.json()
      status = String(body.processingStatus || body.status || '').toUpperCase()
    } catch (error) { status = 'FAILED'; console.error(`C ${row.file} 처리 상태 조회 실패: ${error.message}`) }
    if (!['READY', 'FAILED'].includes(status)) wait(3)
  }
  if (status === 'READY') {
    indexSeconds.add(Date.now() - processingStarted, { size })
    indexSuccess.add(1)
  } else {
    indexFailures.add(1)
    indexSuccess.add(0)
  }
  const seconds = Math.round((Date.now() - started) / 1000)
  console.log(`C ${row.file} ${seconds}s ${status || 'TIMEOUT'} size=${size}`)
}

export const options = {
  thresholds: indexThresholds,
  scenarios: { index: { executor: 'shared-iterations', vus: smoke() ? 1 : Number(__ENV.C_VUS || ({ 1: 1, 2: 2, 3: 3, 5: 2 }[cStage] || 1)), iterations: smoke() ? 1 : stageRows.length, maxDuration: __ENV.C_MAX_DURATION || ({ 1: '30m', 2: '90m', 3: '60m', 5: '30m' }[cStage] || '30m') },
  },
}

export function setup() {
  const projectIndex = { 1: 0, 2: 1, 3: 2, 5: 3 }[cStage]
  return { projectId: ids.indexProjectIds[projectIndex] }
}

export default function (data) {
  const state = sessions[__VU] || (sessions[__VU] = {})
  const token = tokenFor(state)
  uploadRow(stageRows[exec.scenario.iterationInTest % stageRows.length], data.projectId, token)
}
