# k8s 매니페스트

backend와 ai-agent를 EKS(`weave-shared-eks`)에 올리는 Kustomize 매니페스트입니다.
프론트는 S3 + CloudFront로 배포하므로 여기에 없습니다.

backend와 ai-agent는 **네임스페이스를 따로** 씁니다.

| 앱 | dev 네임스페이스 | 서로 부르는 주소 |
|---|---|---|
| backend | `weave-dev-backend` | `http://weave-backend.weave-dev-backend:8080` |
| ai-agent | `weave-dev-ai-agent` | `http://weave-ai-agent.weave-dev-ai-agent:8000` |

```
k8s/
  base/
    common/                 # 모든 앱 네임스페이스 공통 NetworkPolicy: 기본 차단, DNS, AWS 443
    backend/                # Deployment, Service, HPA, PDB, ServiceAccount, monitoring 수집 허용
    ai-agent/               # 위와 같은 구성
  overlays/dev/
    kustomization.yaml      # backend, ai-agent를 묶기만 함 (한 번에 확인·적용)
    backend/                # 네임스페이스, 이미지 태그, config.env, SecretStore, ExternalSecret, NetworkPolicy, ingress.yaml
    ai-agent/               # 위와 같은 구성 (Ingress 없음)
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
   - 새로 만듦 `weave/dev/backend`: `GOOGLE_CLIENT_ID`, `APP_JWT_SECRET_BASE64`, `INTERNAL_SERVICE_TOKEN`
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
8. **적용**: `kubectl diff -k k8s/overlays/dev`로 바뀌는 것을 본 뒤 `kubectl apply -k k8s/overlays/dev` (Ingress 포함. ALB로 직접 접속은 막혀 있으므로 Pod 단독 확인은 `kubectl port-forward`)
9. **DB 스키마**: backend가 처음 뜨면 dev는 `ddl-auto=update`로 테이블이 만들어집니다. 그다음 `weave-backend/src/main/resources/db/manual/*.sql`을 파일 이름 순서대로 RDS에 적용합니다 (Flyway 도입 전까지).

## 상태 확인

```bash
kubectl get externalsecret,secret -n weave-dev-backend     # SecretSynced 인지
kubectl get externalsecret,secret -n weave-dev-ai-agent
kubectl get pod -n weave-dev-backend
kubectl get pod -n weave-dev-ai-agent
kubectl describe ingress weave-backend -n weave-dev-backend  # ALB 주소 (Ingress 적용 후)
```
