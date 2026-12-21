# Argo CD 배포 설정

weave-infra `dev` 브랜치의 매니페스트를 dev 클러스터에 자동으로 맞추는(GitOps) 설정이다. 무엇을 배포할지는 이 폴더에, Argo CD·Image Updater 설치 값은 [`eks/argocd/`](../eks/argocd/)에 있다.

## 배포 흐름

```
앱 레포 dev 머지 → CI가 ECR에 dev-<SHA> 푸시 → Image Updater가 weave-infra dev에 태그 커밋 → Argo CD가 배포
설정·매니페스트 변경 → weave-infra dev에 PR 머지 → Argo CD가 배포
```

- Argo CD는 120초마다 Git을 확인한다(`timeout.reconciliation`). 화면에서 Refresh를 누르면 바로 확인한다.
- 앱 이미지가 바뀌면 서비스가 뜰 때 Flyway 마이그레이션이 dev RDS에 자동으로 적용된다.
- 2026-12-09 시연 기준으로 Image Updater 커밋부터 Argo CD 동기화까지 약 1분, 동기화부터 새 버전 응답까지 약 45초 걸렸다.

## 파일

| 파일 | 내용 |
|---|---|
| `applications.yaml` | Application 3개 ([아래 표](#application)) |
| `image-updater.yaml` | ImageUpdater: 어떤 ECR 이미지를 보고 어느 `kustomization.yaml`을 고칠지 |
| `external-secrets.yaml` | weave-infra 접근용 GitHub App 키, Discord 웹훅 주소 (Secrets Manager → Secret) |
| `secret-store.yaml` | argocd 네임스페이스용 Secrets Manager 연결 |
| `kustomization.yaml` | 위 파일을 묶는다 (네임스페이스 `argocd`) |
| `../eks/argocd/argocd-values.yaml` | Argo CD Helm 값 (차트 10.12.1, Argo CD v3.6.1). 설치 명령은 파일 맨 위 |
| `../eks/argocd/image-updater-values.yaml` | Image Updater Helm 값 (차트 1.4.2). ECR 로그인 스크립트 포함 |

이 폴더는 Argo CD가 관리하지 않는다. 바꾼 뒤에는 직접 적용한다.

```bash
kubectl kustomize argocd      # 확인
kubectl apply -k argocd       # 적용 (사용자가 직접)
```

## Application

| Application | 소스 (weave-infra `dev`) | 네임스페이스 | 자동 동기화 | 내용 |
|---|---|---|---|---|
| `weave-dev-msa` | `k8s/overlays/dev/msa` | `weave-dev-msa` | 켬 | 백엔드 서비스 4개 (identity·project·change·billing) |
| `weave-dev-ai-agent` | `k8s/overlays/dev/ai-agent` | `weave-dev-ai-agent` | 켬 | AI API 서버·워커 |
| `weave-dev-backend` | `k8s/overlays/dev/backend` | `weave-dev-backend` | **끔** | 모놀리스. 2026-12-02 MSA 전환 후 되돌리기용으로만 남겼다 |

| 동기화 옵션 | 동작 |
|---|---|
| `automated` | Git이 바뀌면 자동으로 Sync한다 |
| `prune` | Git에서 지운 리소스를 클러스터에서도 지운다. Namespace는 `Prune=false` 어노테이션으로 지우지 않게 막았다 |
| `selfHeal` | `kubectl edit` 등으로 클러스터에서 직접 바꾼 것을 Git 상태로 되돌린다 |
| `ApplyOutOfSyncOnly` | 바뀐 리소스만 적용한다 |

`weave-dev-backend`의 자동 동기화를 켜면 selfHeal과 HPA가 내려 둔 모놀리스를 다시 띄운다. 모놀리스로 되돌릴 때만 켠다([MSA 되돌리기](../k8s/overlays/dev/msa/README.md#되돌리기)).

## Image Updater

| 설정 | 값 |
|---|---|
| 대상 태그 | `^dev-[0-9a-f]{7}$`만 본다 (`main-*`, `ci-*`는 무시) |
| 고르는 기준 | 가장 최근에 빌드된 이미지 (`newest-build`) |
| 반영 방법 | `k8s/overlays/dev/<앱>/kustomization.yaml`의 `newTag`를 고쳐 `dev`에 바로 커밋한다 (PR 없음) |
| 커밋 | 작성자 `weave-image-updater`, 메시지 `chore: <앱> 이미지 태그 자동 갱신` |
| ECR 인증 | Pod Identity(`argocd-image-updater`)로 토큰을 받고 10시간마다 새로 받는다 (토큰 유효 12시간) |
| Git 인증 | Argo CD와 같은 GitHub App(`weave-argocd`) |

- MSA는 서비스마다 ECR 저장소가 따로 있다(`weave-<서비스>`). weave-msa CI는 바뀐 서비스의 이미지만 올리므로 커밋 하나에 일부 서비스 태그만 바뀔 수 있다.
- 새 서비스나 ECR 저장소를 추가하면 `image-updater.yaml`과 ECR 읽기 정책(`eks/iam/argocd-image-updater-ecr-policy.json`)에 같이 추가한다.
- dev 브랜치 보호 규칙을 켜게 되면 이 커밋이 막히지 않는지 확인한다.

## 배포 순서 (MSA)

- 서비스마다 `argocd.argoproj.io/sync-wave`가 있어 identity(1) → project(2) → change(3) → billing(4) 순서로 하나씩 교체된다. 앞 서비스가 Healthy가 된 뒤에 다음 서비스로 넘어간다.
- Deployment는 새 Pod가 Ready가 된 뒤 기존 Pod를 내린다(`maxSurge: 1`, `maxUnavailable: 0`). 새 Pod가 뜨지 못해도 기존 Pod가 계속 요청을 받는다.
- 서비스가 하나씩 바뀌므로 배포 중 추가로 필요한 메모리는 새 Pod 1개분이다.
- AI 워커는 `Recreate`라 배포 중 잠깐 워커가 없다. 그동안 요청은 SQS에 쌓였다가 새 워커가 처리한다.

## 알림 (Discord)

| 알림 | 조건 |
|---|---|
| 배포 완료 | Sync 성공 + Healthy. 실제로 Sync한 커밋마다 한 번 |
| Sync 실패 | 클러스터에 반영하다 실패 |
| 비교 실패 | Sync 전에 실패 (레포 읽기 실패, kustomize 오류). Git 일시 오류에도 한 번 올 수 있다 |
| Degraded | 앱 상태가 Degraded로 바뀔 때 (원인 리소스와 메시지 포함) |

- 웹훅 주소는 Secrets Manager `weave/dev/argocd/discord-webhook`에 있다. ExternalSecret이 `argocd-notifications-secret`으로 만든다.
- Degraded 알림은 Alertmanager의 Pod 알림(준비 안 됨·재시작·OOM)과 겹친다. 끄려면 `argocd-values.yaml`의 `subscriptions`에서 `on-health-degraded` 한 줄을 지우고 helm upgrade 한다.
- Pod는 정상인데 기능만 틀린 장애(500 응답 등)는 Argo CD가 Healthy로 본다. 이런 장애는 Alertmanager의 5xx 알림(`WeaveMSAHTTP5xxHigh`)과 Grafana 로그로 찾는다 ([observability README](../eks/observability/README.md)).

## 화면 접속

Ingress가 없어 port-forward로만 연다. 화면에서 Pod에 접속(exec)하는 기능은 꺼 두었다. 알림 속 Argo CD 링크도 port-forward 중일 때만 열린다.

```bash
kubectl port-forward svc/argocd-server -n argocd 8080:80   # http://localhost:8080
kubectl get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d   # 첫 로그인 (admin)
```

## 운영 규칙

- 클러스터에서 `kubectl edit`·`kubectl apply`로 앱을 직접 바꾸지 않는다. selfHeal이 Git 상태로 되돌린다. 바꿀 내용은 weave-infra에 PR로 올린다.
- 자동 배포를 잠시 멈추려면 `applications.yaml`에서 해당 앱의 `automated`를 주석 처리하고 `kubectl apply -k argocd` 한다.
- Secrets Manager 값을 바꾸면 ExternalSecret이 1시간 안에 Secret을 갱신한다. 떠 있는 Pod에는 반영되지 않으므로 `kubectl rollout restart`로 다시 띄운다.

## 롤백

2026-12-09 `weave-dev-msa`(project-service)에서 시연해 확인한 절차다. 롤백 실행부터 복구까지 약 40초 걸렸다.

1. **원인 확인**: Grafana(5xx 비율, Loki 로그)로 장애를 확인한다. Argo CD History와 Image Updater 커밋에서 문제 태그와 이전 정상 태그를 찾는다.
2. **자동 동기화 끄기**: 화면의 App Details → SYNC POLICY에서 끈다. 켜져 있으면 Argo CD가 롤백을 막는다.
   ```bash
   # 화면 대신 명령으로 끌 때
   kubectl patch application weave-dev-msa -n argocd --type merge -p '{"spec":{"syncPolicy":{"automated":null}}}'
   ```
3. **History and Rollback**: 직전 정상 리비전을 고른다. 클러스터만 되돌아가고 Git은 문제 태그 그대로라 OutOfSync가 된다(정상).
4. **복구 확인**: Pod Ready, 이미지 태그, API 응답을 확인한다.
5. **Git 되돌리기**: 둘 중 하나를 쓴다.
   - ECR에서 문제 태그를 지운다. 약 2분 안에 Image Updater가 남은 최신 이미지(이전 정상 태그)로 되돌리는 커밋을 남긴다. 시연에서 쓴 방법이다. 이미지에 다른 태그가 없으면 이미지도 함께 지워진다.
     ```bash
     aws ecr batch-delete-image --region ap-northeast-2 --repository-name weave-<서비스> --image-ids imageTag=dev-<문제 SHA>
     ```
   - 앱 레포에서 문제 커밋을 revert해 새 `dev-<SHA>` 이미지를 배포한다.
6. **자동 동기화 다시 켜기**: Git이 정상 태그로 돌아온 것을 확인한 뒤 켜고, Synced·Healthy인지 확인한다.
   ```bash
   kubectl patch application weave-dev-msa -n argocd --type merge \
     -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":true}}}}'
   ```

주의할 점

- weave-infra에서 태그 커밋만 revert하면 안 된다. Image Updater가 ECR의 가장 최근 이미지(문제 이미지)로 다시 올린다.
- Image Updater만 잠시 멈추려면 `image-updater.yaml`에서 해당 앱 항목을 빼고 `kubectl apply -k argocd` 한다.
- 롤백은 Application 단위다. `weave-dev-msa`를 롤백하면 서비스 4개와 설정이 모두 그 리비전으로 돌아간다.
- DB 마이그레이션(Flyway)은 되돌아가지 않는다. 스키마가 바뀐 배포는 롤백 전에 서비스 담당자와 확인한다.
- 자동 롤백은 없다. 문제를 발견한 사람이 위 절차로 되돌린다.
