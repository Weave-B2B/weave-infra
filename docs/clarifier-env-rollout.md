# Clarifier 환경변수와 안전한 반영 순서

확인 시점: 2026-12-17 09:42 KST. 이 문서는 로컬 수정·검토 결과다. commit, push, PR, 배포, 실행 서비스 교체는 하지 않았다.

## 결론과 현재 dev 지원 여부

현재 dev Backend와 AI는 **이번 Clarifier 개선 및 질문 병합을 아직 지원하지 않는다**. 환경변수만 true로 바꿔도 현재 AI에는 해당 설정 필드와 구현이 없어 개선이 활성화되지 않는다. 새 AI만 먼저 배포하면 기존 Backend가 새 질문 상태 저장을 지원하지 않아 분석이 중단될 수 있다.

실제 Kubernetes Pod와 ConfigMap을 읽고, 실행 이미지 태그에 대응하는 Git 커밋 소스를 대조했다. Git fetch만 수행했으며 로컬 HEAD나 작업 파일을 원격 버전으로 교체하지 않았다.

| 대상 | 실제 실행 이미지 | 준비 상태 | 소스 확인 결과 |
| --- | --- | --- | --- |
| AI API | `dev-07dc7a0` | Ready | Gate/Policy v2/Project Context 설정 필드 없음; clarification_gate.py와 question_identity.py 없음 |
| AI worker | `dev-07dc7a0` | Ready | API와 같은 이미지 digest |
| Backend change-service | `dev-16b4100` | Ready | 기존 answer-supplement-v1만 지원; clarification-policy-v1 및 question-bindings-v1 없음 |

AI image digest: `sha256:af72f1f580912168444ac06eb700559c6876413382bbb1c4e59600ba2bbc7b19`.
Backend image digest: `sha256:83f96bef044924842440ecbba39f1150a834c548b367dedecadfdd3deb95d4de`.

AI ConfigMap은 `weave-ai-agent-config-267b2k2dt8`이며 기존 Clarifier=true, provider=openai, 공통 모델=gpt-6-luna다. 신규 Flag 3개와 역할별 모델 override는 명시돼 있지 않다. Pod의 직접 env 및 Secret 키 이름에도 해당 설정을 덮어쓰는 항목은 없었다. Secret 비밀값을 출력하거나 복호화하지 않았다.

현재 계정은 pods/exec와 pods/portforward 권한이 없어 프로세스 내부 확인 및 내부 coordination API의 실제 응답 헤더 직접 검증은 수행하지 못했다. 위 지원 여부는 **실제 실행 이미지·digest와 해당 커밋 소스**를 근거로 한다. 배포 후에는 권한이 있는 환경에서 API 계약 협상도 확인해야 한다.

## 파일별 책임과 이번 수정

| 파일 | 역할 | 반영 내용 |
| --- | --- | --- |
| `.env.example` → 개인 `.env` | 기존 모놀리스 로컬용 | 위치 안내, 공통 모델 명시, 신규 Flag=false, 역할별 후보 모델. MSA 계약 지원을 모놀리스에 가정하지 않음 |
| `.env.msa.example` → 개인 `.env.msa` | 현재 로컬 MSA용 | 신규 환경은 Flag=false, 공통/역할별 모델 명시, 기존 개인 파일을 자동 갱신하지 않는다는 안내 |
| `compose.local.yaml` | 모놀리스 로컬 AI API/worker | `AI_` 변수를 실제 AI 설정명으로 매핑. Flag 미지정=false, 모델 미지정/빈 값=공통 모델 |
| `compose.local-msa.yaml` | MSA 로컬 AI API/worker | 같은 매핑·기본값. API와 worker는 같은 environment anchor 사용 |
| `k8s/overlays/dev/ai-agent/config.env` | dev 배포 비밀이 아닌 값 | `AI_` 없이 신규 Flag 3개와 모든 역할 모델 명시. 아직 활성화하지 않음 |
| `README.md` | 진입 안내 | 배포 설정이 없다는 과거 문구 수정, 모놀리스/MSA/dev 설정 위치 구분 |
| `docs/clarifier-env-rollout.md` | 이번 확인 결과·반영 절차 | 이 문서 |

