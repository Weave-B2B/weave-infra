import exec from 'k6/execution'
import { Gauge } from 'k6/metrics'

const stageMarker = new Gauge('stage_marker')

// '30s', '5m', '1h', '500ms' 같은 시간을 초로 바꾼다.
export function durationSeconds(duration) {
  const match = /^([0-9]+(?:\.[0-9]+)?)(ms|s|m|h)$/.exec(String(duration).trim())
  if (!match) throw new Error(`단계 시간 형식이 잘못되었습니다: ${duration} (예: 30s, 5m)`)
  const units = { ms: 0.001, s: 1, m: 60, h: 3600 }
  return Number(match[1]) * units[match[2]]
}

// 단계 목록을 "유지 구간"과 "올리는·내리는 구간"으로 나눈다.
// 앞 단계와 목표가 같은 단계가 유지 구간이고, 이름은 p<순번>_<인원 또는 초당 건수>다. (예: p3_20 = 세 번째 유지 구간, 20명)
// warmupSeconds(target)만큼 유지 구간 앞부분은 'warmup'으로 따로 떼어 판정에서 뺀다 (설계: F는 단계마다 첫 1분, A 20명은 앞 2분).
export function stagePlan(stages, start, warmupSeconds = () => 0) {
  let previous = start
  let elapsed = 0
  let plateau = 0
  const plan = []
  for (const stage of stages) {
    const seconds = durationSeconds(stage.duration)
    if (stage.target === previous) {
      const label = `p${++plateau}_${stage.target}`
      const warmup = Math.min(warmupSeconds(stage.target), seconds)
      if (warmup > 0) plan.push({ from: elapsed, to: elapsed + warmup, label: 'warmup' })
      plan.push({ from: elapsed + warmup, to: elapsed + seconds, label })
    } else plan.push({ from: elapsed, to: elapsed + seconds, label: 'ramp' })
    previous = stage.target
    elapsed += seconds
  }
  return plan
}

// 유지 구간마다 기준을 건다. 그래야 k6 요약에 단계별 p95·5xx 비율이 따로 찍히고, 어느 단계에서 깨졌는지 ✗로 보인다.
export function stageThresholds(scenario, plan, durationRule = 'p(95)<=700', errorRule = 'rate<=0.01') {
  const result = {}
  for (const { label } of plan) {
    if (label === 'ramp' || label === 'warmup') continue
    result[`http_req_duration{scenario:${scenario},stage:${label}}`] = [durationRule]
    result[`server_errors{scenario:${scenario},stage:${label}}`] = [errorRule]
  }
  return result
}

// 반복을 시작할 때 부른다. 이 반복에서 나오는 모든 지표에 지금 단계 이름이 붙는다.
export function tagStage(plan) {
  const elapsed = (Date.now() - exec.scenario.startTime) / 1000
  const current = plan.find(item => elapsed >= item.from && elapsed < item.to)
  exec.vu.metrics.tags.stage = current ? current.label : 'end'
  const order = current ? plan.indexOf(current) : plan.length
  stageMarker.add(order, { stage: current ? current.label : 'end' })
}
