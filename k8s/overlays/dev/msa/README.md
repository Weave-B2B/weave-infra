# dev MSA (weave-dev-msa)

모놀리스(`weave-dev-backend`)를 대신하는 MSA 서비스 4개입니다. 이미지는 weave-msa 레포 CI가 서비스별 ECR 저장소(`weave-<서비스>`)에 올립니다.

2026-12-02 전환을 마쳤고, 지금은 이 서비스 4개가 dev 백엔드입니다. 아래 [전환 순서](#전환-순서)는 전환 기록이자 다시 전환할 때 따를 순서입니다. 평소 운영에 필요한 내용은 [운영 설정](#운영-설정)에 있습니다.

| 리소스 | 주소(클러스터 안) | 하는 일 |
|---|---|---|
| `identity-service` | `http://identity-service.weave-dev-msa:8080` | 로그인·JWT 발급(RS256)·JWKS·회사·구성원·감사, 메일(SMTP) |
| `project-service` | `http://project-service.weave-dev-msa:8080` | 프로젝트·문서·기준선·단가표, S3, SQS index 큐 |
| `billing-service` | `http://billing-service.weave-dev-msa:8080` | 실행·검수·청구 |
| `change-service` | `http://change-service.weave-dev-msa:8080` | 변경 요청·범위·견적·합의·실행·AI 분석·Gmail, SQS analysis 큐 |

```
k8s/base/msa/<서비스>/      Deployment, Service, HPA, PDB, ServiceAccount, monitoring 수집 허용 (base/backend와 같은 구조)
k8s/overlays/dev/msa/
  kustomization.yaml        네임스페이스, 이미지 태그, configMapGenerator(common.env + <서비스>.env)
  common.env, <서비스>.env   설정 (모놀리스 config.env를 서비스별로 나눔)
  external-secret.yaml      weave-msa-common(DB_URL, weave/dev/backend) + 서비스별 <서비스>-service-secret(weave/dev/msa/<서비스>)
  network-policy.yaml       ALB→서비스, 서비스 간, RDS, ai-agent 양방향, SMTP, Alloy
  ingress.yaml              Ingress 5개: 서비스별 4개 + project 우선 규칙 1개 (같은 ALB 그룹, group.order로 경로 우선순위)
  otel-config.yaml          트레이스 필터: 헬스체크·메트릭 수집 요청은 트레이스를 남기지 않는다
  <서비스>-otel-patch.yaml   서비스마다 otel-config.yaml을 붙이는 패치
```

확인(클러스터를 바꾸지 않음): `kubectl kustomize k8s/overlays/dev/msa`

## 운영 설정

### 배포 방식

- 새 Pod가 Ready가 된 뒤 기존 Pod를 내립니다(`maxSurge: 1`, `maxUnavailable: 0`). 새 Pod가 Pending이거나 기동에 실패해도 기존 Pod가 계속 요청을 받습니다. (이전에는 기존 Pod를 먼저 내려 배포마다 약 40초~2분 끊겼습니다.)
- Argo CD sync-wave로 identity(1) → project(2) → change(3) → billing(4) 순서로 하나씩 교체합니다. 앞 서비스가 Healthy가 된 뒤 다음으로 넘어가므로, 배포 중 추가로 필요한 메모리는 새 Pod 1개분입니다.
- 새 Pod는 가능하면 Prometheus가 있는 노드를 피합니다(preferred anti-affinity). 자리가 없으면 그 노드에도 뜹니다.
- 종료할 때는 ALB가 대상을 빼는 동안(preStop 10초) 요청을 더 받고, 최대 60초 안에 정상 종료합니다.
- 롤백 절차는 [argocd README](../../../../argocd/README.md#롤백)에 있습니다.

### 자원

| 서비스 | requests (CPU / 메모리) | limits (메모리) | sync-wave |
|---|---|---|---|
| identity | 100m / 512Mi | 768Mi | 1 |
| project | 100m / 640Mi | 1Gi | 2 |
| change | 100m / 640Mi | 1Gi | 3 |
| billing | 100m / 512Mi | 768Mi | 4 |

- JVM heap은 memory limit의 75%입니다(이미지의 `-XX:MaxRAMPercentage=75.0`). CPU limit은 두지 않습니다.
- HPA는 최소 1·최대 1입니다. 노드 메모리 여유가 생기면 최대 2로 되돌립니다([이유](../../../README.md#배포-방식과-자원)).

### 상태 확인 경로

| 확인 | 경로 | 비고 |
|---|---|---|
| startup | `/livez` (8080) | 5초 간격, 최대 3분. 첫 기동 때 Flyway가 스키마를 만든다 |
| liveness | `/livez` (8080) | 10초 간격, 3번 실패하면 재시작 |
| readiness | `/readyz` (8080) | 5초 간격. ALB 대상 상태 확인도 `/readyz` |
| 메트릭 | `/actuator/prometheus` (8081) | Prometheus만 수집한다. 외부에 열지 않는다 |

### 외부 경로 (`ingress.yaml`)

- ALB는 group.order가 작은 Ingress의 규칙부터 봅니다: 5 project 우선 규칙(`margin-preview`) → 10 identity → 20 change → 30 billing → 90 project(나머지 `/api/v1/projects/**`).
- 로컬 MSA 입구(`init/backend-gateway/default.conf`)와 같은 규칙입니다. 한쪽을 고치면 다른 쪽도 고칩니다. 새 API 접두어가 생기면 양쪽에 추가합니다(빠지면 project로 가거나 ALB 기본 응답 404가 됩니다).
- `/internal/**`, `/.well-known/**`, actuator(8081)는 외부에 노출하지 않습니다.
- ALB는 CloudFront에서 오는 HTTPS(443) 요청만 받습니다. 공통 annotation(인증서, prefix list 등)은 ALB 그룹 전체 설정이라 Ingress 5개가 모두 같은 값이어야 합니다.

### 트레이스 필터

`otel-config.yaml`을 네 서비스에 붙여(`<서비스>-otel-patch.yaml`) 헬스체크·메트릭 수집 요청(`/livez`, `/readyz`, `/actuator/prometheus`)의 서버 span을 버립니다. 나머지 요청은 그대로 Alloy를 거쳐 Tempo로 갑니다.

## 전환 순서

명령은 모두 사용자가 직접 실행합니다. 전환은 두 번의 PR로 나눕니다.

- **1단계 PR**(이 폴더를 처음 추가한 PR): MSA를 띄우되 외부 트래픽·SQS·Gmail은 끈 상태. 모놀리스는 계속 운영한다
- **1.5단계**(PR 없음): 모놀리스를 내리고 데이터를 옮긴다. 점검 시간은 여기부터 2단계 확인까지다
- **2단계 PR**: Ingress를 켜고 SQS·Gmail을 켜고 ai-agent를 내부 라우터로 돌린다 (라우터는 전환 뒤 ai-agent가 project·change를 직접 부르게 되면서 제거함)

데이터를 옮기기 전에 MSA가 요청·큐 메시지를 받으면, 아직 없는 데이터로 처리하다 실패하거나 빈 스키마에 데이터가 먼저 생겨 이전 스크립트가 중단됩니다(대상 테이블이 비어 있어야 함). 그래서 1단계는 조용히 띄우기만 합니다.

### 0. 사전 준비 (AWS)

1. **DB 계정·스키마 분리** (weave-msa `docker/postgres/01-create-roles.sql`, `02-grant-weave.sql`)

   서비스마다 계정이 자기 스키마만 소유합니다. 데이터 이전은 전용 계정 `weave_cutover`(public 읽기 + 서비스 스키마 쓰기)로 합니다.

   | 계정 | 권한 | 쓰는 곳 |
   |---|---|---|
   | `identity_app` / `project_app` / `change_app` / `billing_app` | 자기 스키마(`identity` 등) 소유 | 각 서비스 (Secrets Manager `weave/dev/msa/<서비스>`) |
   | `weave_cutover` | `public` 읽기, 서비스 스키마 DML | 데이터 이전(`run-all.sh`) |
   | RDS 마스터 계정 | 관리 | 아래 SQL 실행 |

   **이 작업은 1단계 PR 머지 전에** 합니다. 서비스가 처음 뜰 때 서비스 계정으로 Flyway가 테이블을 만들어야, `02-grant-weave.sql`의 기본 권한(ALTER DEFAULT PRIVILEGES)으로 `weave_cutover`가 그 테이블에 쓸 수 있습니다. 모놀리스(`public`)에는 영향이 없습니다.

   ```bash
   # weave-msa 레포 루트에서. RDS 마스터 계정으로 접속 (비밀번호는 PGPASSWORD로, 인자로 넘기지 않는다)
   export PGHOST=<RDS 주소> PGPORT=5432 PGDATABASE=<DB 이름> PGUSER=<마스터 계정> PGPASSWORD=<마스터 비밀번호>

   # (1) 서비스 계정 5개 비밀번호 만들기. 2단계(Secrets Manager)에 그대로 넣는다
   for r in identity project change billing cutover; do echo "$r: $(openssl rand -base64 24 | tr -d '/+=')"; done

   # (2) 계정 만들기 (클러스터 전체에 한 번)
   psql -v ON_ERROR_STOP=1 \
     -v identity_app_password='<identity>' -v project_app_password='<project>' \
     -v change_app_password='<change>' -v billing_app_password='<billing>' \
     -v weave_cutover_password='<cutover>' \
     -f docker/postgres/01-create-roles.sql

   # (3) PostgreSQL 16 이상에서는 마스터가 새 계정의 소유권을 넘기려면 그 계정의 멤버여야 한다
   #     (CREATE SCHEMA ... AUTHORIZATION, ALTER DEFAULT PRIVILEGES FOR ROLE). 버전과 관계없이 해도 된다
   psql -v ON_ERROR_STOP=1 -c 'SELECT version();' \
     -c 'GRANT identity_app, project_app, change_app, billing_app TO CURRENT_USER;'

   # (4) public 테이블 소유자 확인. 마스터가 아니면(예: 모놀리스 앱 계정) 그 계정의 멤버여야 SELECT 권한을 줄 수 있다
   psql -c "SELECT tableowner, count(*) FROM pg_tables WHERE schemaname = 'public' GROUP BY 1;"
   psql -c 'GRANT <위에서 나온 소유 계정> TO CURRENT_USER;'   # 소유자가 마스터면 생략

   # (5) 스키마 4개 만들기·소유권·weave_cutover 권한
   psql -v ON_ERROR_STOP=1 -f docker/postgres/02-grant-weave.sql

   # (6) 확인: 스키마 소유자가 서비스 계정, weave_cutover가 public을 읽을 수 있어야 한다
   psql -c "SELECT nspname, pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname IN ('identity','project','change','billing');"
   psql -c "SELECT has_table_privilege('weave_cutover', 'public.member', 'SELECT');"   # t (테이블 이름은 public의 아무 테이블)
   ```

   서비스 계정은 DB에 접속(CONNECT)할 수 있어야 합니다. 기본값(PUBLIC에 CONNECT 허용)을 바꾼 적이 있으면 `GRANT CONNECT ON DATABASE <DB 이름> TO identity_app, project_app, change_app, billing_app, weave_cutover;`를 추가로 실행합니다.

2. **Secrets Manager 등록** (서울 리전, 이름 정확히. ESO 권한 `weave/dev/*` 안이라 정책 변경 없음)

   | 이름 | 키 |
   |---|---|
   | `weave/dev/msa` | `APP_JWT_RSA_PRIVATE_KEY`, `APP_JWT_RSA_KEY_ID` (identity RS256 서명 키. identity만 읽는다) |
   | `weave/dev/msa/identity` | `DB_USERNAME`=`identity_app`, `DB_PASSWORD` |
   | `weave/dev/msa/project` | `DB_USERNAME`=`project_app`, `DB_PASSWORD` |
   | `weave/dev/msa/billing` | `DB_USERNAME`=`billing_app`, `DB_PASSWORD` |
   | `weave/dev/msa/change` | `DB_USERNAME`=`change_app`, `DB_PASSWORD` |
   | `weave/dev/msa/cutover` | `DB_USERNAME`=`weave_cutover`, `DB_PASSWORD` (사람이 이전할 때만 쓴다. 앱은 읽지 않는다) |

   identity RS256 서명 키는 직접 만듭니다(외부 발급 아님). 공개키는 identity가 개인키에서 계산해 JWKS로 내보내므로 등록하지 않습니다.

   ```bash
   # identity RS256 서명 키 → weave/dev/msa. 저장소 밖에서 만들고, 등록 후 지운다. 출력·커밋하지 않는다
   openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out ~/weave-jwt-private.pem
   head -1 ~/weave-jwt-private.pem      # -----BEGIN PRIVATE KEY----- (PKCS#8)여야 한다
   jq -n --rawfile k ~/weave-jwt-private.pem --arg id "weave-dev-20261202" \
     '{APP_JWT_RSA_PRIVATE_KEY: $k, APP_JWT_RSA_KEY_ID: $id}' > ~/weave-msa-jwt.json
   aws secretsmanager create-secret --region ap-northeast-2 --name weave/dev/msa --secret-string file://$HOME/weave-msa-jwt.json
   rm ~/weave-jwt-private.pem ~/weave-msa-jwt.json

   # 서비스 DB 계정 → weave/dev/msa/<서비스>, 이전 계정 → weave/dev/msa/cutover (비밀번호는 0단계 1번에서 만든 값)
   aws secretsmanager create-secret --region ap-northeast-2 --name weave/dev/msa/identity \
     --secret-string "$(jq -n --arg p '<identity 비밀번호>' '{DB_USERNAME:"identity_app", DB_PASSWORD:$p}')"
   # project·billing·change·cutover도 같은 방법 (DB_USERNAME: project_app, billing_app, change_app, weave_cutover)
   ```

   콘솔로 넣어도 됩니다(다른 유형의 보안 암호 → 키/값). 개인키는 pem 파일 내용 전체를 붙여 넣으면 되고, 앱이 공백·줄바꿈을 지우고 읽습니다. 형식은 weave-msa `docs/jwt-key-rotation.md`.

3. **Pod Identity 연결**: project·change가 S3·SQS를 쓴다. 모놀리스(`weave-dev-backend/weave-backend`)에 연결된 역할을 그대로 쓴다

   ```bash
   # 모놀리스에 연결된 역할 ARN 확인
   aws eks list-pod-identity-associations --region ap-northeast-2 --cluster-name weave-shared-eks --namespace weave-dev-backend
   aws eks describe-pod-identity-association --region ap-northeast-2 --cluster-name weave-shared-eks --association-id <위에서 나온 ID> \
     --query 'association.roleArn' --output text

   for sa in project-service change-service; do
     aws eks create-pod-identity-association --region ap-northeast-2 --cluster-name weave-shared-eks \
       --namespace weave-dev-msa --service-account "$sa" --role-arn <역할 ARN>
   done
   ```

   네임스페이스가 아직 없어도 연결은 만들 수 있습니다. Pod가 뜰 때 적용됩니다.

4. **Image Updater ECR 읽기 권한**: `eks/iam/argocd-image-updater-ecr-policy.json`에 MSA 저장소 4개를 추가했다. AWS의 정책에 반영한다

   ```bash
   aws iam create-policy-version --set-as-default \
     --policy-arn <argocd-image-updater ECR 정책 ARN> \
     --policy-document file://eks/iam/argocd-image-updater-ecr-policy.json   # weave-infra 폴더에서 실행
   ```

5. **노드 여유 확인**: 서비스 4개의 메모리 requests 합은 약 2.3Gi(identity·billing 512Mi, project·change 640Mi)로 모놀리스(768Mi)보다 큽니다

   ```bash
   kubectl describe nodes | grep -A8 "Allocated resources"
   ```

   2026-12-02 확인: 노드 3대의 남은 requests 여유가 약 1.3Gi·0.9Gi·0.8Gi로, 모놀리스를 내리기 전에도 들어갑니다. 다만 limits 합이 노드마다 137~235%로 과하게 잡혀 있어 여러 JVM이 동시에 메모리를 많이 쓰면 노드 메모리 부족이 날 수 있습니다. 띄운 뒤 `kubectl top pod -A`로 확인합니다.

### 1단계: MSA 조용히 띄우기 (모놀리스는 계속 운영)

1단계 상태의 MSA는 외부 트래픽·SQS·Gmail이 모두 꺼져 있고 자기 스키마(빈 테이블)만 쓰므로, 모놀리스와 함께 떠 있어도 서로 영향이 없습니다. 모놀리스는 데이터 이전 직전에 내립니다.

1. **1단계 PR 머지** 후 Argo CD 설정과 ServiceMonitor 적용

   ```bash
   kubectl diff -k argocd            # weave-dev-msa Application 추가, weave-dev-backend automated 제거, ImageUpdater 추가
   kubectl apply -k argocd
   kubectl apply -f eks/observability/app-servicemonitors.yaml
   ```

   `weave-dev-msa` Application이 자동 동기화로 서비스를 띄웁니다. 첫 기동 때 Flyway가 `identity`·`project`·`billing`·`change` 스키마와 빈 테이블을 만듭니다.
   weave-dev-backend는 자동 동기화만 꺼지고 모놀리스는 그대로 돌아갑니다.
2. **기동 확인**

   ```bash
   kubectl get externalsecret,secret -n weave-dev-msa        # SecretSynced
   kubectl get pod -n weave-dev-msa                          # 5개 Running·Ready
   kubectl logs -n weave-dev-msa deploy/identity-service | grep -i flyway
   kubectl port-forward -n weave-dev-msa svc/identity-service 18084:8080
   curl -s localhost:18084/.well-known/jwks.json             # kid가 weave/dev/msa의 APP_JWT_RSA_KEY_ID
   ```

   여기서 문제가 있으면 모놀리스를 건드리지 않은 채 고칩니다.

### 1.5단계: 모놀리스 내리고 데이터 이전 (점검 시작)

1. 점검을 공지합니다. weave-backend 레포 머지를 멈춥니다(이후 개발은 weave-msa).
2. **모놀리스 내리기**. weave-dev-backend는 1단계에서 자동 동기화가 꺼졌으므로 HPA를 지우고 0으로 줄입니다(HPA가 남아 있으면 다시 1로 올림)

   ```bash
   kubectl get application weave-dev-backend -n argocd -o jsonpath='{.spec.syncPolicy}'   # automated가 없어야 함
   kubectl -n weave-dev-backend delete hpa weave-backend
   kubectl -n weave-dev-backend scale deploy weave-backend --replicas=0
   kubectl get pod -n weave-dev-backend                       # Pod 없음
   ```

   이때부터 `/api`는 ALB에서 503입니다. SQS 메시지는 큐에 쌓여 기다립니다.
3. **데이터 이전** (weave-msa `docs/cutover/README.md`, `scripts/cutover/run-all.sh`): identity → project → change → billing 이전과 대조를 한 번에 실행합니다

   ```bash
   # weave-msa 레포 루트에서. 이전 전용 계정 weave_cutover (비밀번호는 Secrets Manager weave/dev/msa/cutover)
   export PGHOST=<RDS 주소> PGPORT=5432 PGDATABASE=<DB 이름> PGUSER=weave_cutover PGPASSWORD=<weave_cutover 비밀번호>
   scripts/cutover/run-all.sh <DB 이름>        # 접속 정보를 보여 주고 YES를 입력해야 실행
   ```

   - 종료 상태가 0이면 모두 성공입니다. 중간에 멈추면 출력된 단계와 결과를 확인하고, 아직 트래픽이 없으므로 [되돌리기](#되돌리기)를 합니다

### 2단계: 트래픽 열기 (2단계 PR)

2단계 PR에서 바꾸는 것:

- `overlays/dev/msa/kustomization.yaml`: `ingress.yaml` 주석 해제
- `overlays/dev/msa/project.env`: `SQS_ENABLED=true`
- `overlays/dev/msa/change.env`: `SQS_ENABLED=true`, `GMAIL_ENABLED=true`
- `overlays/dev/ai-agent/config.env`: `BACKEND_BASE_URL=http://internal-router.weave-dev-msa:8080` (당시. 지금은 `BACKEND_PROJECT_BASE_URL`·`BACKEND_CHANGE_BASE_URL`로 project·change를 직접 부른다)

머지하면 Argo CD가 msa·ai-agent를 자동으로 맞춥니다. 그다음 **모놀리스 Ingress를 직접 지웁니다**. 모놀리스 Ingress(`/api`, group.order 0)가 남아 있으면 MSA 규칙(10~90)보다 먼저 평가되어 요청이 꺼진 모놀리스로 갑니다. weave-dev-backend는 자동 동기화가 꺼져 있어 Git에서 지워도 클러스터에서 지워지지 않습니다. Git에는 되돌리기용으로 남겨 둡니다.

```bash
kubectl -n weave-dev-backend delete ingress weave-backend
kubectl get ingress -n weave-dev-msa       # 4개 모두 같은 ALB 주소
```

### 전환 후 확인

- [ ] 기존 로그인 사용자가 다시 로그인하지 않아도 동작 (HS256 토큰·refresh 쿠키), 새 로그인 토큰은 RS256
- [ ] 회사 구성원·프로젝트 멤버 목록 (`/api/v1/projects/{id}/members` → identity)
- [ ] 프로젝트 목록·상세, 문서 업로드 → 색인 완료 (S3·SQS index·ai-agent → project)
- [ ] 변경 요청 등록·목록, AI 분석 요청 → 결과 (SQS analysis·ai-agent → change)
- [ ] 오케스트레이션 실행, 견적 계산
- [ ] 합의 확정 → 기준선 생성 → 재분석 표시
- [ ] Gmail 연결·수신 (`/api/v1/mail/**` → change)
- [ ] 청구 화면 (실행·검수·청구서), 프로젝트 요약 카드의 미청구 금액
- [ ] Prometheus 대상 4개 UP, Argo CD weave-dev-msa Healthy

## 되돌리기

모놀리스 자동 동기화를 다시 켜면 HPA·Ingress가 Git 상태로 돌아옵니다. Deployment는 replicas를 Git에 적지 않고, HPA는 0개에서 늘리지 않으므로 직접 1로 올립니다. 모놀리스 Ingress(group.order 0)가 MSA Ingress보다 먼저 평가되므로 트래픽이 모놀리스로 갑니다.

```bash
kubectl patch application weave-dev-backend -n argocd --type merge \
  -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":true}}}}'
kubectl -n weave-dev-backend scale deploy weave-backend --replicas=1
```

그다음 2단계 PR을 revert합니다(MSA의 SQS·Gmail 끄기). ai-agent 주소는 `config.env`에서 `BACKEND_PROJECT_BASE_URL`·`BACKEND_CHANGE_BASE_URL`을 지우고 `BACKEND_BASE_URL=http://weave-backend.weave-dev-backend:8080`으로 되돌립니다. 두 쪽이 같은 SQS 큐를 읽지 않도록 revert가 배포된 것을 확인합니다.

전환 뒤 MSA에만 쓰인 데이터(새 가입자, 새 변경 요청 등)는 `public`에 반영되지 않습니다. 확인 단계에서 문제가 나왔을 때만 되돌립니다.

## 전환 후 정리 (후속)

- 안정되면 `weave-dev-backend` Application·overlay, ai-agent 쪽 backend NetworkPolicy, `argocd/image-updater.yaml`의 backend 항목을 지운다
- 모놀리스 앱 계정(`weave-dev-app-db-credentials`)과 `public`의 옛 테이블 정리
- access 토큰 TTL이 지나면 `APP_JWT_SECRET_BASE64`(HS256) 병행 종료 (weave-msa `docs/cutover/identity-service.md`)
- 서비스별 Secret·IAM 역할 분리, Grafana 대시보드의 `application` 라벨을 서비스별로
