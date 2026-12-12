import { browser } from 'k6/browser'
import { Counter, Trend } from 'k6/metrics'

import { BASE_URL, EMAIL, PASSWORD, ids } from './lib/config.js'
import { collectTargets } from './lib/targets.js'
import { login, tokenFor } from './lib/http.js'

const FRONT_URL = (__ENV.FRONT_URL || 'http://localhost:5173').replace(/\/$/, '')
const BROWSER_ROUNDS = Number(__ENV.BROWSER_ROUNDS || 10)
const pageLoadMs = new Trend('page_load_ms', true)
const browserFailures = new Counter('browser_failures')

export const options = {
  setupTimeout: '10m',
  scenarios: {
    browser: {
      executor: 'shared-iterations',
      vus: 1,
      iterations: BROWSER_ROUNDS,
      options: { browser: { type: 'chromium' } },
    },
  },
  thresholds: {
    browser_failures: ['count<1'],
    // 합격 기준이 아니라 화면별로 보이게 하려는 것
    'page_load_ms{page:projects}': ['max>=0'],
    'page_load_ms{page:change_requests}': ['max>=0'],
    'page_load_ms{page:change_request_detail}': ['max>=0'],
  },
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)'],
}

export function setup() {
  const session = {}
  const token = tokenFor(session)
  const targets = collectTargets(token, ids.aiProjectId)
  if (!targets.changeRequestIds.length) throw new Error('브라우저 시나리오에 사용할 변경 요청 대상이 없습니다.')
  return { ...ids, changeRequestId: targets.changeRequestIds[0] }
}

async function openAndMeasure(page, url, selector, tag, waitForReady) {
  const started = Date.now()
  await page.goto(url)
  await page.locator(selector).first().waitFor({ state: 'visible' })
  if (waitForReady) await waitForReady(page)
  const elapsed = Date.now() - started
  pageLoadMs.add(elapsed, { page: tag })
  return elapsed
}

async function waitForRequestDetail(page) {
  // h1은 화면 골격만 표시돼도 보일 수 있다. 상세 API가 채운 요청 원문이 렌더링될 때까지 기다린다.
  await page.waitForFunction(() => {
    const original = document.querySelector('.wv-aitask-ws__source-box > p')
    const text = original?.textContent?.trim() || ''
    return text.length > 0 && text !== '원문을 불러오는 중이거나 등록된 원문이 없습니다.'
  })
}

export default async function (targets) {
  let page
  let projectsMs
  let changeRequestsMs
  let changeRequestDetailMs
  const failedRequests = []
  const isIgnoredRequest = url => url.includes('/favicon.ico') || url.startsWith('https://accounts.google.com/gsi/')
  const isExpectedResponse = (url, status) => status === 401 && url.endsWith('/api/v1/auth/refresh')
  try {
    page = await browser.newPage()

    page.on('requestfailed', request => {
      if (isIgnoredRequest(request.url())) return
      failedRequests.push({
        type: 'network-failed',
        method: request.method(),
        url: request.url(),
        error: request.failure()?.errorText || 'unknown',
      })
    })
    page.on('response', response => {
      if (isIgnoredRequest(response.url())) return
      if (isExpectedResponse(response.url(), response.status())) return
      if (response.status() >= 400) {
        failedRequests.push({
          type: 'http-error',
          method: response.request().method(),
          url: response.url(),
          status: response.status(),
        })
      }
    })

    await page.goto(`${FRONT_URL}/#/login`)
    await page.locator('input[name="email"]').fill(EMAIL)
    await page.locator('input[name="password"]').fill(PASSWORD)
    const projectsStarted = Date.now()
    await page.locator('button.wv-primary[type="submit"]').click()

    await page.locator('section[aria-label="프로젝트 목록"] tbody tr').first().waitFor({ state: 'visible' })
    projectsMs = Date.now() - projectsStarted
    pageLoadMs.add(projectsMs, { page: 'projects' })

    changeRequestsMs = await openAndMeasure(
      page,
      `${FRONT_URL}/#/requests`,
      '.wv-pd-cards .wv-pd-card',
      'change_requests',
    )
    changeRequestDetailMs = await openAndMeasure(
      page,
      `${FRONT_URL}/#/ai-task-judgment?project=${encodeURIComponent(targets.aiProjectId)}&request=${encodeURIComponent(targets.changeRequestId)}`,
      'main.wv-aitask-ws__center h1',
      'change_request_detail',
      waitForRequestDetail,
    )
  } catch (error) {
    browserFailures.add(1)
    console.error(`브라우저 반복 실패: ${error && error.stack ? error.stack : error}`)
  } finally {
    console.log(
      `BROWSER round=${__ITER + 1} projects=${projectsMs ?? '-'} change_requests=${changeRequestsMs ?? '-'} change_request_detail=${changeRequestDetailMs ?? '-'}`,
    )
    if (failedRequests.length) {
      console.warn(`BROWSER_FAILED_REQUESTS ${JSON.stringify(failedRequests)}`)
    }
    if (page) await page.close()
  }
}
