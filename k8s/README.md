# k8s 매니페스트

backend와 ai-agent를 EKS(`weave-shared-eks`)에 올리는 Kustomize 매니페스트입니다.
프론트는 S3 + CloudFront로 배포하므로 여기에 없습니다.

backend와 ai-agent는 **네임스페이스를 따로** 씁니다.

| 앱 | dev 네임스페이스 | 서로 부르는 주소 |
|---|---|---|
| backend | `weave-dev-backend` | `http://weave-backend.weave-dev-backend:8080` |
| ai-agent | `weave-dev-ai-agent` | `http://weave-ai-agent.weave-dev-ai-agent:8000` |
| msa (2026-12-02부터 backend 대신) | `weave-dev-msa` | `http://<identity\|project\|billing\|change>-service.weave-dev-msa:8080` (ai-agent는 `http://internal-router.weave-dev-msa:8080`) |

MSA 전환 순서·사전 준비·되돌리기는 [`overlays/dev/msa/README.md`](overlays/dev/msa/README.md)에 있습니다.

```
k8s/
  base/
    common/                 # 모든 앱 네임스페이스 공통 NetworkPolicy: 기본 차단, DNS, AWS 443
    backend/                # Deployment, Service, HPA, PDB, ServiceAccount, monitoring 수집 허용
    ai-agent/               # 위와 같은 구성
    msa/<서비스>/           # MSA 서비스 4개 (backend와 같은 구성), internal-router/ (ai-agent용 임시 라우터)
  overlays/dev/
    kustomization.yaml      # backend, ai-agent를 묶기만 함 (한 번에 확인·적용)
    backend/                # 네임스페이스, 이미지 태그, config.env, SecretStore, ExternalSecret, NetworkPolicy, ingress.yaml
    ai-agent/               # 위와 같은 구성 (Ingress 없음)
    msa/                    # 서비스 4개 + 내부 라우터, 서비스별 Ingress (README.md에 전환 순서)
eks/
  eso-values.yaml           # External Secrets Operator Helm 값
  iam/*.json                # Pod Identity로 연결할 IAM 정책
```

## 확인 (클러스터를 바꾸지 않음)

```bash
kubectl kustomize k8s/overlays/dev      # 최종 YAML 출력
kubectl diff -k k8s/overlays/dev        # 클러스터와 차이 미리보기
kubectl kustomize k8s/overlays/dev/backend   # 앱 하나만
```

## 처음 적용 순서

명령은 모두 사용자가 직접 실행합니다.

1. **이미지**: backend는 CI가 `weave-backend:dev-<SHA>`를 ECR에 올립니다. ai-agent는 ECR 저장소와 CD가 아직 없습니다 (AI 파트에 요청).
2. **RDS 준비**: DB와 계정을 만들고, 클러스터 노드 보안 그룹에서 RDS 5432로 들어오는 것을 허용합니다.
3. **Secrets Manager**: DB 접속 정보는 RDS 담당이 만든 시크릿을 그대로 읽고, 앱 비밀값만 따로 만듭니다.
   - 이미 있음: `weave-dev-app-db-credentials`(backend DB), `weave-dev-ai-db-credentials`(AI 벡터 DB). `DB_URL`·`VECTOR_DB_URL`은 ExternalSecret이 이 값으로 조합합니다
   - 새로 만듦 `weave/dev/backend`: `GOOGLE_CLIENT_ID`, `APP_JWT_SECRET_BASE64`, `INTERNAL_SERVICE_TOKEN`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_TOKEN_KEY_BASE64`
   - Gmail 수집은 로그인 클라이언트와 별개다: Google Cloud 프로젝트 `wise-bongo-470112-g6`(번호 `61994202230`)에서 웹 애플리케이션 클라이언트를 하나 더 만들고(리디렉션 URI `https://d1lrs3fw18miu9.cloudfront.net/api/v1/mail/gmail/callback`) 그 ID/secret을 `GMAIL_CLIENT_ID`/`GMAIL_CLIENT_SECRET`에 넣습니다. Gmail API 사용 설정, 동의 화면 범위 `gmail.readonly`와 테스트 사용자, Pub/Sub 토픽 `gmail-push`에 `gmail-api-push@system.gserviceaccount.com` 게시자, 푸시 구독(엔드포인트 `…/api/v1/mail/gmail/webhook`, OIDC 토큰, 서비스 계정 `gmail-push-invoker`, audience는 같은 주소)이 있어야 동작합니다
   - `GMAIL_TOKEN_KEY_BASE64`는 `openssl rand -base64 32`로 한 번만 만들고 고정합니다. 바꾸면 기존 refresh token을 읽지 못해 연결한 사람이 모두 재연결합니다
   - 푸시 웹훅 검증은 GCP 서명 키를 직접 확인하므로 AWS IAM 역할은 만들지 않습니다 (`eks/iam/gmail-push-oidc-README.md`)
   - 새로 만듦 `weave/dev/ai-agent`: `LLM_API_KEY`, `GEMINI_API_KEY`, `EMBED_API_KEY` (아직 안 쓰는 값은 빈 문자열)
