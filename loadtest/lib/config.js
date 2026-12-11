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
export const aiJobQuestions = new Counter('ai_job_questions')
export const aiJobHolds = new Counter('ai_job_holds')
export const aiJobFailures = new Counter('ai_job_failures')
export const indexSeconds = new Trend('index_seconds', true)
export const s3UploadSeconds = new Trend('s3_upload_seconds', true)
export const indexFailures = new Counter('index_failures')
export const indexSuccess = new Rate('index_success')
export const reviewSeconds = new Trend('review_seconds', true)
export const reviewFailures = new Counter('review_failures')
export const thresholds = {
  'http_req_duration{scenario:general}': ['p(95)<700'],
  'server_errors{scenario:general}': ['rate<0.01'],
  'http_req_duration{scenario:spike}': ['p(95)<700'],
  'server_errors{scenario:spike}': ['rate<0.01'],
  'http_req_duration{scenario:sustained}': ['p(95)<700'],
  'server_errors{scenario:sustained}': ['rate<0.01'],
}
export const aiThresholds = {
  'http_req_duration{scenario:ai,kind:user}': ['p(95)<700'],
  'server_errors{scenario:ai}': ['rate<0.01'],
  'ai_job_seconds{items:le5}': ['p(95)<60000'],
}
export const indexThresholds = {
  'http_req_duration{scenario:index}': ['p(95)<700'],
  'server_errors{scenario:index}': ['rate<0.01'],
  'index_seconds{size:long}': ['p(95)<180000'],
  'index_success': ['rate>0.98'],
}
export const reviewThresholds = {
  'http_req_duration{scenario:review}': ['p(95)<700'],
  'server_errors{scenario:review}': ['rate<0.01'],
  'review_failures': ['count<1'],
}
export const throughputThresholds = {
  'http_req_duration{scenario:throughput}': ['p(95)<700'],
  'server_errors{scenario:throughput}': ['rate<0.01'],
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
