# dev AI Agent (weave-dev-ai-agent)

AI API 서버와 SQS 워커를 dev 클러스터에 올리는 설정이다. 이미지는 weave-ai-agent 레포 CI가 ECR `weave-ai-agent`에 올리고, Image Updater가 이 폴더 `kustomization.yaml`의 태그를 바꾼다([argocd README](../../../../argocd/README.md)).

| 리소스 | 주소·실행 | 하는 일 |
|---|---|---|
| `weave-ai-agent` (Deployment, Service) | `http://weave-ai-agent.weave-dev-ai-agent:8000` | AI API 서버. MSA change·project가 HTTP로 부른다. 외부 Ingress는 없다 |
| `weave-ai-agent-worker` (Deployment) | `python -m app.worker`, 포트 없음 | SQS 요청 큐(색인·분석)에서 메시지를 받아 처리하고 결과 큐로 보낸다 |

두 Deployment는 같은 이미지·ServiceAccount(`weave-ai-agent`)·ConfigMap·Secret을 쓴다. ServiceAccount가 같아 Pod Identity로 같은 역할(`weave-dev-ai-agent-ns-role`)의 S3·SQS·Bedrock 권한을 받는다.

```
k8s/base/ai-agent/          Deployment(API·워커), Service, HPA, PDB, ServiceAccount, monitoring 수집 허용
k8s/overlays/dev/ai-agent/
  kustomization.yaml        네임스페이스, 이미지 태그(Image Updater가 갱신), ConfigMap 생성, DLP 패치
  config.env                비밀이 아닌 설정: 모델, MSA 주소, SQS 큐, 워커 슬롯, DLP 스위치 등
  mail-dlp.env              수집 메일 분류 DLP 스위치 (API 서버 전용 ConfigMap)
  mail-dlp.yaml             API 서버에 NER 인증서와 메일 DLP 환경 변수 연결
  worker-dlp.yaml           워커에 NER 인증서 연결
  external-secret.yaml      Secrets Manager → Secret weave-ai-agent-secret
  secret-store.yaml         Secrets Manager 연결
  network-policy.yaml       RDS, MSA 양방향, Alloy, NER, (되돌리기용) 모놀리스
  namespace.yaml            Prune=false (Argo CD가 네임스페이스를 지우지 않게)
```

확인(클러스터를 바꾸지 않음): `kubectl kustomize k8s/overlays/dev/ai-agent`

## 배치와 자원

| | API 서버 | 워커 |
|---|---|---|
| 노드 | AI 전용 노드 그룹 `weave-ng-ai` (nodeSelector·toleration `weave.io/role=ai`) | 같음 |
| requests / limits | CPU 250m, 메모리 512Mi / 1Gi | CPU 500m, 메모리 2Gi / 3Gi |
| 개수 | HPA 최소 1·최대 1 (CPU 70%) | 1 고정 |
| 교체 방식 | 새 Pod가 Ready가 된 뒤 기존 Pod 종료 (`maxSurge: 1`, `maxUnavailable: 0`) | `Recreate`: 기존 워커를 먼저 내린다 |
| 종료 유예 | 60초 | 300초 (처리 중인 메시지를 끝내고 종료) |
| 상태 확인 | `/health` (기동은 최대 2분까지 기다림) | 없음. 프로세스가 죽으면 컨테이너가 다시 뜬다 |

- 워커는 색인할 때 PDF 파서(docling)가 모델을 메모리에 올려 2Gi를 넘기도 한다. 그래서 2Gi를 예약하고 전용 노드에 둔다.
- 워커 배포 중에는 공백이 생긴다(처리 중 메시지 마무리 최대 5분 + 기동). 그동안 요청은 SQS에 쌓였다가 새 워커가 처리한다.
- 처리하다 멈춘 메시지는 Visibility Timeout이 지나면 다시 받는다. 3번 실패하면 DLQ로 간다.
- API 서버 HPA 최대치를 2 이상으로 올리기 전에 확인한다. 실행 상태 일부를 Pod 안 파일에 써서 Pod마다 상태가 달라질 수 있다.

## 설정 바꾸기

| 바꿀 것 | 위치 | 반영 |
|---|---|---|
| 모델, 기능 스위치, 주소 등 | `config.env` | PR 머지 → Argo CD 배포. ConfigMap 이름 해시가 바뀌어 API 서버와 워커가 모두 다시 뜬다 |
| 메일 분류 DLP | `mail-dlp.env` | 위와 같다. API 서버만 다시 뜬다 |
| 비밀값 (API 키 등) | Secrets Manager `weave/dev/ai-agent` | ExternalSecret이 1시간 안에 Secret을 갱신한다. 떠 있는 Pod에는 반영되지 않으므로 `kubectl rollout restart`로 다시 띄운다 (사용자가 직접) |