4. **IAM 정책 + Pod Identity 연결**

   | ServiceAccount | 네임스페이스 | 정책 |
   |---|---|---|
   | `external-secrets` | `weave-system` | `eks/iam/eso-secretsmanager-policy.json` |
   | `weave-backend` | `weave-dev-backend` | `eks/iam/backend-s3-policy.json` |
   | `weave-ai-agent` | `weave-dev-ai-agent` | `eks/iam/ai-agent-s3-policy.json` |

   - 정책 생성(`aws iam create-policy --policy-document file://eks/iam/...`)은 **weave-infra 폴더에서** 실행합니다. 다른 폴더에서 실행하면 정책이 만들어지지 않고, 이어서 실행한 eksctl이 "Policy does not exist"로 실패합니다
   - 연결 생성: `eksctl create podidentityassociation --region ap-northeast-2 --cluster weave-shared-eks --namespace <네임스페이스> --service-account-name <SA> --role-name <역할 이름> --permission-policy-arns <정책 ARN>`
   - eksctl이 만드는 CloudFormation 스택은 삭제 방지(Termination Protection)가 켜져 있습니다. 연결을 지울 때는 `eksctl delete podidentityassociation`을 씁니다. 실패해서 `ROLLBACK_COMPLETE`로 남은 스택은 삭제 방지를 끈 뒤 `aws cloudformation delete-stack`으로 지우고 다시 실행합니다
   - S3 버킷은 SSE-S3(AES256)라 KMS 권한은 필요 없습니다. KMS로 바뀌면 해당 키의 `kms:Decrypt`·`kms:GenerateDataKey` 권한을 추가해야 합니다.
5. **ESO 설치**: `eks/eso-values.yaml` 맨 위의 helm 명령을 실행합니다.
6. **환경 값 확인**
   - `overlays/dev/<앱>/kustomization.yaml`: 이미지 태그 `dev-<SHA>`
   - `overlays/dev/<앱>/network-policy.yaml`: VPC CIDR (`10.0.0.0/16`), 상대 앱 네임스페이스 이름
