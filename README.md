# weave-infra

Weave 실행 환경 설정 저장소. dev EKS 클러스터와 배포 설정(Kustomize·Argo CD), 관측·알림, 부하 테스트, 로컬 개발용 Docker Compose를 관리한다.

> 모놀리스 로컬은 `.env.example` → `.env`, MSA 로컬은 `.env.msa.example` → `.env.msa`를 사용한다. dev 배포는 `k8s/overlays/dev/`의 ConfigMap과 Secret을 사용한다. 로컬 비밀번호를 배포에 사용하지 않는다. Clarifier 설정 위치와 안전한 활성화 순서는 [환경변수·반영 안내](docs/clarifier-env-rollout.md)를 참고한다.

## 레포 구조

| 위치 | 내용 | 문서 |
|---|---|---|
| `eks/` | EKS 클러스터(eksctl), 노드 그룹, 애드온, Load Balancer Controller, External Secrets, IAM 정책 | [eks/README.md](eks/README.md) |
| `eks/observability/` | Prometheus·Loki·Tempo·Alloy·Grafana, 대시보드, 알림 규칙 | [README](eks/observability/README.md) |
| `eks/backup/`, `eks/s3/` | 운영 백업 설계, 문서 버킷 CORS | [backup](eks/backup/README.md), [s3](eks/s3/README.md) |
| `k8s/` | 앱 매니페스트 (Kustomize base + dev overlay) | [k8s/README.md](k8s/README.md) |
| `k8s/overlays/dev/msa/` | 백엔드 서비스 4개 (identity·project·change·billing) | [README](k8s/overlays/dev/msa/README.md) |
| `k8s/overlays/dev/ai-agent/` | AI API 서버·워커 | [README](k8s/overlays/dev/ai-agent/README.md) |
| `argocd/` | Argo CD Application, Image Updater, 롤백 절차 | [argocd/README.md](argocd/README.md) |
| `github-actions/` | GitHub Actions용 IAM 역할 (OIDC) | [README](github-actions/README.md) |
| `loadtest/` | dev 부하 테스트 (k6) | [README](loadtest/README.md) |
| `compose.local-msa.yaml`, `scripts/` | 로컬 MSA 실행과 도우미 스크립트 | [아래](#msa-로컬-실행-composelocal-msayaml), [scripts/README.md](scripts/README.md) |
| `compose.local.yaml` | 모놀리스 로컬 실행 | [아래](#모놀리스-로컬-실행-composelocalyaml) |
| `compose.observability.yaml`, `observability/` | 로컬 Prometheus·Grafana | [아래](#로컬-관측-composeobservabilityyaml) |
| `init/` | 로컬 컨테이너 초기화: S3 버킷·SQS 큐 생성, `vector` 확장, MSA 로컬 입구(nginx) 경로 규칙 | |
| `docs/` | 안내·절차 문서 | [docs/README.md](docs/README.md) |

## dev 환경

| 항목 | 내용 |
|---|---|
| 클러스터 | EKS `weave-shared-eks`(서울). t3.medium 노드 그룹 3개: 일반 2대, AI 전용 1대, 관측 전용 1대. 업무 시간(9to6)에만 띄운다 |
| 입구 | 브라우저 → CloudFront(`zipercent.cloud`) → ALB `weave-shared-alb`(HTTPS, CloudFront 요청만 받음) → 경로별로 서비스 4개에 나눔 |
| 앱 | `weave-dev-msa`: identity·project·change·billing / `weave-dev-ai-agent`: AI API 서버·워커 / `weave-dev-backend`: 모놀리스(2026-12-02 MSA 전환 후 되돌리기용) |
| 데이터 | RDS `weave-dev-db`(서비스 DB), `weave-dev-vector-db`(AI 벡터), S3 문서 버킷, SQS 요청·결과 큐 4개(큐마다 DLQ) |
| 비밀값 | Secrets Manager → External Secrets Operator → Kubernetes Secret. 값은 Git에 두지 않는다 |
| 배포 | 앱 레포 dev 머지 → ECR `dev-<SHA>` → Image Updater가 이 레포 `dev`에 태그 커밋 → Argo CD 자동 배포 |
| 관측·알림 | Prometheus·Loki·Tempo·Grafana. Alertmanager가 평일 업무 시간에 Discord로 알림 |
| 프론트 | S3 + CloudFront. 이 레포에는 배포용 IAM 역할(`github-actions/`)만 있다 |

## 문서 찾기

| 하려는 것 | 문서 |
|---|---|
| 로컬에서 MSA 띄우기 | [MSA 로컬 실행](#msa-로컬-실행-composelocal-msayaml), [docs/msa-local-migration.md](docs/msa-local-migration.md) |
| 로컬에서 화면·AI 흐름만 확인 | [docs/local-run-guide.md](docs/local-run-guide.md) |
| dev 설정값(`*.env`) 바꾸기 | [k8s/README.md](k8s/README.md), [MSA](k8s/overlays/dev/msa/README.md), [ai-agent](k8s/overlays/dev/ai-agent/README.md) |
| 배포 상태 보기·롤백 | [argocd/README.md](argocd/README.md) |
| 노드·클러스터·IAM 확인 | [eks/README.md](eks/README.md) |
| 대시보드·로그·알림 | [eks/observability/README.md](eks/observability/README.md) |
| 부하 테스트 | [loadtest/README.md](loadtest/README.md) |
| 백업·복구 | [docs/backup-restore.md](docs/backup-restore.md), [eks/backup/README.md](eks/backup/README.md) |
| 그 밖의 절차 문서 | [docs/README.md](docs/README.md) |

## 모놀리스 로컬 실행 (`compose.local.yaml`)

> dev 백엔드는 2026-12-02부터 MSA다. 개발은 [MSA 로컬 실행](#msa-로컬-실행-composelocal-msayaml)을 기준으로 한다. 모놀리스 로컬은 MSA로 데이터를 옮기기 전의 기존 환경과 [로컬 실행 가이드](docs/local-run-guide.md)에서 쓴다.

| 서비스 | 컨테이너 | 이미지 | 호스트 포트 | 용도 |
|---|---|---|---|---|
| `backend` | `weave-backend` | `../weave-backend/Dockerfile`로 빌드 | 8080 | Spring Boot API (`local` 프로필) |
| `postgres` | `weave-postgres` | `postgres:18.6` | 5432 | 메인 DB (`weave`) |
| `vector-db` | `weave-vector-db` | `pgvector/pgvector:0.8.7-pg18` | 5433 | 벡터 검색 DB (`weave_vector`) |
| `localstack` | `weave-localstack` | `localstack/localstack:3.8` | 4566 | 파일 저장소·메시지 큐 (AWS S3·SQS 대체, 버킷 `weave-dev-files`, 큐 `weave-dev-*`) |
| `ai` | `weave-ai` | `../weave-ai-agent/Dockerfile`로 빌드 | 8000 | AI API 서버 (`--profile ai`일 때만) |
| `ai-worker` | `weave-ai-worker` | `ai`와 같은 이미지 | 없음 | SQS 요청 큐 워커 (`--profile ai`일 때만) |

- 백엔드는 `postgres`와 `localstack`의 healthcheck가 통과한 뒤에 시작한다.
- `localstack`은 기동이 끝나면 `init/localstack/01-create-bucket.sh`로 버킷 `weave-dev-files`를, `02-create-queues.sh`로 SQS 큐를 만든다. 버킷과 큐까지 만들어져야 healthy가 된다.
- `vector-db`는 최초 기동 때 `init/vector-db/01-extension.sql`로 `vector` 확장을 만든다.
- 백엔드는 메인 DB에만 연결된다. `vector-db`는 AI 서버·워커(`--profile ai`)가 문서 임베딩을 저장하는 데 쓴다.

## 사전 준비

1. Docker Desktop 실행
2. `weave-backend`와 `weave-infra`를 **같은 상위 폴더**에 clone (백엔드를 `../weave-backend`에서 빌드함)
   ```
   weave/
   ├── weave-backend/
   └── weave-infra/
   ```
3. (선택) 포트나 계정을 바꾸려면 `.env` 작성. 없으면 기본값을 쓴다.
   ```bash
   cp .env.example .env
   ```

JDK는 필요 없다. 백엔드 빌드는 Docker 안에서 한다.

## 사용법

> AI 서버·워커까지 띄워 문서 업로드부터 AI 분석까지 확인하려면 [로컬 실행 가이드](docs/local-run-guide.md)를 따른다 (`--profile ai`).

모든 명령은 `weave-infra` 폴더에서 실행한다.

### 전체 실행
```bash
docker compose -f compose.local.yaml up -d --build
```
`--build`는 백엔드 코드가 바뀌었을 때 이미지를 다시 빌드한다. 코드 변경이 없으면 빼도 된다.

확인:
```bash
docker compose -f compose.local.yaml ps
docker compose -f compose.local.yaml logs backend | grep "Started WeaveApplication"

# 백엔드가 DB에 테이블을 만들었는지 (local 프로필은 ddl-auto: update)
docker exec -it weave-postgres psql -U weave -d weave -c '\dt'
```

### DB·LocalStack만 실행 (백엔드는 IDE에서 실행할 때)
```bash
docker compose -f compose.local.yaml up -d postgres vector-db localstack
```
IDE에서 백엔드를 실행하면 설정 기본값으로 그대로 붙는다.
- DB: `localhost:5432/weave`, `weave`/`weave` (`application.yml`)
- S3: `http://localhost:4566`, 버킷 `weave-dev-files` (`application-local.yml`)

### 로그 보기
```bash
docker compose -f compose.local.yaml logs -f backend
```

### 백엔드만 다시 빌드
```bash
docker compose -f compose.local.yaml up -d --build backend
```

### 중지
```bash
docker compose -f compose.local.yaml down       # 컨테이너만 삭제, DB 데이터 유지
docker compose -f compose.local.yaml down -v    # DB 데이터(볼륨)까지 삭제
```
AI 서버·워커를 `--profile ai`로 띄웠다면 끌 때도 프로필을 붙인다. 붙이지 않으면 AI 컨테이너가 남아 8000을 계속 쓴다(MSA 로컬 환경과 포트가 겹친다).
```bash
docker compose -f compose.local.yaml --profile ai down       # AI까지 컨테이너 삭제, 데이터 유지
docker compose -f compose.local.yaml --profile ai down -v    # AI까지, DB 데이터(볼륨)까지 삭제
```

## DB 접속 정보 (모놀리스, 기본값)

| | 메인 DB | 벡터 DB |
|---|---|---|
| 호스트 (내 PC에서) | `localhost:5432` | `localhost:5433` |
| 호스트 (컨테이너끼리) | `postgres:5432` | `vector-db:5432` |
| DB | `weave` | `weave_vector` |
| 계정 / 비밀번호 | `weave` / `weave` | `weave` / `weave` |

DBeaver, DataGrip처럼 내 PC에서 실행하는 프로그램은 `localhost:5432`(벡터 DB는 `localhost:5433`)로 접속한다. `postgres:5432` 같은 서비스 이름은 컨테이너끼리만 쓸 수 있다.

## LocalStack (S3)

로컬에서 AWS S3 대신 쓰는 컨테이너. 백엔드 코드는 그대로 두고 접속 주소만 바꿔서 쓴다. 배포 환경에서는 실제 S3를 쓴다.

파일 업로드 흐름 (파일은 백엔드를 거치지 않는다)
1. 백엔드에 업로드 URL 요청 (A-08) → Presigned URL(15분) 발급
2. 그 URL로 LocalStack에 파일을 직접 `PUT`
3. 백엔드에 완료 알림 (A-09) → 백엔드가 LocalStack에서 파일 존재·크기 확인

| | 값 |
|---|---|
| 주소 (내 PC에서) | `http://localhost:4566` |
| 주소 (컨테이너끼리) | `http://localstack:4566` |
| 버킷 | `weave-dev-files` |
| 리전 | `ap-northeast-2` |
| Access Key / Secret | `test` / `test` (아무 값이나 됨) |

백엔드를 컨테이너로 띄우면 `S3_ENDPOINT=http://localstack:4566`(백엔드 → LocalStack)과 `S3_PUBLIC_ENDPOINT=http://localhost:4566`(Postman·브라우저용 Presigned URL 주소)를 compose가 넣어 준다. Presigned URL은 서명에 호스트가 들어가서, 내 PC에서 접속할 수 있는 주소로 만들어야 한다.

확인:
```bash
# 버킷 목록
docker exec weave-localstack awslocal s3 ls

# 버킷 안 파일 목록
docker exec weave-localstack awslocal s3 ls s3://weave-dev-files --recursive

# 상태
curl http://localhost:4566/_localstack/health
```

- **컨테이너를 다시 만들면 올린 파일이 사라진다.** (무료 버전은 데이터를 저장하지 않음) DB의 `file_object`는 남아 있어서 다운로드 URL을 받아도 파일이 없다. 파일 테스트를 처음부터 다시 하려면 DB도 같이 비운다 (`down -v`).
- 이미지 버전을 `3.8`로 고정했다. `latest`는 버전에 따라 인증 토큰을 요구할 수 있다.

## LocalStack (SQS)

백엔드 ↔ AI 서버 비동기 연동(요청·결과 전달)에 쓰는 큐. dev(AWS)와 같은 이름·구성(Standard 큐, 큐마다 DLQ, 최대 수신 3회)으로 만든다.

| 큐 | 방향 | Visibility Timeout (로컬) |
|---|---|---|
| `weave-dev-index-request` | 백엔드 → AI (문서 색인 요청) | 300초 |
| `weave-dev-analysis-request` | 백엔드 → AI (항목 분해·범위 분석·영향 산정 요청, `analysisType`으로 구분) | 300초 |
| `weave-dev-index-result` | AI → 백엔드 (색인 결과) | 60초 |
| `weave-dev-analysis-result` | AI → 백엔드 (분석 결과) | 60초 |

- DLQ는 `<큐 이름>-dlq`. 메시지를 3번 받고도 지우지 못하면 DLQ로 옮겨진다. DLQ는 14일, 메인 큐는 4일 보관한다.
- 큐 주소 (내 PC에서): `http://sqs.ap-northeast-2.localhost.localstack.cloud:4566/000000000000/<큐 이름>` (`localhost:4566`으로 접속해도 된다)
- 로컬 Visibility Timeout은 개발용으로 넉넉하게 잡았다. dev 값은 처리 시간을 측정한 뒤 정한다.
- S3와 같이 **컨테이너를 다시 만들면 큐와 남은 메시지가 사라지고**, 기동할 때 큐를 다시 만든다.

확인:
```bash
# 큐 목록
docker exec weave-localstack awslocal sqs list-queues

# 큐에 쌓인 메시지 수
docker exec weave-localstack awslocal sqs get-queue-attributes \
  --queue-url http://sqs.ap-northeast-2.localhost.localstack.cloud:4566/000000000000/weave-dev-analysis-request \
  --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible
```

## 자주 겪는 문제

- **`port is already allocated` (5432)**
  `weave-backend/compose.yaml`의 DB나 로컬에 설치된 PostgreSQL이 이미 5432를 쓰고 있다. 그쪽을 끄거나 `.env`에서 `POSTGRES_PORT`를 바꾼다.
- **`init/vector-db`의 SQL이 실행되지 않음**
  초기화 스크립트는 볼륨이 비어 있는 최초 기동 때만 실행된다. 다시 실행하려면 `down -v` 후 재기동.
- **`.env`에서 DB 이름·계정을 바꿨는데 반영되지 않음**
  위와 같은 이유. 기존 볼륨에는 처음 만든 계정이 그대로 남아 있다. `down -v` 후 재기동.
- **`port is already allocated` (4566)**
  다른 LocalStack이 이미 떠 있다. `docker ps`로 확인 후 끄거나 `.env`에서 `LOCALSTACK_PORT`를 바꾼다. (포트를 바꾸면 IDE 실행 시 백엔드에 `S3_ENDPOINT=http://localhost:<포트>`도 넣어야 한다)
- **`weave-localstack`이 healthy가 되지 않음**
  `docker compose -f compose.local.yaml logs localstack`에서 `[init] S3 버킷` 로그를 확인한다. `init/localstack/01-create-bucket.sh`에 실행 권한이 없으면 스크립트가 실행되지 않는다 (`chmod +x`).
- **Postman에서 업로드 시 `403 SignatureDoesNotMatch`**
  URL이 만료됐거나(15분), `Content-Type: application/pdf` 헤더가 빠졌거나, `X-Dev-*` 헤더가 붙어 있다.
- **백엔드가 `ddl-auto` 관련 오류로 안 뜸**
  컨테이너는 `local` 프로필(`ddl-auto: update`)로 실행된다. `SPRING_PROFILES_ACTIVE`를 바꾸지 않았는지 확인.

## 참고

- PostgreSQL 18 이미지부터 데이터 경로가 `/var/lib/postgresql/18/docker`로 바뀌어, 볼륨을 `/var/lib/postgresql`에 마운트한다. 예전처럼 `/var/lib/postgresql/data`에 마운트하면 기동에 실패한다.
- 파일 이름은 Docker 권장 형식인 `compose.*`를 따른다. ([Docker 문서](https://docs.docker.com/compose/intro/compose-application-model/))

## MSA 로컬 실행 (`compose.local-msa.yaml`)

모놀리스 대신 MSA(`weave-msa`)의 서비스 4개와 AI 서버를 함께 띄운다. 프론트를 붙여 화면에서 직접 눌러 보거나, 서비스 간 HTTP 통신, SQS 요청·결과 큐, AI 처리까지 로컬에서 확인할 때 쓴다.

### 가장 쉬운 방법: `scripts/msa-local.sh`

처음 MSA로 전환하거나 OpenAI/Bedrock을 바꾸려면 [로컬 MSA 전환 및 모델 변경 가이드](docs/msa-local-migration.md)를 참고한다. `bash scripts/msa-migrate.sh`는 최초 설정, `bash scripts/msa-local.sh model openai|bedrock`은 모델 전환을 맡는다. 데이터 이전 모드는 기존 MSA 볼륨이 없는 경우에만 사용한다.

```bash
./scripts/msa-local.sh start      # 전체 띄우기 + 기동·경로 확인 + 접속 안내 (.env.msa가 없으면 만들어 줌)
./scripts/msa-local.sh update --dry-run  # 현재 소스 기준 교체 계획만 확인(원격 갱신·교체 없음)
./scripts/msa-local.sh update     # 앱 최신 dev 받기 → 선택 빌드 → 작업 종료 대기 → 앱 교체
./scripts/msa-local.sh dev        # 미커밋 로컬 작업 트리·worktree 비공개 스냅샷 빌드 → 안전한 앱 교체(원격 pull 없음)
./scripts/msa-local.sh frontend   # 다른 창에서: 프론트를 gateway에 붙여 실행 → 브라우저 http://localhost:5173
./scripts/msa-local.sh code       # 회원가입 인증번호 보기 (로컬은 메일 대신 identity 로그에 찍힘)
./scripts/msa-local.sh status     # 컨테이너 상태와 큐에 쌓인 메시지 수
./scripts/msa-local.sh logs change-service   # 서비스 로그
./scripts/msa-local.sh check      # gateway를 통해 서비스 4개에 닿는지 확인
./scripts/msa-local.sh accounts   # 서비스별 DB 계정이 생기기 전에 만든 데이터에 계정·권한 적용(데이터 유지)
./scripts/msa-local.sh backup     # 서비스 DB·지식베이스 벡터·문서 원본(MinIO)·임베딩 설정 백업(.msa-backups, Git 제외)
./scripts/msa-local.sh rehearsal  # 최근 백업을 일회용 DB로 복원해 복구 검증(자동 정리) · backups로 목록
./scripts/msa-local.sh stop       # 끄기 (데이터 유지). reset은 데이터까지 삭제
```

백업 대상·RPO/RTO·운영 RDS/S3 자동화 설계와 복구 리허설 기록 방법은 [백업·복구 가이드](docs/backup-restore.md)와 [운영 백업 설계](eks/backup/README.md)를 따른다.

기존 환경의 최신 코드 반영은 [로컬 갱신·교체 안내](docs/msa-local-update.md)를 따른다. `update ai` 또는 `dev ai`처럼 범위를 선택할 수 있으며, DB·큐·벡터 DB와 다른 검증 스택은 재생성하지 않는다. `dev` 모드는 원격 pull이나 파일 감시 없이 명시한 작업 경로의 미커밋 코드를 비공개 스냅샷으로 빌드하며, FE는 기존 로컬 Vite 개발 서버를 그대로 사용한다.

화면에서 확인하는 순서: `start` → `frontend` → 브라우저에서 이메일로 회원가입(인증번호는 `code`) → 로그인 → 회사·프로젝트 만들기 → 변경 요청 등. 구글 로그인은 클라이언트 ID를 따로 넣지 않으면 안 되니 이메일 가입을 쓴다. 프론트는 `../weave-frontend`에 있어야 하고, 처음이면 `npm install`을 자동으로 한다.

메일 발송과 Gmail 계정 연동은 `.env.msa`의 `MAIL_*`·`GMAIL_*` 값을 채워 켤 수 있다. 값을 비워 두면 메일은 로그로 확인하고 Gmail 연동 API는 비활성화된다.

### 구성

| 서비스 | 컨테이너 | 빌드 | 호스트 포트(`.env.msa.example`) | 용도 |
|---|---|---|---|---|
| `identity-service` | `weave-msa-identity` | `../weave-msa/identity-service/Dockerfile` | 8084 | 인증·회사·회원·권한 |
| `project-service` | `weave-msa-project` | `../weave-msa/project-service/Dockerfile` | 8083 | 프로젝트·문서·기준선·단가표 |
| `change-service` | `weave-msa-change` | `../weave-msa/change-service/Dockerfile` | 8085 | 변경 요청·견적·합의·AI 분석 요청 |
| `billing-service` | `weave-msa-billing` | `../weave-msa/billing-service/Dockerfile` | 8082 | 실행·검수·청구·정산 |
| `ai-agent` | `weave-msa-ai-agent` | `../weave-ai-agent/Dockerfile` | 8000 | AI API 서버(서비스가 HTTP로 부름) |
| `ai-worker` | `weave-msa-ai-worker` | `../weave-ai-agent/Dockerfile`(같은 이미지) | 없음(큐만 처리) | SQS 요청 큐에서 메시지를 꺼내 처리하는 워커. 밖에서 접속하지 않아 포트를 열지 않는다 |
| `backend-gateway` | `weave-msa-backend-gateway` | `nginx:1.27-alpine` | 8080 | 로컬 입구(운영 Ingress 역할): 사용자 API `/api/v1`을 서비스 4개에 경로로 나눠 보냄 |
| `postgres` | `weave-msa-postgres` | `pgvector/pgvector:pg16` | 5432 | 서비스별 스키마(`identity`·`project`·`change`·`billing`)와 서비스별 계정 |
| `vector-db` | `weave-msa-vector-db` | `pgvector/pgvector:0.8.7-pg18` | 5433 | AI 문서 임베딩 전용 벡터 DB (`weave_vector`) |
| `localstack` | `weave-msa-localstack` | `localstack/localstack:3.8` | 4566 | SQS 큐 `weave-dev-*`. S3 버킷도 만들지만 앱은 MinIO를 쓴다 |
| `minio` | `weave-msa-minio` | `cgr.dev/chainguard/minio` | 9000(API), 9001(콘솔) | 문서 원본 저장소 (S3 호환, 버킷 `weave-dev-files`). 계정은 compose 기본값이고 `.env.msa`에 `MINIO_ROOT_USER`·`MINIO_ROOT_PASSWORD`를 넣으면 바뀐다 |
| `minio-init` | `weave-msa-minio-init` | `localstack/localstack:3.8` | 없음 | MinIO에 버킷 `weave-dev-files`가 없으면 만들고 끝난다 |

- `weave-msa`와 `weave-ai-agent`도 `weave-infra`와 같은 상위 폴더에 clone되어 있어야 한다.
- AI를 함께 실행하려면 `weave-ai-agent`를 `dev` 최신으로 받아야 한다(`weave-ai-agent #107` 이후 코드가 필요하며, 이전 코드에서는 AI의 백엔드 호출이 실패한다).
- 각 서비스는 시작할 때 자기 스키마를 만든다(Flyway). AI 벡터는 서비스 DB와 분리된 `vector-db`에 저장한다.
- 벡터 DB를 분리했으므로 이미 색인한 문서는 다시 색인해야 한다. 예전 서비스 DB의 `public.chunk_embedding`은 더 이상 사용하지 않는다.
- 프론트와 API 호출은 `backend-gateway`(`http://localhost:8080`) 하나로 한다. 프론트의 기본 백엔드 주소와 같아 프론트를 그대로 붙일 수 있다. 경로 규칙(`init/backend-gateway/default.conf`)은 **운영 k8s Ingress 규칙과 같게 유지**한다. 같은 `/api/v1/projects` 아래를 여러 서비스가 나눠 가져서 더 구체적인 규칙이 먼저다(`/projects/{id}/change-requests/{id}/margin-preview`→project, `/projects/{id}/members`→identity, `/projects/{id}/change-requests`·`evidences`·`request-items`→change, 나머지 `/projects`→project).
- AI 서버는 project·change 주소를 직접 받는다(`BACKEND_PROJECT_BASE_URL`·`BACKEND_CHANGE_BASE_URL`). 운영의 외부용 Ingress에는 `/internal`을 올리지 않는다.

### DB 계정

서비스마다 자기 계정으로 접속하고 **자기 스키마만** 쓸 수 있다. 다른 서비스 스키마나 원본(`public`)을 읽거나 쓰면 DB가 권한 오류를 낸다.

| 계정 | 쓰는 곳 | 로컬 비밀번호 |
|---|---|---|
| `identity_app`·`project_app`·`change_app`·`billing_app` | 각 서비스 | 계정 이름과 같음(`.env.msa`에서 바꿀 수 있음) |
| `weave_cutover` | 데이터 전환(원본 읽기·서비스 데이터 쓰기만) | `weave_cutover` |
| `weave` | 관리 계정(초기화, 직접 들여다볼 때, AI 색인 벡터) | `weave` |

- 계정·권한 정의는 **weave-msa에 있는 파일을 그대로 쓴다**(`../weave-msa/docker/postgres`). weave-msa를 서비스별 계정이 들어간 dev(#36 이후)로 받아 둬야 한다. 없으면 `start`가 알려 주고 멈춘다.
- 계정은 DB 데이터가 빈 첫 기동 때 만들어진다. **계정 분리 전에 만든 데이터**면 `start`가 서비스를 띄우기 전에 멈추고 방법을 알려 준다: 데이터를 지워도 되면 `reset`, 남기려면 `accounts`(기존 테이블 소유자도 서비스 계정으로 옮긴다) 후 다시 `start`.

### 설정 파일

```bash
[ -f .env.msa ] || cp .env.msa.example .env.msa   # 이미 있으면 덮어쓰지 않음
```
- 항상 `--env-file .env.msa`로 실행한다. 주지 않으면 compose가 모놀리스용 `.env`를 읽는다.
- 호스트 포트는 모놀리스 로컬 환경과 같은 번호다(입구 8080, Postgres 5432, 벡터 DB 5433, LocalStack 4566, AI 8000). MinIO(9000·9001)는 MSA에만 있다. **모놀리스 환경과 동시에 띄우지 않는다.** `start`가 포트를 먼저 확인하고, 이미 쓰는 프로그램이 있으면 알려 주고 멈춘다. 동시에 띄워야 하면 `.env.msa`에서 포트를 바꾼다.
- MSA AI의 기본 동작값은 `weave-ai-agent/.env.example`을 따른다: OpenAI(`AI_AGENT_MODE=llm`, `AI_LLM_PROVIDER=openai`, `AI_EMBED_PROVIDER=openai`)이며 OpenAI 키는 `.env.msa`의 `LLM_API_KEY`에 넣는다. `.env.msa`에서 AI 값을 지우면 compose는 키 없이 뜨는 fixture·fake로 동작한다. 키 없이 띄우려면 `AI_AGENT_MODE=fixture`, `AI_LLM_PROVIDER=fake`, `AI_EMBED_PROVIDER=fake`로 바꿀 수 있지만 **AI 총괄 실행은 첫 판단에서 `fake 응답 부족`으로 멈춘다.** Bedrock은 `AI_LLM_PROVIDER=bedrock`, `AI_LLM_MODEL`, `AI_EMBED_PROVIDER=bedrock`, `AI_EMBED_MODEL`, `AI_PDF_TRANSCRIBE_PROVIDER=bedrock`과 AWS 자격 증명을 `.env.msa`에 넣는다. 예전에 `AGENT_MODE`·`EMBED_PROVIDER`를 사용했다면 `AI_AGENT_MODE`·`AI_EMBED_PROVIDER`로 이름을 바꾼다.
- MSA identity는 `scripts/msa-local.sh start` 때 `.local-keys/jwt-private.pem`(PKCS#8)과 `.local-keys/jwt-key-id`가 없을 때만 만들고, identity에만 RSA 개인키를 전달한다. `.env.msa`에 `APP_JWT_RSA_PRIVATE_KEY`와 `APP_JWT_RSA_KEY_ID`를 직접 넣으면 그 값이 우선한다. 키를 지우거나 바꾸면 기존 토큰은 무효가 되므로 다시 로그인해야 한다. 다른 서비스는 `APP_JWT_JWK_SET_URI`로 identity의 JWKS 공개키를 읽고, 기존 `APP_JWT_SECRET_BASE64`도 전환 기간 동안 유지한다. `start`와 `check`가 JWKS의 `kid` 존재를 확인한다. 스크립트 없이 `docker compose up`을 직접 실행하면 RSA 키가 전달되지 않아 HS256으로 동작한다.
- 테스트 문서만 사용한다. 분석·색인 내용은 설정한 외부 LLM 또는 임베딩 provider로 전송된다.
- Bedrock은 본인 AWS 계정에 해당 모델의 `bedrock:InvokeModel` 권한이 필요하며, 배포 환경의 Pod 역할 권한과는 별개다. AWS 자격 증명은 `aws login --profile <프로필>` 뒤 `aws configure export-credentials --profile <프로필> --format env`가 출력하는 세 줄을 `.env.msa`에 넣는다(임시 키라 만료되면 다시 넣고 AI를 다시 띄운다).
- 임베딩 공급자를 바꾸면 기존 색인 벡터와 섞이지 않도록 문서를 다시 올리거나 `./scripts/msa-local.sh reset`으로 초기화한다.

### 직접 명령으로 실행·확인·중지 (스크립트를 쓰지 않을 때)

```bash
# 전체 (AI 포함)
docker compose --env-file .env.msa -f compose.local-msa.yaml up -d --build

# AI 없이 서비스·큐만 (요청 큐에 메시지가 남는지 볼 때. postgres·localstack은 함께 뜬다)
docker compose --env-file .env.msa -f compose.local-msa.yaml up -d --build \
  identity-service project-service change-service billing-service

# 상태·로그
docker compose --env-file .env.msa -f compose.local-msa.yaml ps
docker compose --env-file .env.msa -f compose.local-msa.yaml logs -f change-service

# 큐에 쌓인 메시지 수 (요청·결과 큐와 DLQ)
docker exec weave-msa-localstack sh -c 'for q in $(awslocal sqs list-queues --query "QueueUrls[]" --output text); do echo "$q $(awslocal sqs get-queue-attributes --queue-url $q --attribute-names ApproximateNumberOfMessages --query Attributes.ApproximateNumberOfMessages --output text)"; done'

# 중지
docker compose --env-file .env.msa -f compose.local-msa.yaml down       # 데이터 유지
docker compose --env-file .env.msa -f compose.local-msa.yaml down -v    # DB·LocalStack 데이터까지 삭제
```

`local` 프로필이라 서비스 API는 개발용 헤더(`X-Dev-Company-Id`, `X-Dev-Member-Id`, `X-Dev-Member-Role`)로 호출할 수 있다. 단, identity의 사용자 API 일부(프로젝트 멤버 등)는 실제 로그인 토큰이 필요하다.

### 주의

- **AI를 띄운 상태에서 요청 큐를 들여다보지 말 것.** AI 워커가 바로 가져가 큐가 비어 보인다. 발행만 보려면 AI 없이 띄운다. 띄운 뒤 AI 워커만 끄는 것도 안 된다(꺼지기 직전 워커의 수신 요청이 새 메시지를 가져가 한동안 보이지 않는다).
- **AI 서버는 PDF만 색인한다.** 다른 형식은 결과 없이 건너뛰어 문서 상태가 요청됨(`PENDING`)에 머문다.
- 큐 주소의 `000000000000`은 LocalStack의 가짜 AWS 계정 번호다. 실제 AWS에서는 계정 번호가 들어간다.

## 로컬 관측 (`compose.observability.yaml`)

내 PC에서 띄운 앱의 메트릭을 보는 Prometheus·Grafana다. dev 클러스터의 관측은 [eks/observability](eks/observability/README.md)를 본다.

| 서비스 | 주소 | 내용 |
|---|---|---|
| `prometheus` | http://localhost:9090 | `observability/prometheus.yml`의 대상을 15초마다 수집, 7일 보관 |
| `grafana` | http://localhost:3000 | Prometheus 데이터 소스와 대시보드 2개(`weave-backend-local`, `weave-ai-local`)를 자동 등록 |

```bash
docker compose -f compose.observability.yaml up -d
docker compose -f compose.observability.yaml down      # 수집 데이터(볼륨)는 남는다
```

- 수집 대상은 호스트의 백엔드 `8081`(`/actuator/prometheus`)과 AI `8000`(`/metrics`)이다. 앱이 그 포트로 메트릭을 열고 있을 때만 수집된다. 모놀리스 Compose는 백엔드의 8080만 연다.
- Prometheus(9090)와 Grafana(3000)는 `127.0.0.1`에만 열어 다른 PC에서는 접속할 수 없다.
