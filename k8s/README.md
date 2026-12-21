# k8s 매니페스트

dev 앱을 EKS(`weave-shared-eks`)에 올리는 Kustomize 매니페스트입니다. 배포는 Argo CD가 weave-infra `dev` 브랜치를 보고 자동으로 합니다([argocd/README.md](../argocd/README.md)).
프론트는 S3 + CloudFront로 배포하므로 여기에 없습니다. 클러스터·노드·IAM은 [eks/README.md](../eks/README.md)에 있습니다.

앱마다 **네임스페이스를 따로** 씁니다.

| 앱 | dev 네임스페이스 | 서로 부르는 주소 | 문서 |
|---|---|---|---|
| msa (백엔드 서비스 4개) | `weave-dev-msa` | `http://<identity\|project\|billing\|change>-service.weave-dev-msa:8080` | [overlays/dev/msa](overlays/dev/msa/README.md) |
| ai-agent | `weave-dev-ai-agent` | `http://weave-ai-agent.weave-dev-ai-agent:8000` | [overlays/dev/ai-agent](overlays/dev/ai-agent/README.md) |
| backend (모놀리스) | `weave-dev-backend` | `http://weave-backend.weave-dev-backend:8080` | 2026-12-02 MSA 전환 후 되돌리기용으로만 남김 |

```
k8s/
  base/
    common/                 # 모든 앱 네임스페이스 공통 NetworkPolicy: 기본 차단, DNS, AWS 443
    msa/<서비스>/           # MSA 서비스 4개: Deployment, Service, HPA, PDB, ServiceAccount, monitoring 수집 허용
    ai-agent/               # API 서버·워커 Deployment, Service, HPA, PDB, ServiceAccount, monitoring 수집 허용
    backend/                # 모놀리스 (msa와 같은 구성)
  overlays/dev/
    kustomization.yaml      # backend·ai-agent·msa를 묶기만 함 (한 번에 확인할 때)
    msa/                    # 이미지 태그, 공통·서비스별 env, ExternalSecret, NetworkPolicy, Ingress 5개, 트레이스 필터
    ai-agent/               # 이미지 태그, config.env, DLP 설정, ExternalSecret, NetworkPolicy (Ingress 없음)
    backend/                # 이미지 태그, config.env, ExternalSecret, NetworkPolicy, ingress.yaml(예전 설정, 클러스터에 없음)
```

## 확인 (클러스터를 바꾸지 않음)

```bash
kubectl kustomize k8s/overlays/dev/msa   # 앱 하나의 최종 YAML
kubectl diff -k k8s/overlays/dev/msa     # 클러스터와 차이 미리보기
kubectl kustomize k8s/overlays/dev       # 전체
```

## 배포 방식과 자원

| 앱 | 노드 그룹 | requests (CPU / 메모리) | limits (메모리) | 교체 방식 | 개수 |
|---|---|---|---|---|---|
| identity, billing | 일반 `weave-ng-2` | 100m / 512Mi | 768Mi | 새 Pod가 Ready가 된 뒤 기존 Pod 종료 (`maxSurge: 1`, `maxUnavailable: 0`) | HPA 최소 1·최대 1 |
| project, change | 일반 `weave-ng-2` | 100m / 640Mi | 1Gi | 같음 | HPA 최소 1·최대 1 |
| ai-agent API 서버 | AI 전용 `weave-ng-ai` | 250m / 512Mi | 1Gi | 같음 | HPA 최소 1·최대 1 |
| ai-agent 워커 | AI 전용 `weave-ng-ai` | 500m / 2Gi | 3Gi | `Recreate` (기존 워커 먼저 종료) | 1 |

