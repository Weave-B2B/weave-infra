export const BASE_URL = (__ENV.BASE_URL || '').replace(/\/$/, '')
export const EMAIL = __ENV.LOADTEST_EMAIL || ''
export const PASSWORD = __ENV.LOADTEST_PASSWORD || ''
export const IDS_PATH = __ENV.LOADTEST_IDS || 'loadtest-ids.json'
import { SharedArray } from 'k6/data'
import { Rate } from 'k6/metrics'

export const PURPOSE = 'measure'
export const serverErrors = new Rate('server_errors')
export const thresholds = {
  'http_req_duration{scenario:general}': ['p(95)<700'],
  'server_errors{scenario:general}': ['rate<0.01'],
  'http_req_duration{scenario:spike}': ['p(95)<700'],
  'server_errors{scenario:spike}': ['rate<0.01'],
  'http_req_duration{scenario:sustained}': ['p(95)<700'],
  'server_errors{scenario:sustained}': ['rate<0.01'],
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
export const ids = __ENV.LOADTEST_IDS ? new SharedArray('loadtest ids', () => [JSON.parse(open(IDS_PATH))])[0] : {}
export function readIds() { return ids }
export function stages(value, fallback) {
  if (!value) return fallback
  return value.split(',').map(part => {
    const [target, duration] = part.trim().split(':')
    return { target: Number(target), duration }
  })
}
