# EKS 개발 환경 관측

앱과 동일한 EKS 클러스터의 `monitoring` 네임스페이스에서 운영한다. 현재 별도 관측 노드 그룹은 사용하지 않는다.

## 구성과 버전

| Helm 릴리스 | 차트 | 고정 버전 | 저장소 |
| --- | --- | --- | --- |
| weave-monitoring | prometheus-community/kube-prometheus-stack | 93.3.0 | https://prometheus-community.github.io/helm-charts |
| weave-loki | grafana/loki | 7.6.0 | https://grafana.github.io/helm-charts |
| weave-alloy | grafana/alloy | 1.16.0 | https://grafana.github.io/helm-charts |
| weave-tempo | grafana-community/tempo | 3.2.1 | https://grafana-community.github.io/helm-charts |

- 메트릭: node-exporter·kube-state-metrics·kubelet 및 앱 ServiceMonitor → Prometheus → Grafana
- 로그: 앱 표준 출력 → Alloy(Kubernetes 로그 API) → Loki → S3
- 트레이스: OTLP → Alloy → Tempo → S3. 테스트 trace와 백엔드 `/livez`·AI `/health` 실제 요청의 Grafana 조회를 확인했다. 서비스 간 단일 trace 연결은 후속 검증 사항이다.
- Grafana·Prometheus·Loki·Tempo는 내부 Service로 접근한다.
- Alertmanager는 비활성화되어 있다. 알림 수신 경로는 아직 구성하지 않았다.

## 사전 준비

- 올바른 AWS 프로필과 `weave-shared-eks` kubeconfig, Helm 및 kubectl이 필요하다.
- EBS CSI 애드온과 해당 IAM 역할·Pod Identity 연결이 필요하다. 설치한 애드온 버전은 `v1.68.0-eksbuild.1`이다.
- Loki와 Tempo 전용 S3 버킷 및 각각의 IAM 역할·정책을 준비한다. 정책은 해당 버킷에 대한 ListBucket/GetBucketLocation과 객체 GetObject/PutObject/DeleteObject를 허용한다.
- EKS Pod Identity agent와 아래 서비스 계정 연결을 준비한다. 정적 AWS 액세스 키는 values에 넣지 않는다.

| 네임스페이스 | 서비스 계정 | 용도 |
| --- | --- | --- |
| kube-system | ebs-csi-controller-sa | EBS CSI 역할 |
| monitoring | weave-loki | Loki 버킷 접근 역할 |
| monitoring | weave-tempo | Tempo 버킷 접근 역할 |
| monitoring | weave-monitoring-grafana | CloudWatch 조회 역할 |

## 로컬 설정 준비

저장소 루트에서 실행한다. 실제 버킷명이 담긴 두 values 파일은 Git에서 제외한다. 기존 파일이 있으면 복사하지 말고 기존 설정을 사용한다.

```bash
cp -n eks/observability/loki-values.example.yaml eks/observability/loki-values.yaml
cp -n eks/observability/tempo-values.example.yaml eks/observability/tempo-values.yaml
```

`YOUR_LOKI_BUCKET_NAME`과 `YOUR_TEMPO_BUCKET_NAME`을 각 버킷의 전체 이름으로 바꾼다. 리전은 `ap-northeast-2`이다.