- CPU limit은 두지 않습니다. JVM 기동 때 CPU가 제한되면(throttling) 기동이 느려집니다.
- MSA HPA 최대치는 1로 고정했습니다. JVM 기동 중 CPU가 튀어 HPA가 바로 2개로 늘리는데, 노드 메모리 여유가 없어 늘린 Pod가 Pending에 걸렸습니다(2026-12-02). 노드 여유가 생기면 2로 되돌립니다.
- MSA는 sync-wave로 identity → project → change → billing 순서로 하나씩 교체됩니다([argocd README](../argocd/README.md#배포-순서-msa)). 배포 중 추가로 필요한 메모리는 새 Pod 1개분입니다.
- limits 합계는 노드 메모리보다 큽니다(overcommit). 여러 Pod가 동시에 메모리를 많이 쓰면 노드가 메모리 부족이 될 수 있으므로, requests와 limits는 실제 사용량(`kubectl top pod`, Grafana)을 보고 조정합니다.

## 처음 적용 순서

backend·ai-agent를 처음 올릴 때의 순서입니다. MSA 서비스의 사전 준비(DB 계정, Secrets Manager, Pod Identity)는 [MSA README](overlays/dev/msa/README.md#0-사전-준비-aws)를 따릅니다. 명령은 모두 사용자가 직접 실행합니다.

1. **이미지**: 각 앱 레포 CI가 dev 머지 때 ECR에 `dev-<SHA>`를 올립니다 (`weave-backend`, `weave-ai-agent`, MSA는 서비스별 `weave-<서비스>`).
2. **RDS 준비**: DB와 계정을 만들고, 클러스터 노드 보안 그룹에서 RDS 5432로 들어오는 것을 허용합니다.
3. **Secrets Manager**: DB 접속 정보는 RDS 담당이 만든 시크릿을 그대로 읽고, 앱 비밀값만 따로 만듭니다.
   - 이미 있음: `weave-dev-app-db-credentials`(backend DB), `weave-dev-ai-db-credentials`(AI 벡터 DB). `DB_URL`·`VECTOR_DB_URL`은 ExternalSecret이 이 값으로 조합합니다
   - 새로 만듦 `weave/dev/backend`: `GOOGLE_CLIENT_ID`, `APP_JWT_SECRET_BASE64`, `INTERNAL_SERVICE_TOKEN`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_TOKEN_KEY_BASE64`
   - Gmail 수집은 로그인 클라이언트와 별개다: Google Cloud 프로젝트 `wise-bongo-470112-g6`(번호 `61994202230`)에서 웹 애플리케이션 클라이언트를 하나 더 만들고(리디렉션 URI `https://zipercent.cloud/api/v1/mail/gmail/callback`) 그 ID/secret을 `GMAIL_CLIENT_ID`/`GMAIL_CLIENT_SECRET`에 넣습니다. Gmail API 사용 설정, 동의 화면 범위 `gmail.readonly`와 테스트 사용자, Pub/Sub 토픽 `gmail-push`에 `gmail-api-push@system.gserviceaccount.com` 게시자, 푸시 구독(엔드포인트 `…/api/v1/mail/gmail/webhook`, OIDC 토큰, 서비스 계정 `gmail-push-invoker`, audience는 같은 주소)이 있어야 동작합니다
   - `GMAIL_TOKEN_KEY_BASE64`는 `openssl rand -base64 32`로 한 번만 만들고 고정합니다. 바꾸면 기존 refresh token을 읽지 못해 연결한 사람이 모두 재연결합니다
   - 푸시 웹훅 검증은 GCP 서명 키를 직접 확인하므로 AWS IAM 역할은 만들지 않습니다 (`eks/iam/gmail-push-oidc-README.md`)
   - 새로 만듦 `weave/dev/ai-agent`: `LLM_API_KEY`, `GEMINI_API_KEY`, `EMBED_API_KEY` (아직 안 쓰는 값은 빈 문자열)
4. **IAM 정책 + Pod Identity 연결**

   | ServiceAccount | 네임스페이스 | 정책 |
   |---|---|---|
   | `external-secrets` | `weave-system` | `eks/iam/eso-secretsmanager-policy.json` |
   | `weave-backend` | `weave-dev-backend` | `eks/iam/backend-s3-policy.json` |
   | `weave-ai-agent` | `weave-dev-ai-agent` | `eks/iam/ai-agent-s3-policy.json`, `eks/iam/ai-agent-bedrock-policy.json` |

   - Load Balancer Controller·Image Updater·관측 도구·MSA까지 포함한 전체 목록은 [eks/README.md](../eks/README.md#iam-정책과-pod-identity)에 있습니다
   - 정책 생성(`aws iam create-policy --policy-document file://eks/iam/...`)은 **weave-infra 폴더에서** 실행합니다. 다른 폴더에서 실행하면 정책이 만들어지지 않고, 이어서 실행한 eksctl이 "Policy does not exist"로 실패합니다
   - 연결 생성: `eksctl create podidentityassociation --region ap-northeast-2 --cluster weave-shared-eks --namespace <네임스페이스> --service-account-name <SA> --role-name <역할 이름> --permission-policy-arns <정책 ARN>`
   - eksctl이 만드는 CloudFormation 스택은 삭제 방지(Termination Protection)가 켜져 있습니다. 연결을 지울 때는 `eksctl delete podidentityassociation`을 씁니다. 실패해서 `ROLLBACK_COMPLETE`로 남은 스택은 삭제 방지를 끈 뒤 `aws cloudformation delete-stack`으로 지우고 다시 실행합니다
   - S3 버킷은 SSE-S3(AES256)라 KMS 권한은 필요 없습니다. KMS로 바뀌면 해당 키의 `kms:Decrypt`·`kms:GenerateDataKey` 권한을 추가해야 합니다.
5. **ESO 설치**: `eks/eso-values.yaml` 맨 위의 helm 명령을 실행합니다.
6. **환경 값 확인**
   - `overlays/dev/<앱>/kustomization.yaml`: 이미지 태그 `dev-<SHA>`
   - `overlays/dev/<앱>/network-policy.yaml`: VPC CIDR (`10.0.0.0/16`), 상대 앱 네임스페이스 이름
7. **Ingress (① 담당)**: 지금은 `overlays/dev/msa/ingress.yaml`의 Ingress 5개가 ALB(`weave-shared-alb`, IngressGroup `weave-shared`)에 경로 규칙을 붙입니다. ALB는 CloudFront에서 오는 HTTPS(443) 요청만 받습니다(prefix list). 브라우저에서는 CloudFront 주소의 `/api/...`로 부릅니다. 모놀리스 `overlays/dev/backend/ingress.yaml`은 예전 설정이라 클러스터에 없습니다. Ingress 설정을 바꿀 때는 ①과 맞춥니다.
8. **적용**: Argo CD가 `dev` 브랜치를 자동으로 배포합니다([Argo CD 배포](#argo-cd-배포)). 클러스터에 직접 `kubectl apply` 하지 않습니다. ALB로 직접 접속은 막혀 있으므로 Pod 단독 확인은 `kubectl port-forward`로 합니다.
9. **DB 스키마 (모놀리스)**: Flyway(`weave-backend/src/main/resources/db/migration`)가 정본입니다. 앱은 `ddl-auto=validate`로 일치만 검사합니다. MSA 서비스는 각자 자기 스키마의 Flyway 마이그레이션을 가집니다(weave-msa 레포).
   - 이미 테이블이 있는 dev RDS는 **기존 데이터를 유지한 채** `baseline-version: 0`(빈 `V0__noop.sql`)로 baseline을 기록하고, V1이 빠진 객체만 만듭니다.
   - 배포 전 `weave-backend/docs/migrations/2026-11-17-rds-baseline-audit.sql`(읽기 전용)로 V1과 실제 스키마 차이를 점검합니다.
   - RDS 스냅샷 → 점검 → 배포 → `flyway_schema_history`(rank 1 = BASELINE version 0, rank 2 = version 1) 확인 순서를 따릅니다 (`weave-backend/docs/migrations/README.md`).
   - `db/manual/*.sql`은 이력 보관용이며 다시 실행하지 않습니다.

## 상태 확인

```bash
kubectl get applications -n argocd                 # Argo CD Sync·Health
kubectl get pods -n weave-dev-msa -o wide          # 서비스 4개
kubectl get pods -n weave-dev-ai-agent -o wide     # API 서버·워커 (AI 노드)
kubectl get externalsecret -A                      # SecretSynced 인지
kubectl get ingress -n weave-dev-msa               # 5개 모두 같은 ALB 주소
kubectl top pod -n weave-dev-msa                   # 실제 메모리 사용량
```

## Argo CD 배포

Argo CD가 weave-infra `dev` 브랜치의 `k8s/overlays/dev/{msa,ai-agent}`를 클러스터에 자동으로 맞춥니다. Image Updater가 ECR의 새 `dev-<SHA>` 이미지를 찾아 `kustomization.yaml`의 `newTag`를 `dev`에 커밋합니다. `backend`(모놀리스)는 자동 동기화를 꺼 두었습니다.

```
앱 레포 dev 머지 → CI가 ECR에 dev-<SHA> 푸시 → Image Updater가 weave-infra dev에 태그 커밋 → Argo CD가 배포
config.env·매니페스트 변경 → weave-infra dev에 PR 머지 → Argo CD가 배포
```

Application 구성, Image Updater, Discord 알림, 화면 접속, 롤백 절차는 [argocd/README.md](../argocd/README.md)에 있습니다.

규칙
- 클러스터에서 `kubectl apply`·`kubectl edit`로 앱을 바꾸지 않는다. 자동 동기화(selfHeal)가 Git 상태로 되돌린다
- 이미지 롤백을 weave-infra의 태그 커밋 revert로 하지 않는다. Image Updater가 ECR의 가장 최근 이미지로 다시 올린다. 절차는 [롤백](../argocd/README.md#롤백)을 따른다
- `config.env`·`*.env`를 바꾼 뒤에는 Argo CD가 배포할 때까지 최대 약 3분 걸린다 (화면에서 Refresh를 누르면 바로)
- Secrets Manager 값을 바꾼 뒤에는 Pod를 다시 띄워야 반영된다 (`kubectl rollout restart`, 사용자가 직접)
