# EKS 클러스터 (`weave-shared-eks`)

dev 환경이 올라가는 EKS 클러스터, 그리고 클러스터에 한 번 설치하는 구성 요소(애드온·컨트롤러·IAM)를 둔다. 앱 매니페스트는 [`k8s/`](../k8s/README.md)에, 배포 자동화는 [`argocd/`](../argocd/README.md)에 있다.

명령은 모두 사용자가 직접 실행한다. 클러스터·노드 그룹·IAM을 만들거나 바꾸는 명령은 비용과 서비스에 영향을 주므로 팀에 먼저 알린다.

## 파일

| 파일 | 내용 |
|---|---|
| `cluster.yaml` | eksctl 클러스터 정의: VPC·서브넷, 애드온, 노드 그룹 3개 |
| `lbc-values.yaml` | AWS Load Balancer Controller Helm 값 (차트 3.6.2). 설치 명령은 파일 맨 위 |
| `lbc-iam-policy.json` | Load Balancer Controller IAM 정책. 공식 파일(v3.6.2)을 그대로 받았다 |
| `eso-values.yaml` | External Secrets Operator Helm 값 (차트 2.14.0). 설치 명령은 파일 맨 위 |
| `iam/*.json` | Pod Identity로 연결하는 IAM 정책 ([아래 표](#iam-정책과-pod-identity)) |
| `iam/gmail-push-oidc-README.md` | Gmail 푸시 검증에 AWS IAM 리소스가 필요 없는 이유 |
| `argocd/` | Argo CD·Image Updater Helm 값 ([argocd/README.md](../argocd/README.md)) |
| `observability/` | Prometheus·Loki·Tempo·Alloy·Grafana·알림 ([README](observability/README.md)) |
| `backup/` | RDS·S3 운영 백업 설계 ([README](backup/README.md)) |
| `s3/` | 문서 버킷 CORS ([README](s3/README.md)) |
| `alb-test.yaml` | 기록용. 2026-11-11 ALB 경로를 시험할 때 쓰고 지운 임시 리소스. 다시 적용하지 않는다 |

## 클러스터

| 항목 | 값 |
|---|---|
| 이름 / 리전 / 버전 | `weave-shared-eks` / `ap-northeast-2` / 1.36 |
| VPC | `vpc-02a69be5a9724a659` (`10.0.0.0/16`) |
| 노드 서브넷 | private만: `weave-dev-private-app-a`(2a), `weave-dev-private-app-c`(2c). ALB는 서브넷 태그로 public A·C에 놓인다 |
| API 엔드포인트 | public + private. 허용 IP는 코드에 남기지 않고 EKS 콘솔에서 설정한다 |
| 접근 권한 | `authenticationMode: API`. 팀원 Access Entry는 코드에 남기지 않고 EKS 콘솔에서 추가한다 |

### 애드온

| 애드온 | 설정 |
|---|---|
| `vpc-cni` | NetworkPolicy 사용(`enableNetworkPolicy`). Prefix Delegation으로 노드당 Pod 수가 ENI 한도에 묶이지 않는다 |
| `coredns`, `metrics-server` | 영역(AZ)마다 1개씩 강제 분산, PDB `maxUnavailable: 1` |
| `kube-proxy`, `eks-pod-identity-agent` | 기본값 |
| `aws-ebs-csi-driver` | `cluster.yaml` 밖에서 설치한다. 관측 도구 저장소(EBS)에 쓴다 ([observability README](observability/README.md#사전-준비)) |

### 노드 그룹

모두 t3.medium(2 vCPU, 4GiB), Amazon Linux 2023, gp3 30GB, 노드당 Pod 최대 30개다. Pod에서 EC2 메타데이터(IMDS)를 조회하지 못하게 막아 두었다(`disablePodIMDS`).

| 노드 그룹 | 대수 | 영역 | 용도 | 구분 |
|---|---|---|---|---|
| `weave-ng-2` | 2 | 2a·2c 한 대씩 | 일반 Pod: MSA 서비스, Argo CD, Prometheus, 컨트롤러 | 없음 |
| `weave-ng-ai` | 1 | 지정 안 함 | AI API 서버·워커 (#101) | label·taint `weave.io/role=ai` |
| `weave-ng-obs` | 1 | 2a 고정 | Loki·Tempo·Grafana (#134) | label·taint `weave.io/role=observability` |

- 전용 노드 그룹은 taint로 다른 Pod를 막는다. 그 노드에 올릴 Pod에는 같은 키의 `nodeSelector`와 `tolerations`를 넣는다. 노드마다 뜨는 기본 Pod(aws-node, kube-proxy, ebs-csi-node, eks-pod-identity-agent, node-exporter)는 모든 taint를 허용해 그대로 뜬다.
- AI 워커는 메모리 2Gi를 예약해야 뜬다. 일반 노드에 섞여 있으면 2Gi 빈자리가 없는 날이 생겨 전용 노드로 옮겼다.
- 관측 노드는 2a에만 띄운다. Loki·Tempo·Grafana 저장소(EBS)가 2a에 있고, EBS는 다른 영역 노드에 붙일 수 없다. Prometheus는 저장소가 2c라 일반 노드에 둔다.
- `weave-ng-2`는 2a·2c에 한 대씩 있어야 한다. coredns·metrics-server가 영역마다 1개씩 떠야 하고 Prometheus 저장소가 2c에 있다.

## 노드 시간표 (9to6)

비용을 줄이려고 노드를 업무 시간에만 띄운다. 시간표 `weave-start`가 업무 시간(9to6)에만 노드 그룹을 띄우고, 그 밖에는 0대로 내린다(`minSize: 0`). 시간표 설정 자체는 이 저장소에 없다.

- 노드 그룹마다 시간표에 따로 등록한다. 노드 그룹을 새로 만들거나 대수(`maxSize`)를 바꾸면 시간표도 같이 고친다.
- 노드는 매일 새로 만들어진다. 노드 하나에 직접 붙인 label·taint는 다음 날 사라지므로 노드 그룹(`cluster.yaml`)에 둔다.
- 업무 시간 밖에는 앱과 관측 도구가 모두 내려가 있다. Alertmanager도 평일 09:10~18:00에만 Discord로 알림을 보낸다.

## 처음 설치 순서

새 클러스터를 만들 때의 순서다. 각 Helm 설치 명령은 values 파일 맨 위에 있다.

1. **클러스터·노드 그룹**: `eksctl create cluster -f eks/cluster.yaml`. 만든 뒤 EKS 콘솔에서 API 허용 IP와 팀원 Access Entry를 추가한다
2. **IAM 정책·Pod Identity 연결**: [아래 표](#iam-정책과-pod-identity)대로 만든다
3. **AWS Load Balancer Controller**: `eks/lbc-values.yaml` (네임스페이스 `weave-system`)
4. **External Secrets Operator**: `eks/eso-values.yaml` (네임스페이스 `weave-system`)
5. **EBS CSI 애드온과 관측 도구**: [observability README](observability/README.md)
6. **Argo CD·Image Updater**: `eks/argocd/*.yaml` 설치 후 `kubectl apply -k argocd` ([argocd README](../argocd/README.md))
7. **앱**: Argo CD가 `k8s/overlays/dev/*`를 배포한다. 앱별 사전 준비(RDS 계정, Secrets Manager)는 [k8s README](../k8s/README.md)와 [MSA README](../k8s/overlays/dev/msa/README.md)

## IAM 정책과 Pod Identity

Pod에 AWS 권한을 줄 때는 액세스 키 대신 EKS Pod Identity를 쓴다. 정책 파일로 IAM 정책을 만들고, 역할을 ServiceAccount에 연결한다.

| 네임스페이스 | ServiceAccount | 정책 | 권한 |
|---|---|---|---|
| `weave-system` | `aws-load-balancer-controller` | `lbc-iam-policy.json` | ALB 생성·대상 등록 |
| `weave-system` | `external-secrets` | `iam/eso-secretsmanager-policy.json` | Secrets Manager `weave/dev/*`와 RDS 자격 증명 2개 읽기 |
| `argocd` | `argocd-image-updater` | `iam/argocd-image-updater-ecr-policy.json` | ECR 저장소 6개 이미지 조회 |
| `weave-dev-ai-agent` | `weave-ai-agent` | `iam/ai-agent-s3-policy.json`, `iam/ai-agent-bedrock-policy.json` | 문서 버킷 읽기·쓰기, 허용한 Bedrock 모델 호출 (API 서버·워커가 같이 씀) |
| `weave-dev-msa` | `project-service`, `change-service` | 모놀리스(`weave-backend`)와 같은 역할 | 문서 버킷, SQS ([MSA README 0단계](../k8s/overlays/dev/msa/README.md#0-사전-준비-aws)) |
| `weave-dev-backend` | `weave-backend` | `iam/backend-s3-policy.json` | 문서 버킷 (모놀리스, 되돌리기용) |
| `kube-system`, `monitoring` | EBS CSI, Loki, Tempo, Grafana | [observability README](observability/README.md#사전-준비) | EBS, 관측 S3 버킷, CloudWatch 조회 |

- SQS 권한 정책은 이 저장소에 파일로 없다. 역할에 붙은 정책을 AWS에서 확인한다.
- 정책 파일을 고친 뒤에는 AWS의 정책에 새 버전으로 반영한다(`aws iam create-policy-version --set-as-default`).
- 연결은 새로 뜨는 Pod부터 적용된다. 이미 떠 있는 Pod는 다시 띄운다.

```bash
# weave-infra 폴더에서 실행한다 (file:// 경로가 상대 경로라 다른 폴더에서는 정책이 만들어지지 않는다)
aws iam create-policy --policy-name <정책 이름> --policy-document file://eks/iam/<파일>.json
eksctl create podidentityassociation --region ap-northeast-2 --cluster weave-shared-eks \
  --namespace <네임스페이스> --service-account-name <SA> \
  --role-name <역할 이름> --permission-policy-arns <정책 ARN>

# 확인
aws eks list-pod-identity-associations --cluster-name weave-shared-eks --region ap-northeast-2
```

eksctl이 만드는 CloudFormation 스택은 삭제 방지가 켜져 있다. 연결을 지울 때는 `eksctl delete podidentityassociation`을 쓴다.

## 상태 확인

```bash
kubectl get nodes -L eks.amazonaws.com/nodegroup,topology.kubernetes.io/zone   # 노드 그룹·영역
kubectl top nodes                                                             # 실제 사용량
kubectl describe node <노드 이름> | sed -n '/Allocated resources/,/Events/p'   # requests·limits 합계
eksctl get nodegroup --cluster weave-shared-eks --region ap-northeast-2
```

## 바꿀 때 주의할 점

- 노드를 늘리거나 노드 그룹을 추가하면 비용이 늘어난다. 먼저 팀에 알린다.
- 노드 그룹의 일부 값(예: `maxPodsPerNode`)은 기존 노드 그룹에서 바꿀 수 없다. 새 노드 그룹을 만들고 옮긴다(`weave-ng` → `weave-ng-2`).
- 노드당 Pod 한도를 올리면 kubelet 예약 메모리도 늘어난다(약 11MiB × 한도 + 255MiB). 필요한 만큼만 올린다.
- EBS 저장소는 영역에 묶인다. 노드 그룹의 영역을 바꾸면 관측 도구가 뜰 노드가 없어질 수 있다.
- IAM 정책의 권한을 넓히는 변경(`"*"` 리소스 등)은 리뷰를 받는다.