## 배포

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo add grafana https://grafana.github.io/helm-charts
helm repo add grafana-community https://grafana-community.github.io/helm-charts
helm repo update
kubectl apply -f eks/observability/storageclass.yaml
kubectl apply -f eks/observability/priorityclass.yaml
helm upgrade --install weave-monitoring prometheus-community/kube-prometheus-stack --version 93.3.0 --namespace monitoring --create-namespace -f eks/observability/values.yaml --wait --timeout 15m
helm upgrade --install weave-loki grafana/loki --version 7.6.0 --namespace monitoring -f eks/observability/loki-values.yaml --wait --timeout 15m
helm upgrade --install weave-tempo grafana-community/tempo --version 3.2.1 --namespace monitoring -f eks/observability/tempo-values.yaml --wait --timeout 15m
helm upgrade --install weave-alloy grafana/alloy --version 1.16.0 --namespace monitoring -f eks/observability/alloy-values.yaml --wait --timeout 15m
kubectl apply -f eks/observability/app-servicemonitors.yaml
```

EBS CSI 컨트롤러 배치 설정은 아래 명령으로 EKS 관리형 애드온에 적용한다. 일반 Kubernetes 매니페스트가 아니다.

```bash
aws eks update-addon --cluster-name weave-shared-eks --addon-name aws-ebs-csi-driver --configuration-values file://eks/observability/ebs-csi-addon-config.json --region ap-northeast-2 --profile weave-console
aws eks wait addon-active --cluster-name weave-shared-eks --addon-name aws-ebs-csi-driver --region ap-northeast-2 --profile weave-console
```

컨트롤러 2개를 2개 AZ에 강제 분산한다. 한쪽 AZ만 사용 가능하면 하나는 Pending 상태가 될 수 있다.

## 앱 메트릭 전제 조건

- 백엔드: `weave-dev-backend` 네임스페이스, Service `weave-backend`, 이름이 `metrics`인 8081 포트, 경로 `/actuator/prometheus`.
- AI: `weave-dev-ai-agent` 네임스페이스, Service `weave-ai-agent`, 이름이 `http`인 8000 포트, 경로 `/metrics`.
- 두 Service 모두 `app.kubernetes.io/part-of: weave` 라벨이 필요하다.
- 백엔드는 Actuator·Prometheus registry 의존성과 `MANAGEMENT_SERVER_PORT=8081`, `MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE=health,prometheus`가 필요하다.
- AI는 메트릭 계측 코드와 `METRICS_ENABLED=true`가 필요하다.
- ServiceMonitor가 `application`과 `environment=dev` 타깃 라벨을 붙인다. 메트릭 포트·경로는 외부 Ingress에 연결하지 않는다.

## Grafana와 대시보드

```bash
kubectl port-forward -n monitoring svc/weave-monitoring-grafana 3001:80
```

http://localhost:3001 에 접속한다. 초기 관리자 비밀번호는 `weave-monitoring-grafana` Secret에서 별도로 조회한다. UI에서 변경한 비밀번호는 초기 Secret 값과 다를 수 있다.

Prometheus는 차트 기본 데이터 소스를 사용한다. 아래 두 데이터 소스는 Grafana에서 추가한다.

| 종류 | URL |
| --- | --- |
| Loki | http://weave-loki.monitoring.svc.cluster.local:3100 |
| Tempo | http://weave-tempo.monitoring.svc.cluster.local:3200 |

대시보드는 현재 Grafana의 `00-weave` 폴더에서 관리한다. 기본 대시보드는 별도로 유지한다. JSON 파일 저장·Git 머지만으로 Grafana에 자동 반영되지 않는다. 같은 UID로 가져오면 기존 대시보드에 덮어쓸 수 있다.

| 파일 | 용도 | 데이터 소스 |
| --- | --- | --- |
| weave-overview-dev.json | 종합 현황 | Prometheus |
| weave-backend-dev.json | API·JVM·DB Pool 상세 | Prometheus |
| weave-ai-dev.json | AI API·Pod·Bedrock 상세 | Prometheus·CloudWatch |
| weave-infra-dev.json | EKS·Namespace·RDS·PVC 상세 | Prometheus·CloudWatch |
| weave-app-logs-dev.json | 로그 흐름·오류 단서·원본 조회 | Loki |
| weave-bedrock-dev.json | 모델별 기간 합계·가중 평균 지연·시간별 기록 | CloudWatch |

Classic JSON은 Import에서 필요한 데이터 소스를 선택한다. 내보낸 JSON에 실제 데이터 소스 UID가 고정된 경우 대상 환경의 UID와 일치하는지 확인한다. Bedrock 파일은 `dashboard.grafana.app/v2` 형식이므로 현재 Grafana의 v2 JSON Model 편집 화면에서 적용한다. 다른 환경에서는 v2의 CloudWatch 데이터 소스 참조도 수정해야 한다. 형식이 다른 파일을 Classic provisioning에 그대로 넣지 않는다.

인프라 대시보드는 설치된 kube-prometheus-stack 기본 패널의 쿼리·표·기록 규칙을 재사용한다. 클러스터 상단과 RDS·monitoring PVC는 Namespace 선택과 무관하며, 중간 Namespace 상세만 필터링된다. 기록 규칙이 없는 환경에서는 일부 패널이 비어 있을 수 있다. 원본 기본 대시보드의 노드·워크로드·Pod·PVC 화면으로 이동하는 링크를 포함한다.

`READY`는 배포 준비 상태, `UP`은 메트릭 수집 성공이다. 업무 성공을 보장하지 않는다. 무요청 구간의 지연·오류율은 계산할 수 없으며 `UNKNOWN`이나 빈 결과로 표시될 수 있다. 9to6 노드 운영의 야간 수집 공백은 추이 패널의 `spanNulls: false`로 유지한다. 모든 네임스페이스의 미설정 CPU limits를 0% 정상으로 해석하지 않는다.

## 확인

```bash
kubectl get pods,pvc -n monitoring
kubectl get servicemonitors -n monitoring
kubectl get pods -n kube-system -l app=ebs-csi-controller -o wide
```

Grafana Explore에서 다음을 조회한다.

```promql
up{application=~"weave-backend|weave-ai",environment="dev"}
```

두 앱 모두 1이어야 한다. 로그는 아래 쿼리로 최신 유입을 확인한다.

```logql
{namespace=~"weave-dev-backend|weave-dev-ai-agent"}
```

로그 대시보드의 AI 패널은 헬스체크·메트릭 조회를 제외한다. 오류 패널은 ERROR·FATAL·Traceback 키워드 검색이며 구조화된 레벨 판정은 아니다. 누락·오탐이 있을 수 있고 오류 로그 줄 수를 장애 건수로 해석하지 않는다. No data만으로 수집 장애나 서비스 정상을 판단하지 않는다.

OTLP 내부 수신 주소는 `weave-alloy.monitoring.svc.cluster.local:4317`(gRPC), `:4318`(HTTP, `/v1/traces`)이다. 백엔드 OpenTelemetry Java agent와 AI Python 자동 계측을 적용해 각 서비스의 실제 HTTP trace 조회를 확인했다. 백엔드 → AI 단일 trace 연결, Agent·검색·Bedrock 상세 span, 로그 trace_id 연계는 아직 완료하지 않았다.

## 저장과 운영 제약

| 구성 요소 | EBS PVC | 보관 |
| --- | --- | --- |
| Prometheus | 20Gi | 7일 또는 크기 15GB 기준 |
| Grafana | 2Gi | 사용자·설정·대시보드 DB |
| Loki | 5Gi | 로컬 작업 데이터, 로그 장기 저장 S3, 보관 168h |
| Tempo | 5Gi | 로컬 WAL 등, trace 장기 저장 S3, 보관 168h |

- StorageClass는 `Retain`이다. PVC나 Helm 릴리스를 삭제해도 EBS가 남을 수 있으며 별도 정리가 필요하다.
- 노드를 내려도 EBS·S3 저장 비용은 지속된다. 노드 중지 시간에는 앱과 관측 도구 모두 수집·조회할 수 없다.
- EBS는 AZ에 종속되므로 재시작 시 해당 AZ에 사용 가능한 노드가 필요하다.
- Alloy는 단일 Deployment로 로그 API를 사용한다. 재시작 시 과거 로그 재수집과 Loki의 오래된 로그 거부가 발생할 수 있으며 커서 영속화는 후속 검토 사항이다.
- 실제 업무 트래픽 성능 검증, 알림, postgres-exporter, 문서·Agent 업무 메트릭은 후속 작업이다. CloudWatch의 Bedrock·RDS 지표 조회는 확인했다.

## 관측 Pod 우선순위

Prometheus·Grafana·Loki·Tempo에 `weave-observability` PriorityClass(value 10000, PreemptLowerPriority)를 사용한다. 시스템 PriorityClass는 변경하지 않는다. 자원이 부족하면 낮은 우선순위 앱·기타 Pod를 선점할 수 있고 Pod 개수 한도 자체는 늘어나지 않는다. 노드 기동 후 배치와 앱 가용성을 함께 확인한다.

## CloudWatch 연결 재현

이 설정은 EKS 안의 자체 Grafana용이다. 콘솔에서 생성한 IAM 정책·역할·Pod Identity 연결과 Grafana 데이터 소스는 Helm values에 자동 저장되지 않는다. 아래 절차와 정책 예시로 재현한다.

1. IAM 정책 `weave-dev-grafana-cloudwatch-policy`를 `cloudwatch-policy.example.json` 내용으로 생성한다.
2. EKS Pod Identity용 역할 `weave-dev-grafana-cloudwatch-role`을 만들고 위 정책을 연결한다. 신뢰 주체는 `pods.eks.amazonaws.com`, 동작은 `sts:AssumeRole`, `sts:TagSession`이다.
3. EKS `weave-shared-eks`의 Pod Identity에서 namespace `monitoring`, service account `weave-monitoring-grafana`에 역할을 연결한다.
4. Grafana Deployment를 재시작해 새 Pod에 자격 증명 환경 변수와 토큰 볼륨이 주입되게 한다.

```bash
kubectl rollout restart deployment/weave-monitoring-grafana -n monitoring
kubectl rollout status deployment/weave-monitoring-grafana -n monitoring --timeout=5m
```

Grafana CloudWatch 데이터 소스에서 Authentication Provider를 `AWS SDK Default`, Default Region을 `ap-northeast-2`로 선택한다. Assume Role ARN과 정적 액세스 키는 입력하지 않는다. Save & test에서 metrics API와 logs API 검사가 성공하는지 확인한다.

정책은 서울 리전의 메트릭 조회와 로그 그룹 목록 조회만 허용한다. Save & test의 로그 검사를 위해 `logs:DescribeLogGroups`를 포함했지만 Logs Insights 검색·로그 내용 조회는 허용하지 않는다. 필요 시 별도로 범위를 정해 추가한다.

### 확인한 CloudWatch 지표

- `AWS/Bedrock`: ModelId로 `apac.amazon.nova-micro-v1:0`, `global.anthropic.claude-haiku-4-5-20251001-v1:0` 구분.
- `AWS/RDS`: DBInstanceIdentifier `weave-dev-db`, `weave-dev-vector-db`.
- Bedrock 호출·입출력 토큰은 5분 Sum, 시간별 지연은 5분 Average. 기간 평균 지연은 InvocationLatency의 기간 Sum 합계 / SampleCount 합계로 계산한다. 기간 집계 경계는 CloudWatch 버킷에 따라 선택 시각과 약간 다를 수 있다.
- CLI·플레이그라운드·다른 앱 호출도 모델 지표에 포함될 수 있다. AI 업무 성공률이나 실제 청구 비용으로 해석하지 않는다.
- RDS CPU·가용 메모리·연결·남은 저장 공간·I/O 지연은 1분 Average를 조회한다. I/O 지연은 SQL 실행 시간과 다르다.
- CloudWatch는 대시보드 조회 시 AWS API를 호출한다. 자동 새로고침은 현재 기본 비활성화이며 필요에 따라 설정한다.

기본 검증은 JSON 구문·공백 검사와 실제 Grafana 조회로 수행했다. HTTP histogram 기반 p50/p95/p99, 업무 성공률·재시도·대기시간·비용 추정은 수집 범위와 정의 확정 후 추가한다.
