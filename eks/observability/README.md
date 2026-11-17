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
- 트레이스: OTLP → Alloy → Tempo → S3. 테스트 trace로 검증했으며 실제 앱 계측은 후속 작업이다.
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

`dashboards/`의 Classic JSON 세 개를 Grafana Import에서 가져와 `weave` 폴더에 저장한다. 메트릭 JSON은 Prometheus 데이터 소스 UID `prometheus`를 사용한다. 다른 UID 환경에서는 Import 후 데이터 소스를 맞춘다. 로그 JSON은 Import할 때 Loki를 선택한다. JSON 파일 저장만으로 자동 배포되지는 않는다.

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

로그 대시보드의 AI 패널은 헬스체크·메트릭 조회를 제외한다. 오류 패널은 문자열 검색이므로 클래스명의 Exception 때문에 WARN 로그도 검색될 수 있다. No data만으로 수집 장애나 서비스 정상을 판단하지 않는다.

OTLP 내부 수신 주소는 `weave-alloy.monitoring.svc.cluster.local:4317`(gRPC), `:4318`(HTTP, `/v1/traces`)이다. 실제 앱 계측·서비스 간 trace 문맥 전달·로그 trace_id 연계는 아직 구현하지 않았다.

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
- 실제 트래픽 기준 성능 검증, 알림, RDS exporter·CloudWatch 연계는 후속 작업이다.
