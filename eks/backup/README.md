# 운영 백업 자동화 설계 (EKS · RDS · S3)

> 이 폴더는 **설계 문서와 승인 후 실행할 명령만** 둔다. `kubectl apply`·`aws` 리소스 변경은 PR로 자동 반영하지 않는다.
> 전체 배경·RPO/RTO·리허설 기록 방법은 [백업·복구 가이드](../../docs/backup-restore.md)를 먼저 읽는다.

## 1. 대상

| 백업 | 무엇 | 누가 | 어디에 |
| --- | --- | --- | --- |
| `weave-dev-db` | 서비스 DB(운영 업무 원본) | RDS 자동 백업 + AWS Backup | 같은 리전 스냅샷 → (승인) 교차 리전 볼트 |
| `weave-dev-vector-db` | 지식 베이스 `public.chunk_embedding` | RDS 자동 백업 + AWS Backup | 위와 같음 |
| `weave-dev-documents-*` | 원본 PDF/엑셀 + `indexing/` 파생물 | S3 버저닝 + 수명 주기 + (승인) CRR | 다른 리전 버킷 |

EKS 안의 DB 백업용 CronJob은 **두지 않는다.** RDS에는 자동 백업·PITR·AWS Backup이 이미 있고, Pod에서 `pg_dump`를 돌리면 DB/네트워크 부하는 늘고 보관·암호화·교차 리전은 직접 구현해야 하기 때문이다.
컨테이너 설정(`config.env`, `Secret`)은 Git(선언)과 Secrets Manager(값)이 각각 원본이므로 별도 DB 백업 대상이 아니다.

## 2. 왜 AWS Backup 플랜인가

```
RDS 자동 백업(aws:rds, 7일, PITR 원문)
        └─ AWS Backup 규칙(복사/볼트) → 일일 스냅샷 + 주간/월간 보존 → (승인) 교차 리전·교차 계정 복사
```

- PITR(분 단위 RPO)은 RDS 자동 백업이 담당한다. `BackupRetentionPeriod`를 0으로 만들거나 자동 백업을 끄면 AWS Backup 연속 백업도 깨진다 → **보관 기간은 7일 이상 유지**.
- AWS Backup은 장기 보존(주/월)·교차 리전·교차 계정·볼트 잠금(Vault Lock)을 관리한다. 4주 뒤에 발견되는 실수 삭제/랜섬웨어를 위한 장치다.
- PITR 복원은 같은 리전·같은 계정에서만 된다. 리전/계정 장애 대비는 교차 리전 복사(CRR)뿐이다.

## 3. 적용(승인 후, 매뉴얼) — AWS Backup

사전 확인(읽기 전용)

```bash
aws rds describe-db-instances --region ap-northeast-2 \
  --query 'DBInstances[].[DBInstanceIdentifier,BackupRetentionPeriod,LatestRestorableTime,DeletionProtection]' --output table
aws backup list-backup-plans --region ap-northeast-2
aws backup list-backup-vaults --region ap-northeast-2
```

생성 순서(피어 승인 필요): ①백업 전용 볼트 → ②IAM 역할(서비스 연결 역할) → ③백업 계획(일일 03:00 KST, lifecycle로 주/월 보존) → ④리소스 선택(태그 또는 ARN) → ⑤(승인) 교차 리전 보관 볼트로 복사 → ⑥콘솔에서 **온디맨드 백업 1회 실행** → ⑦§5 검증.

역할 예시(최소 권한, 실제 정책은 보안 담당 확인)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow",
      "Action": ["rds:DescribeDBInstances","rds:ListTagsForResource","rds:DescribeDBClusters"],
      "Resource": "*" },
    { "Effect": "Allow",
      "Action": ["backup:StartBackupJob","backup:CopyIntoBackupVault"],
      "Resource": "*" }
  ]
}
```

리소스 선택은 이름 하드코딩보다 **태그**(예: `backup=weave-daily`)로 한다. 새 DB/볼륨을 추가할 때 태그만 붙이면 된다.

## 4. 적용(승인 후, 매뉴얼) — S3 문서 버킷

```bash
BUCKET=weave-dev-documents-054554729280-ap-northeast-2-an
aws s3api get-bucket-versioning --bucket "$BUCKET"     # 현재: 꺼짐
aws s3api get-bucket-lifecycle-configuration --bucket "$BUCKET"
```

1. **버저닝 켜기**: `aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled`
2. **수명 주기**: 비현재 버전은 30일 후 만료(비용 절감), 현재 버전은 Intelligent-Tiering 또는 90일 후 Glacier IR. 실수 삭제 복구 기간(30일)은 §1 RPO/RTO와 함께 팀이 결정한다.
3. **(승인) CRR**: 다른 리전에 `weave-prod-documents-...` 복제 버킷 + 복제 IAM 역할. `DeleteMarker` 복제도 켜서 삭제 이력까지 보존.
4. 삭제 후 복구는 `aws s3api delete-object --delete-marker` 대신 버전 지정 삭제 금지, 필요 시 지정 버전을 최신으로 복사(`copy-object --copy-source`).

> `indexing/` 파생물은 재생성 가능하지만, 원본보다 크고 재색인 비용의 일부이므로 함께 버저닝한다.

## 5. 백업이 실제로 도는지 확인 (매일/매주)

| 확인 | 명령 | 정상 |
| --- | --- | --- |
| RDS 자동 백업 | `aws rds describe-db-instances --query 'DBInstances[].{id:DBInstanceIdentifier,ret:BackupRetentionPeriod,last:LatestRestorableTime}'` | `last`가 30분 이내, `ret ≥ 7` |
| AWS Backup 작업 | `aws backup list-backup-jobs --by-resource-arn <ARN> --max-results 5` | 최근 작업 `COMPLETED` |
| 볼트 복구 지점 | `aws backup list-recovery-points-by-backup-vault --backup-vault-name <VAULT>` | 오늘 날짜 지점 존재 |
| S3 버저닝 | `aws s3api get-bucket-versioning --bucket $BUCKET` | `Enabled` |

알림은 기존 Grafana(CloudWatch, `eks/observability/grafana-alerting/`)에 `AWS/Backup` 지표(`NumberOfBackupJobsFailed`)와 `aws backup get-backup-plan` 기반 규칙을 추가하는 것을 권장한다(규칙 파일은 승인 후 PR).

## 6. 복구 리허설 (분기 1회)

1. **최신 자동 스냅샷**으로 `weave-dev-db-dr`, `weave-dev-vector-db-dr` 복원 → §7 체크리스트로 행 수·표본 확인.
2. 구간 복구(PITR)도 1회: 3시간 전 `restore-time`으로 또 하나 복원해 최근 변경 요청/문서 메타가 그 시점까지인지 확인.
3. S3: 대표 객체 이전 버전 1개를 지정 복구.
4. 결과를 [백업·복구 가이드 §8](../../docs/backup-restore.md) 표에 기록하고, RTO/RPO를 실제 측정값으로 갱신.

리허설 후 DR 인스턴스는 즉시 삭제(최종 스냅샷도 남기지 않음). 원본 인스턴스·S3는 건드리지 않는다.