다른 세션이 이미 추가한 설정을 바탕으로 위치·기본값·fallback을 정리했다. 개인 `.env`와 `.env.msa`, 실행 컨테이너, Kubernetes 리소스, Secret은 변경하지 않았다. 기존 로컬 `.env.msa`의 3개 Flag=true와 모델값은 그대로 보존했고 Compose에서도 기존 값으로 전달되는 것을 확인했다. 실제 env 파일이나 비밀값을 Git에 포함하지 않는다.

AI 자체의 `weave-ai-agent/.env.example`은 prefix 없는 설정을 이미 정의하고 있으며 기본 Flag=false/모델 빈 값이다. 수정할 필요가 없었다. AI 소스 및 Backend 소스는 이번 환경변수 정리 작업에서 변경하지 않았다.

## 현재 준비한 값

신규 템플릿과 dev 설정의 기본값은 다음과 같다. 로컬 파일에는 표의 이름 앞에 `AI_`를 붙인다. 공통 모델도 로컬은 `AI_LLM_MODEL`, AI/dev는 `LLM_MODEL`이다.

| AI/dev 설정명 | 준비 값 | 의미 |
| --- | --- | --- |
| SUPERVISOR_CLARIFICATION_GATE_ENABLED | false | 호환 코드 배포 확인 후 활성화 |
| CLARIFICATION_POLICY_V2_ENABLED | false | Gate 외 질문 정책 개선도 별도 opt-in |
| PROJECT_CONTEXT_ENABLED | false | 모델 입력을 바꾸므로 검증 버전을 구분한 후 활성화 |
| LLM_MODEL | gpt-6-luna | 기존 공통 모델 유지 |
| AGENT1_MODEL / AGENT2_MODEL | 빈 문자열 | 공통 모델 사용, 이번 변경에서 별도 상향하지 않음 |
| AGENT3_MODEL / SUPERVISOR_MODEL | gpt-6-luna | 검토용 명시적 후보 |
| CLARIFIER_GATE_MODEL | gpt-6.1-terra | Gate 활성화 시 사용하는 후보 |
| CLARIFIER_WRITER_MODEL / CLARIFIER_SEARCH_MODEL | gpt-6-luna | 검토용 명시적 후보 |

`AI_`는 Compose 호스트 변수의 접두사다. Python Settings는 `AI_CLARIFIER_GATE_MODEL` 등을 직접 읽지 않는다. Kubernetes ConfigMap/Secret이나 AI 자체 `.env`에는 접두사를 제거해야 한다.

모델 override를 생략하거나 빈 값으로 주면 공통 `LLM_MODEL`을 사용한다. Compose에서 override가 없는데도 Gate 모델이 자동 선택되는 숨은 기본값은 제거했다. 템플릿의 명시적 후보를 쓰거나 개인 파일에서 직접 지정하면 그 값이 전달된다. 모델 후보를 파일에 적은 것은 실제 운영 모델 전환 승인이 아니다.

기존 `SUPERVISOR_CLARIFIER_ENABLED=true`는 이전 질문 정리 기능으로 유지한다. 신규 Gate/Policy Flag와 혼동하지 않는다. LLM_API_KEY 등 비밀값은 로컬에서는 개인 env 파일, 배포에서는 Secrets Manager → ExternalSecret → Kubernetes Secret 경로를 유지한다.

## 검증

- Compose 9개 조합: 두 로컬 Compose 각각 템플릿 기본값, 변수 생략, 명시적 활성화, 빈 Gate 모델값 처리와 기존 개인 `.env.msa` 1개 조합을 확인했다. API/worker 전달값 일치, 누락 Flag=false, 빈 모델값 보존 모두 통과했다.
- `kubectl kustomize k8s/overlays/dev/ai-agent`: 새 ConfigMap에 접두사 없는 설정이 들어가고 API/worker 두 Deployment가 같은 ConfigMap을 참조한다. 직접 env가 이 설정을 덮어쓰지 않는 것도 확인했다. 로컬 YAML 렌더만 수행했으며 apply하지 않았다.
- Python Settings와 모델 선택 함수: 기본 Flag=false, 접두사 없는 설정 적용, `AI_` 접두사 직접 입력 무시, Agent1·2 빈 override의 Luna fallback, Gate Terra override를 확인했다. 모델 호출은 하지 않았다.
- 개인 `.env.msa`의 관련 설정값 유지를 확인했다. 개인 `.env`·`.env.msa`에는 쓰기를 수행하지 않았다.
- 변경 파일의 `git diff --check` 통과. 이번 범위는 환경 설정 정리이므로 전체 유료 평가나 Blind 평가는 재실행하지 않았다.

