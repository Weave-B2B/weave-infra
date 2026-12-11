import http from 'k6/http'
import { check, sleep } from 'k6'
import exec from 'k6/execution'
import { BASE_URL, EMAIL, PASSWORD, serverErrors, smoke } from './config.js'

function pathPattern(path) {
  const [pathname, query] = path.split('?')
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
  const segments = pathname.split('/').map(segment => segment && uuid.test(segment) ? '{id}' : segment)
  return query ? `${segments.join('/')}?${query.replace(/=[^&]+/g, '={value}')}` : segments.join('/')
}

function scenarioTags(extra = {}) {
  try {
    const scenario = exec.scenario?.name
    return scenario ? { scenario } : {}
  } catch (_) {
    return {}
  }
}

export function login() {
  const r = http.post(`${BASE_URL}/api/v1/auth/login`, JSON.stringify({ email: EMAIL, password: PASSWORD }), { headers: { 'Content-Type': 'application/json' } })
  serverErrors.add(r.status >= 500, scenarioTags())
  check(r, { 'POST /api/v1/auth/login': x => x.status === 200 })
  const companies = r.json('companies')
  const selected = Array.isArray(companies) && (__ENV.LOADTEST_COMPANY_ID ? companies.find(company => String(company.companyId) === String(__ENV.LOADTEST_COMPANY_ID)) : companies[0])
  if (r.status !== 200 || !selected?.companyId || !r.json('accessToken')) throw new Error(`로그인 또는 회사 선택 실패 (${r.status})`)
  return { token: r.json('accessToken'), companyId: selected.companyId, at: Date.now() }
}
export function auth(session) { return { Authorization: `Bearer ${session.token}`, 'X-Company-Id': session.companyId, 'Content-Type': 'application/json' } }
export function request(method, path, session, body, extra = {}) {
  const { expected, ...httpExtra } = extra
  const payload = body === undefined ? null : JSON.stringify(body)
  const name = `${method} ${pathPattern(path)}`
  const tags = { ...(httpExtra.tags || {}), name }
  const params = { ...httpExtra, tags, headers: { ...auth(session), ...(httpExtra.headers || {}) } }
  const r = http.request(method, `${BASE_URL}${path}`, payload, params)
  serverErrors.add(r.status >= 500, { ...scenarioTags(httpExtra), ...tags })
  const accepted = Array.isArray(expected) ? expected : null
  const ok = check(r, { [name]: x => accepted ? accepted.includes(x.status) : (x.status >= 200 && x.status < 300) })
  if (!ok && smoke()) console.warn(`${name} ${r.status}: ${String(r.body).slice(0, 200)}`)
  return r
}
export function tokenFor(state) {
  const refreshSeconds = Number(__ENV.TOKEN_REFRESH_SECONDS || 3000)
  if (!state.session || Date.now() - state.session.at > refreshSeconds * 1000) {
    const r = state.session ? request('POST', '/api/v1/auth/refresh', state.session) : null
    if (r && r.status === 200 && r.json('accessToken')) state.session = { token: r.json('accessToken'), companyId: state.session.companyId, at: Date.now() }
    else {
      if (r) console.warn(`POST /api/v1/auth/refresh 실패 (${r.status}), 재로그인합니다.`)
      state.session = login()
    }
  }
  return state.session
}
export function id(v) { return encodeURIComponent(v) }
export function wait(seconds = 3) { sleep(smokeSeconds(seconds)) }
function smokeSeconds(seconds) { return __ENV.SMOKE === '1' ? Math.min(seconds, 1) : seconds }
