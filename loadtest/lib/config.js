export const BASE_URL = (__ENV.BASE_URL || '').replace(/\/$/, '')
export const EMAIL = __ENV.LOADTEST_EMAIL || ''
export const PASSWORD = __ENV.LOADTEST_PASSWORD || ''
export const IDS_PATH = __ENV.LOADTEST_IDS || 'loadtest-ids.json'
import { SharedArray } from 'k6/data'
import { Rate } from 'k6/metrics'
import { Counter, Trend } from 'k6/metrics'

export const PURPOSE = 'measure'
export const serverErrors = new Rate('server_errors')
export const aiJobSeconds = new Trend('ai_job_seconds', true)
export const aiInitialJobSeconds = new Trend('ai_initial_job_seconds', true)
export const aiFollowupSeconds = new Trend('ai_followup_seconds', true)
export const aiJobQuestions = new Counter('ai_job_questions')
export const aiJobHolds = new Counter('ai_job_holds')
export const aiJobFailures = new Counter('ai_job_failures')
export const indexSeconds = new Trend('index_seconds', true)
export const s3UploadSeconds = new Trend('s3_upload_seconds', true)
export const indexFailures = new Counter('index_failures')
export const uploadFailures = new Counter('upload_failures')
export const indexSuccess = new Rate('index_success')
export const reviewSeconds = new Trend('review_seconds', true)
export const reviewFailures = new Counter('review_failures')
export const thresholds = {
  'http_req_duration{scenario:general}': ['p(95)<=700'],
  'server_errors{scenario:general}': ['rate<=0.01'],
  'http_req_duration{scenario:sustained}': ['p(95)<=700'],
  'server_errors{scenario:sustained}': ['rate<=0.01'],
}
export const aiThresholds = {
  'http_req_duration{scenario:ai,kind:user}': ['p(95)<=700'],
  'server_errors{scenario:ai}': ['rate<=0.01'],
  // B-1 초회 관측 후, B-2 실행 전에 사용자 결정으로 120초 잠정 적용. 기존 60초 결과는 보존한다.
  'ai_initial_job_seconds{items:le5}': ['p(95)<=120000'],
  // 설계 B·H 합격 기준 "실패 없음": 등록 실패, error 상태, 시간 초과, 상태 조회 오류를 모두 센다
  'ai_job_failures': ['count<1'],
}
export const indexThresholds = {
  // 사용자 요청(업로드 주소 받기·업로드 완료·문서 등록)만. S3 업로드와 완료 대기 조회는 뺀다
  'http_req_duration{scenario:index,kind:user}': ['p(95)<=700'],
  'server_errors{scenario:index}': ['rate<=0.01'],
  'index_seconds{size:long}': ['p(95)<=180000'],
  // 색인 성공률은 큐에 들어간 것(문서 등록 성공)만 분모로 센다
  'index_success': ['rate>=0.98'],
  // 큐에 들어가기 전 실패(업로드 주소·S3·업로드 완료·문서 등록)는 따로 센다
  'upload_failures': ['count<1'],
}
export const reviewThresholds = {
  // 검토 요청만. 완료 대기 조회는 뺀다
  'http_req_duration{scenario:review,kind:user}': ['p(95)<=700'],
  'server_errors{scenario:review}': ['rate<=0.01'],
  'review_failures': ['count<1'],
}
export function smoke() { return __ENV.SMOKE === '1' }
export function smokeConfig() {
  return {
    enabled: smoke(),
    startVUs: 1,
    preAllocatedVUs: 1,
    maxVUs: 1,
    stages: [{ target: 1, duration: '1m' }],
  }
}
export const ids = __ENV.LOADTEST_IDS ? new SharedArray('loadtest ids', () => {
  try {
    return [JSON.parse(open(IDS_PATH))]
  } catch (_) {
    console.warn(`ID 파일을 읽지 못했다: ${IDS_PATH} (준비 스크립트 전이면 정상, 아니면 LOADTEST_IDS 절대 경로 확인)`)
    return [{}]
  }
})[0] : {}
export function readIds() { return ids }
export function stages(value, fallback) {
  if (!value) return fallback
  return value.split(',').map(part => {
    const [target, duration] = part.trim().split(':')
    return { target: Number(target), duration }
  })
}
