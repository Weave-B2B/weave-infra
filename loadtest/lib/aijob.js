import { aiFollowupSeconds, aiInitialJobSeconds, aiJobFailures, aiJobHolds, aiJobQuestions, aiJobSeconds } from './config.js'
import { request, id, wait } from './http.js'
import { judgeStatus } from './status.js'

export const aiSentences = [
  '장바구니에서 수량을 바꾸면 합계 금액이 바로 바뀌지 않습니다. 고쳐 주세요.',
  '상품 후기에 사진을 3장까지 올릴 수 있게 해 주세요.',
  '관리자 주문 목록을 엑셀로 내려받고 싶습니다.',
  '쿠폰을 한 주문에 두 장까지 쓸 수 있게 바꿔 주세요.',
  '모바일에서 결제 버튼이 화면 밖으로 밀려 보이지 않습니다.',
  '검색 결과에 브랜드 필터를 추가하고, 영어 페이지도 같이 만들어 주세요.',
  '주문 상세에서 배송 상태를 실시간으로 보여 주세요.',
  '결제 수단에 간편결제를 하나 더 붙여 주세요.',
]

function operationId() {
  return crypto.randomUUID()
}

function itemTag(items) {
  return items > 5 ? 'gt5' : 'le5'
}

export function runAiJob(projectId, changeRequestId, token, label = 'AI') {
  const jobStarted = Date.now()
  const deadline = jobStarted + 15 * 60 * 1000
  let started = jobStarted
  const initialStarted = started
  const answeredQuestions = new Set()
  let followupStarted = null
  let hasQuestion = false
  let readySince = null
  let notFoundSince = null
  let serverErrorStreak = 0
  let questions = 0
  let noOpenQuestionSince = null
  let items = 0
  while (Date.now() < deadline) {
    const statusResponse = request('GET', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/orchestrations/status`, token, undefined, { expected: [200, 404], tags: { purpose: 'measure', kind: 'measure' } })
    if (statusResponse.status === 404) {
      if (!notFoundSince) notFoundSince = Date.now()
      if (Date.now() - notFoundSince > 30 * 1000) return fail(label, changeRequestId, items, questions, '상태 조회 404가 30초 초과')
      wait(3)
      continue
    }
    notFoundSince = null
    // 부하 중에는 CloudFront·ALB가 502·504 HTML을 돌려줄 수 있다. 한 번에 실패로 세거나(JSON 오류 본문)
    // 반복이 통째로 끝나 기록이 사라지지(HTML 본문) 않게, 5xx는 조금 기다렸다 다시 조회하고 계속되면 실패로 센다.
    if (statusResponse.status >= 500) {
      serverErrorStreak += 1
      if (serverErrorStreak > 5) return fail(label, changeRequestId, items, questions, `상태 조회 ${statusResponse.status}가 6번 연속`)
      wait(3)
      continue
    }
    serverErrorStreak = 0
    if (statusResponse.status !== 200) return fail(label, changeRequestId, items, questions, `상태 조회 ${statusResponse.status}`)
    let view
    try {
      view = statusResponse.json()
    } catch (_) {
      return fail(label, changeRequestId, items, questions, '상태 응답이 JSON이 아님')
    }
    items = Array.isArray(view.items) ? view.items.length : items
    if (view.status === 'ready' && !readySince) readySince = Date.now()
    const result = judgeStatus(view.status, readySince)
    if (result === 'question') {
      const question = Array.isArray(view.questions) ? view.questions.find(q => q.status === 'open' && !answeredQuestions.has(q.question_id)) : null
      if (!question) {
        if (noOpenQuestionSince === null) noOpenQuestionSince = Date.now()
        if (Date.now() - noOpenQuestionSince >= 120000) {
          return fail(label, changeRequestId, items, questions, `입력 필요 상태인데 답변 가능한 열린 질문 없음(120초) revision=${view.stateRevision}`)
        }
        wait(3)
        continue
      }
      noOpenQuestionSince = null
      if (!question?.question_id) return fail(label, changeRequestId, items, questions, '질문 ID 없음')
      questions += 1
      aiJobQuestions.add(1)
      // 질문 도착 = worker가 끝난 1회다 (설계: 질문·검토 대기에서 작업이 끝나고, 답한 뒤 실행은 새 1회). 이 구간도 기록한다
      const questionSeconds = Date.now() - started
      aiJobSeconds.add(questionSeconds, { items: itemTag(items), end: 'question' })
      if (!hasQuestion) aiInitialJobSeconds.add(Date.now() - initialStarted, { items: itemTag(items), end: 'question' })
      if (followupStarted) aiFollowupSeconds.add(Date.now() - followupStarted, { items: itemTag(items), end: 'question' })
      hasQuestion = true
      logResult(label, changeRequestId, started, items, questions, 'question')
      const answerBody = { expectedStateRevision: view.stateRevision, operationId: operationId(), questionId: question.question_id, answer: __ENV.B_ANSWER || '모르겠습니다, 일반적인 기준으로 진행해 주세요', disposition: 'provided' }
      const answer = request('POST', `/api/v1/projects/${id(projectId)}/change-requests/${id(changeRequestId)}/orchestrations/answers`, token, answerBody, { tags: { kind: 'user' } })
      if (answer.status < 200 || answer.status >= 300) {
        console.warn(`${label} ANSWER_FAILED question=${question.question_id} revision=${view.stateRevision} status=${answer.status} body=${String(answer.body).slice(0, 500)}`)
        return fail(label, changeRequestId, items, questions, `답변 실패 ${answer.status}`)
      }
      answeredQuestions.add(question.question_id)
      followupStarted = Date.now()
      started = followupStarted
      readySince = null
      continue
    }
    noOpenQuestionSince = null
    if (result === 'hold') {
      aiJobHolds.add(1)
      aiJobSeconds.add(Date.now() - started, { items: itemTag(items), end: 'hold' })
      if (hasQuestion) aiFollowupSeconds.add(Date.now() - followupStarted, { items: itemTag(items), end: 'hold' })
      else aiInitialJobSeconds.add(Date.now() - initialStarted, { items: itemTag(items), end: 'hold' })
      return logResult(label, changeRequestId, started, items, questions, 'hold')
    }
    if (result === 'done') {
      aiJobSeconds.add(Date.now() - started, { items: itemTag(items), end: 'done' })
      if (hasQuestion) aiFollowupSeconds.add(Date.now() - followupStarted, { items: itemTag(items), end: 'done' })
      else aiInitialJobSeconds.add(Date.now() - initialStarted, { items: itemTag(items), end: 'done' })
      return logResult(label, changeRequestId, started, items, questions, 'completed')
    }
    if (result === 'failed') return fail(label, changeRequestId, items, questions, '실패 상태')
    wait(3)
  }
  return fail(label, changeRequestId, items, questions, 'timeout(전체 작업 15분)')
}

function logResult(label, changeRequestId, started, items, questions, result) {
  console.log(`${label} ${String(changeRequestId).slice(0, 8)} ${((Date.now() - started) / 1000).toFixed(1)}s ${result} items=${items} questions=${questions}`)
  return result
}

export function fail(label, changeRequestId, items, questions, reason) {
  aiJobFailures.add(1, { phase: questions > 0 ? 'followup' : 'initial' })
  console.log(`${label} ${String(changeRequestId).slice(0, 8)} failed ${reason} items=${items} questions=${questions}`)
  return 'failed'
}