| Secrets Manager | 읽는 값 | Pod 환경 변수 |
|---|---|---|
| `weave/dev/ai-agent` | 모든 키 (LLM·임베딩·PDF 전사 API 키, DLP 승인 목록 등) | 키 이름 그대로 |
| `weave-dev-ai-db-credentials` | 벡터 DB 접속 정보 (RDS 담당이 만든 것) | `VECTOR_DB_*` |
| `weave/dev/backend` | `INTERNAL_SERVICE_TOKEN` | `BACKEND_INTERNAL_TOKEN` |

- Secret과 ConfigMap에 같은 이름의 키가 있으면 Secret 값이 이긴다(`envFrom`에서 Secret이 뒤에 있다). 같은 이름을 양쪽에 두지 않는다.
- 로컬 Compose는 `AI_` 접두사가 붙은 이름을 쓰지만, `config.env`는 AI 설정 이름을 그대로 쓴다.
- 모델·기능 스위치는 AI 팀과 맞춘 값이다. 바꾸기 전에 AI 팀에 확인한다. Clarifier 설정은 [Clarifier 반영 순서](../../../../docs/clarifier-env-rollout.md)를 따른다.

## 워커 동시 처리

| 설정 | 값 | 뜻 |
|---|---|---|
| `WORKER_CONCURRENCY` | 4 | 워커 하나가 동시에 처리하는 전체 상한 |
| `WORKER_INDEX_CONCURRENCY` | 1 | 색인 전용 슬롯 |
| `WORKER_ANALYSIS_CONCURRENCY` | 3 | 분석 전용 슬롯 |

큐별 슬롯 합계는 전체 상한 이하여야 한다. 이미지와 설정이 맞지 않으면 워커 기동이 거부될 수 있으므로, 바꿀 때는 [AI 워커 4/1/3 설정 반영](../../../../docs/worker-concurrency-rollout.md)의 순서를 따른다.

## DLP (외부 전송 전 개인정보 보호)

외부 LLM·임베딩으로 보내기 전에 개인정보를 가린다. 스위치는 두 파일에 있다.

| 경로 | 스위치 | 2026-12-21 값 |
|---|---|---|
| 수집 메일 분류 (API 서버) | `mail-dlp.env`의 `DLP_ENABLED` | 켬 |
| Agent 1 | `config.env`의 `DLP_AGENT1_ENABLED` | 켬 |
| Agent 2·3, 임베딩, PDF | `config.env`의 `DLP_AGENT2_ENABLED`, `DLP_AGENT3_ENABLED`, `DLP_EMBEDDING_ENABLED`, `DLP_PDF_ENABLED` | 끔. 시연 기간에만 일시 해제했다(#168). 시연이 끝나면 되돌린다 |

- 승인된 프로젝트에만 적용한다. 승인 목록은 Secrets Manager `weave/dev/ai-agent`의 `DLP_*_PROJECTS`에 있고, `config.env`의 `DLP_PILOT_SHA256`이 그 목록의 해시와 맞아야 한다.
- 개인정보 탐지는 `weave-dev-ner` 네임스페이스의 `zipper-ner`(TCP 8080, mTLS)를 부른다. NER 배포 설정은 이 저장소에 없다.
- 인증서 Secret `zipper-ner-client-api-tls`(API 서버)와 `zipper-ner-client-worker-tls`(워커)를 읽기 전용으로 붙인다. 없어도 Pod는 뜨지만(optional), 켠 상태에서 인증서가 없으면 분류기가 외부 전송을 보류한다.
- 보호를 끄면 원문이 외부로 나갈 수 있다. 켜고 끄는 순서와 복구는 [개발 서버 DLP 검증과 복구](../../../../docs/dlp-pilot.md)를 따른다.

## 통신 규칙 (`network-policy.yaml`)

기본 차단·DNS·AWS 443은 `base/common`, monitoring 수집 허용은 `base/ai-agent`에 있다. 이 폴더에는 dev에만 해당하는 규칙을 둔다.

| 방향 | 상대 | 포트 |
|---|---|---|
| 나감 | RDS 벡터 DB (VPC 대역 `10.0.0.0/16`) | 5432 |
| 들어옴 | MSA change(분석 요청), project(문서 등록 판단) | 8000 |
| 나감 | MSA project·change 내부 API | 8080 |
| 나감 | monitoring Alloy (OTLP HTTP, 트레이스) | 4318 |
| 나감 | `weave-dev-ner` NER (API 서버: 메일 분류, 워커: 분석·색인) | 8080 |
| 양방향 | 모놀리스 `weave-dev-backend`. 되돌리기 기간이 끝나면 지운다 | |

## 상태 확인

```bash
kubectl get pods -n weave-dev-ai-agent -o wide       # AI 노드에 떠 있는지
kubectl get externalsecret -n weave-dev-ai-agent     # SecretSynced인지
kubectl top pod -n weave-dev-ai-agent                # 워커 메모리 (색인 중에는 2Gi 가까이 오를 수 있다)
kubectl logs -n weave-dev-ai-agent deploy/weave-ai-agent-worker --tail=100
```