## 안전한 적용 순서 — 아직 실행하지 않음

1. **최신 dev 기준으로 코드 변경을 선별한다.** 현재 로컬 checkout은 원격 dev보다 뒤에 있다. AI/Backend 최신 수정과 합쳐 회귀 검증해야 한다. 오래된 로컬 전체 디렉터리를 원격 dev에 덮어쓰지 않는다. 이번 환경변수 수정에서도 이미지 태그 파일은 건드리지 않았다.
2. **Backend change-service를 먼저 반영한다.** `clarification-policy-v1`, `question-bindings-v1`, 손실 없는 질문 병합 저장, alias 답변 저장, 기존 클라이언트 메타데이터 보존이 포함돼야 한다. 기존 AI와의 호환성을 유지한다.
3. **Backend 지원을 실제로 확인한다.** 권한 있는 내부 클라이언트가 기존 접근 가능한 테스트 Run을 GET하며 `X-Run-Coordination-Features`에 두 기능을 요청했을 때 응답에도 두 기능이 있는지 확인한다. 테스트 저장·답변은 원본 업무 Run이 아닌 격리된 Run에서 검증한다.
4. **AI API와 worker를 같은 새 이미지로 반영한다.** 새 Flag는 우선 false로 유지하고 준비 상태, 공통/역할별 모델, 작업 처리 및 기존 답변 경로를 확인한다. CI가 이미지 푸시 후 Argo CD/Image Updater로 자동 반영되는 점을 고려해 승인된 Backend 배포 완료 후 AI를 병합한다.
5. **Gate·Policy를 활성화한다.** 별도 승인된 설정 변경에서 Gate=true, Policy=true로 바꾸고 새 테스트 Run의 질문 생성 → 선택지 → 단일 답변 → 모든 연결 Gap 반영 → 독립 항목 계속 분석 → 최종 검토를 확인한다. 최초 활성화는 기존 진행 Run과 분리한다.
6. **Project Context는 입력 버전을 구분해 활성화한다.** 기존 검증 결과와 조건 일치를 확인한 뒤 true로 바꾼다. 최종 목표가 세 Flag 모두 true라 해도 Gate 도입 효과와 Context 입력 변경을 구분해 기록한다.

infra dev는 Argo CD 자동 동기화 대상이다. `config.env` 변경은 ConfigMap 해시 및 API/worker Pod 교체를 유발한다. 개인 env/example 파일은 Kubernetes에 자동 전달되지 않는다. 예시 파일만 바꿔서는 배포 설정이 활성화되지 않는다. Secret 변경은 별도이며 실행 중 프로세스에 자동 반영된다고 가정하지 않는다.

새 bindings가 저장된 Run이 생긴 뒤에는 예전 AI/Backend로 단순 되돌리면 답변 연결을 처리하지 못할 수 있다. 문제가 생기면 호환 코드는 유지한 채 신규 Flag를 끄고 해당 Run을 점검한다. 이미 저장한 답변·bindings를 삭제하거나 구버전으로 강제 덮어쓰지 않는다. Flag=false가 과거 저장 데이터를 지우는 기능은 아니다.

## 증거 및 한계

로컬 증거: `/Users/mac/Documents/Project/Practical_Project/outputs/clarifier-env-review-20261217/`.

- `dev-live-snapshot.json`: 실제 Pod 이미지·digest·설정 참조·관련 Secret 키 충돌 여부
- `deployed-source-capabilities.json`: 배포 이미지 커밋의 파일 hash와 기능 미포함 확인
- `env-validation.json`: Compose 9개 조합과 Kustomize 참조 확인
- `ai-settings-validation.json`: Python 설정명·기본값·모델 fallback 확인
- `before/`, `environment-changes.diff`: 작업 시작 시점의 기존 수정 보존 및 이번 작업 diff

실제 배포/프로세스 exec/내부 API 왕복은 수행하지 않았다. 배포 지원 결론은 확인 시점 이후 다른 배포가 발생하면 달라질 수 있으므로 반영 직전에 재확인한다. 이번 검증의 API 유료 호출과 추가 비용은 0이다.