7. **Ingress (① 담당)**: `overlays/dev/backend/ingress.yaml`이 ALB(`weave-shared-alb`)를 만듭니다. 2026-11-17부터 `resources`에 들어 있고, ALB는 CloudFront에서 오는 요청만 받습니다(prefix list). 브라우저에서는 CloudFront 주소의 `/api/...`로 백엔드를 부릅니다. Ingress 설정을 바꿀 때는 ①과 맞춥니다.
8. **적용**: Argo CD 도입 후에는 아래 [Argo CD 배포](#argo-cd-배포)를 따른다. 도입 전에는 `kubectl diff -k k8s/overlays/dev`로 바뀌는 것을 본 뒤 `kubectl apply -k k8s/overlays/dev` (Ingress 포함. ALB로 직접 접속은 막혀 있으므로 Pod 단독 확인은 `kubectl port-forward`)
9. **DB 스키마**: Flyway(`weave-backend/src/main/resources/db/migration`)가 정본입니다. 앱은 `ddl-auto=validate`로 일치만 검사합니다.
   - 이미 테이블이 있는 dev RDS는 **기존 데이터를 유지한 채** `baseline-version: 0`(빈 `V0__noop.sql`)로 baseline을 기록하고, V1이 빠진 객체만 만듭니다.
   - 배포 전 `weave-backend/docs/migrations/2026-11-17-rds-baseline-audit.sql`(읽기 전용)로 V1과 실제 스키마 차이를 점검합니다.
   - RDS 스냅샷 → 점검 → 배포 → `flyway_schema_history`(rank 1 = BASELINE version 0, rank 2 = version 1) 확인 순서를 따릅니다 (`weave-backend/docs/migrations/README.md`).
   - `db/manual/*.sql`은 이력 보관용이며 다시 실행하지 않습니다.

## 상태 확인

```bash
kubectl get externalsecret,secret -n weave-dev-backend     # SecretSynced 인지
kubectl get externalsecret,secret -n weave-dev-ai-agent
kubectl get pod -n weave-dev-backend
kubectl get pod -n weave-dev-ai-agent
kubectl describe ingress weave-backend -n weave-dev-backend  # ALB 주소 (Ingress 적용 후)
```

## Argo CD 배포

Argo CD가 weave-infra `dev` 브랜치의 `k8s/overlays/dev/{backend,ai-agent}`를 클러스터에 맞춘다.
Argo CD Image Updater가 ECR의 새 `dev-<SHA>` 이미지를 찾아 `kustomization.yaml`의 `newTag`를 `dev`에 커밋한다.

```
앱 레포 dev 머지 → CI가 ECR에 dev-<SHA> 푸시 → Image Updater가 weave-infra dev에 태그 커밋 → Argo CD가 배포
config.env·매니페스트 변경 → weave-infra dev에 PR 머지 → Argo CD가 배포
```

| 파일 | 내용 |
|---|---|
| `eks/argocd/argocd-values.yaml` | Argo CD Helm 값 (최소 구성, 설치 명령은 파일 맨 위) |
| `eks/argocd/image-updater-values.yaml` | Image Updater Helm 값 (ECR 로그인 스크립트) |
| `eks/iam/argocd-image-updater-ecr-policy.json` | Image Updater ECR 읽기 정책 (Pod Identity) |
| `argocd/` | Application 2개, ImageUpdater, 저장소 접근용 GitHub App 키·Discord 웹훅 ExternalSecret |

규칙
- 도입 후에는 backend·ai-agent를 `kubectl apply`·`kubectl edit`로 바꾸지 않는다. 자동 동기화(selfHeal)가 Git 상태로 되돌린다
- 롤백은 weave-infra에서 해당 커밋을 revert한다. 단, 이미지 태그를 되돌리면 Image Updater가 ECR의 가장 최근 이미지로 다시 올린다. 이미지 롤백은 앱 레포에서 문제 커밋을 revert해 새 이미지를 만들거나, `argocd/image-updater.yaml`에서 해당 앱을 잠시 빼고 적용한다
- `config.env`를 바꾼 뒤에는 Argo CD가 배포할 때까지 최대 약 3분 걸린다 (화면에서 Refresh를 누르면 바로)
- 배포 완료·Sync 실패·Git 비교 실패(Sync 전 실패)·Degraded는 Discord로 알림이 온다 (`eks/argocd/argocd-values.yaml`의 `notifications`, 웹훅 주소는 Secrets Manager `weave/dev/argocd/discord-webhook`)

화면 접속

```bash
kubectl port-forward svc/argocd-server -n argocd 8080:80   # http://localhost:8080
kubectl get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d   # 첫 로그인 (admin)
```

