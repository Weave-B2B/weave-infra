# 백업·복구 (지식 베이스 · DB) — 자동화 설계와 복구 리허설 절차

> 범위: 로컬 MSA는 이 문서의 스크립트로 **실제 백업/복구 리허설을 실행**한다. 운영(EKS/RDS/S3)은
> 이 문서의 설계를 따르며, 리소스 생성·복원은 **승인 후** 매뉴얼로 실행한다(레포 PR에도 `terraform apply`·`aws` 변경 명령은 넣지 않는다).
> 데이터 원본: 서비스 DB `weave-dev-db`(운영 업무 데이터, **source of truth**), 지식 베이스 `weave-dev-vector-db`(`public.chunk_embedding`, 문서 청크·임베딩·필터 메타데이터), 문서 원본 S3 `weave-dev-documents-*`(PDF/엑셀 원본 + `indexing/` 파생물).

## 1. 무엇을 왜 백업하는가

| 대상 | 위치 | 백업하지 않으면 | 복구 수단 |
| --- | --- | --- | --- |
| 업무 데이터 | RDS `weave-dev-db` (identity/project/change/billing 스키마) | 프로젝트·문서 메타·변경요청·견적 유실 | RDS 자동 스냅샷/PITR, 수동 스냅샷, `pg_dump` |
| **지식 베이스 인덱스** | RDS `weave-dev-vector-db` `public.chunk_embedding` | 검색·AI 근거 검색 불가. 원본에서 **재생성은 유료 임베딩 호출 + 시간** 필요 | RDS 스냅샷/PITR, `pg_dump -t chunk_embedding`, 또는 원본에서 재색인 |
| 문서 원본 | S3 `weave-dev-documents-*` (`<key>` 원본, `indexing/` 파생물) | 원본 PDF/엑셀 유실 시 인덱스도 재생성 불가(최악의 단일 장애점) | 버전 관리 + 수명 주기, CRR, `s3 sync` |
| 임베딩 신원 | `.env.msa`(로컬) / Secrets Manager(운영) | 벡터는 있어도 **어떤 프로필(provider·model·dim)로 만든 벡터인지** 모르면 검색이 다른 프로필과 섞임 | 백업 manifest, ESO 시크릿 경로 |

핵심 원칙

- **DB는 RPO를 결정하고, S3 원본은 "복구 가능성 자체"를 결정한다.** RDS 스냅샷은 원본 S3 객체를 담지 않는다.
- **지식 베이스는 원본 DB와 별도 DB**다. 같이 백업하되 복구 순서는 `원본 S3 → 서비스 DB → 벡터 DB`(재색인을 쓰면 벡터 DB는 마지막에 비우고 다시 채운다).
- 스냅샷 PITR은 같은 리전·같은 계정 안에서만 복원된다. 계정·리전 전체 손실은 **S3 CRR(다른 리전)**이 필요하다.

## 2. 현재 상태와 목표(목표 RPO/RTO)

2026-12-14 실측(읽기 전용) 기준

| 항목 | 현재 | 문제 |
| --- | --- | --- |
| RDS 자동 백업 | 7일 보관, 백업 시각 존재, `LatestRestorableTime` 정상 | 보관 7일, **삭제 방지(DeletionProtection) 꺼짐** |
| EKS 내 백업 | CronJob/Job 없음 | "자동화" 없음 |
| AWS Backup | 플랜 없음 | 교차 리전·교차 계정 사본 없음 |
| S3 문서 버킷 | **버저닝 꺼짐, 수명 주기 없음** | 실수 overwrite/삭제 시 복구 불가 |
| 확장형 모니터링 / 성능 개선 도우미 | 꺼짐 | 쿼리 단위 복구 분석 불가 |

권장 목표

| 항목 | 목표 | 근거 |
| --- | --- | --- |
| RPO | 업무 DB ≤ 15분(자동 백업 5분 PITR), 지식 베이스 ≤ 24시간(매일 03:00 KST 스냅샷, 색인은 재생성 가능) | 지식 베이스는 원본+임베딩으로 복구되므로 DB보다 느슨해도 된다 |
| RTO | 서비스 DB 1시간 이내, 지식 베이스 2시간 이내 | 검증된 복구 시간 + 재색인/재임베딩 시간 |
| 보존 | 자동 7일 + 매주 월요일 수동 스냅샷 4주 + 월 1회 12개월(AWS Backup life cycle) | 실수 삭제·랜섬웨어를 4주 뒤에 발견하는 경우까지 |
| 리허설 | **분기 1회** 이상, 운영은 최신 스냅샷으로 복원 측정 | 문서만 있는 복구 계획은 계획이 아니다 |

## 3. 자동화 구조

```text
                  ┌──────────────────────── 취약: 계정/리전 전체 손실 ─┐
운영             AWS Backup ──(RDS 자동 백업이라는 원문을 복사 가능)│
                    │  selection: weave-dev-db, weave-dev-vector-db        │
                    │  plan: 매일 03:00 스냅샷 + PITR 규칙                 │
                    └── copy ─────────────► 백업 전용 보관 → (승인 후) 교차 리전/교차 계정 볼트
S3 documents      버저닝 + Intelligent-Tiering 수명 주기 + (승인 후) CRR
                  └── delete marker·이전 버전 = 백업 원본 보존
로컬 MSA          scripts/msa-backup.py  backup  → .msa-backups/<시각>/ {database.dump, vectors.dump,
                  (개발·리허설)                  env.msa.before, manifest.json}
                  scripts/msa-backup.py  rehearsal → 일회용 PG 컨테이너 복원·검증 → rehearsal.json
관측              Grafana CloudWatch 규칙: 무료 스토리지·백업 실패 지표 → Pager/Discord
```

AWS Backup은 RDS **자동 백업(aws:rds 7일 보관)**을 원문으로 삼아 복사한다. 자동 백업을 끄거나 보관 기간을 0으로 만들면 AWS Backup 연속 백업(PITR)이 깨진다. 그래서 §2의 "7일"은 그대로 두고, 그 위에 장기 보존을 얹는다.

## 4. 로컬: 실제 백업 (구현됨)

```bash
cd weave-infra
bash scripts/msa-local.sh backup     # 서비스 DB·지식베이스·임베딩 설정 백업
bash scripts/msa-local.sh backups    # 목록 + 리허설 여부
```

산출물(`.msa-backups/<YYYYMMDD-HHMMSS-xxxx>`, 0700/0600, Git 제외)

| 파일 | 내용 |
| --- | --- |
| `database.dump` | `pg_dump -Fc`(압축), `public` 제외(모놀리스 cutover 잔여 스키마), PK/UNIQUE 유지 |
| `vectors.dump` | `pg_dump -Fc -t public.chunk_embedding` (지식 베이스 인덱스 + 프로필 id) |
| `objects/<key>` | **문서 원본**(PDF/xlsx). 최신 dev는 로컬 원본을 MinIO `weave-dev-files`에 저장하므로 함께 백업한다. `s3 cp`로 키 구조 그대로 복사하고 개별 크기·SHA-256을 manifest에 기록 |
| `env.msa.before` | `.env.msa` 원본(비밀값). manifest에는 **키 있는 다이제스트**만 |
| `manifest.json` | 시각, PG 메이저/이미지, `system_identifier`, 테이블 목록, **행 수**, **스키마 지문**(컬럼·인덱스), 벡터 프로필/행 수, **objects 목록(키·크기·SHA-256)**, 파일 SHA-256 |
| `rehearsal.json` | 리허설 결과(스키마·행 수 일치, 쓰기 거부, objects 라이브 일치, 소요시간) |

실행 중인 스택은 멈추지 않는다(`pg_dump`는 MVCC 스냅샷, MinIO 객체는 읽기 전용 `s3 cp`). 백업 파일·객체 해시는 manifest로 변조 감지가 가능하다. MinIO 접근은 `localstack/localstack:3.8` 이미지의 `aws` CLI를 일회용 컨테이너(`--network container:weave-msa-minio`)로 띄워 사용하며, 자격증명은 `.env.msa`의 `MINIO_ROOT_USER/PASSWORD`(없으면 compose 기본값)를 프로세스 안에서만 쓴다.

> 원본 객체가 없으면 지식 베이스 인덱스는 복원할 수 없고 재임베딩(유료·시간)도 불가능하다. 그래서 DB·벡터와 함께 **objects도 매 백업에 포함**된다. 현재 원본이 0개면 objects 항목은 빈 목록이 된다.

## 5. 로컬: 복구 리허설 (구현됨)

```bash
bash scripts/msa-local.sh rehearsal            # 가장 최근 백업
bash scripts/msa-local.sh rehearsal --folder .msa-backups/20261214-153000-abcd
bash scripts/msa-local.sh rehearsal --keep     # 실패 분석 시 임시 컨테이너 유지
```

검증 항목(모두 통과해야 성공)

1. manifest의 파일 해시 = 실제 파일 해시(변조·유실 감지)
2. 라이브와 같은 **PostgreSQL 메이저**의 일회용 컨테이너에 `pg_restore --single-transaction --exit-on-error`
3. **스키마 일치**: 컬럼(타입·nullable)과 인덱스 집합이 라이브와 동일
4. **행 수 일치**: 백업 시점 행 수와 복원본 행 수(백업 이후 라이브에 데이터가 추가됐다면 실패 — 스키마·해시 일치가 핵심이므로 새 백업으로 재실행)
5. **읽기 전용 강제**: `SET default_transaction_read_only=on` 상태에서 쓰기가 거부되어야 함(데모/드릴 복구본은 조회 전용)
6. 벡터 복원본에서 `vector_dims(embedding)` 조회 성공(pgvector 확장·차원 확인)
7. **objects 일치**: 백업된 원본 객체의 키·크기·SHA-256이 manifest와 같고, 라이브 MinIO의 객체 목록과도 일치(백업 이후 추가·삭제된 객체는 drift로 보고)

임시 컨테이너·네트워크·볼륨은 `weave.local.check` 라벨로 만들고 **자동 삭제**한다. 라이브 DB·볼륨은 건드리지 않으며, 실패해도 라이브 상태를 초기화하지 않는다.

> 리허설 결과는 `.msa-backups/<시각>/rehearsal.json`에 남긴다. 실제 운영 리허설 결과(§8)는 이 문서처럼 팀 공유용으로 요약을 남긴다.

## 6. 운영: RDS 자동 스냅샷/PITR 복구 (승인 후 매뉴얼)

```bash
# 0) 사전 확인 (읽기 전용)
aws rds describe-db-instances --region ap-northeast-2 \
  --query 'DBInstances[?DBInstanceIdentifier==`weave-dev-db`].[DBInstanceIdentifier,EngineVersion,BackupRetentionPeriod,LatestRestorableTime]'
aws rds describe-db-snapshots --region ap-northeast-2 --snapshot-type automated \
  --query 'DBSnapshots[].{id:DBSnapshotIdentifier,time:SnapshotCreateTime,size:AllocatedStorage}' --output table

# 1) 시점 복구/스냅샷 복구 → 새 인스턴스(기존 인스턴스는 그대로 둔다)
aws rds restore-db-instance-to-point-in-time \
  --region ap-northeast-2 --source-db-instance-identifier weave-dev-db \
  --target-db-instance-identifier weave-dev-db-dr --restore-time 2026-12-14T15:00:00Z \
  --db-instance-class db.t4g.micro --no-publicly-accessible --no-multi-az

# 2) 보안 그룹을 **복구 전용 SG**로 연결(운영 EKS 노드에서만 접근), 퍼블릭 금지
# 3) 애플리케이션을 붙이기 전에 검증(§7)

# 4) 다시 운영으로 전환할 경우에만: 앱 `DB_*` 시크릿을 DR 인스턴스로 바꾸고 Pod 재시작.
#    원 인스턴스를 지우지 말고 최소 1주 보존 후 승인 하에 삭제.
```

- PITR은 **같은 리전·계정**의 자동 백업에서만 된다. 계정/리전 손실은 AWS Backup 볼트 교차 리전·교차 계정 사본이 유일한 길이다.
- 복구 인스턴스 이름은 반드시 `-dr` 처럼 구분해, 운영과 혼동하지 않는다.
- `DeletionProtection`은 **승인 후** 켠다(역할 권한·운영 방침 확인). 켜면 `delete-db-instance`가 거부된다.

## 7. 운영: 복구 검증 체크리스트 (서비스 전환 전 필수)

| 순서 | 확인 | 방법 |
| --- | --- | --- |
| 1 | 인스턴스 available | `aws rds describe-db-instances` |
| 2 | 서비스 테이블 존재·행 수 | `psql` 로 identity/project/change/billing 테이블 count |
| 3 | 핵심 데이터 표본 | 최근 프로젝트 1개·문서 메타·변경요청 1건 실제 조회 |
| 4 | 지식 베이스 인덱스 | `weave-dev-vector-db-dr`: `SELECT count(*), count(DISTINCT embedding_profile_id) FROM public.chunk_embedding` |
| 5 | 임베딩 신원 일치 | manifest 또는 `chunk_embedding.embedding_profile_id`가 현재 `AI_EMBED_PROVIDER/MODEL`과 같은지 확인 |
| 6 | 문서 원본 접근 | 대표 `object_key` GET(원본 S3/CRR), 다운로드 열기 |
| 7 | AI 검색 응답 | AI `/health` + 샘플 쿼리로 근거 반환(벡터 DB URL만 DR로 바꾼 일회용 Pod) |
| 8 | 읽기 전용 드릴 | 서비스에 붙이기 전에는 조회만. 쓰기 드릴은 **새 스냅샷에서 만든 별도 인스턴스**에서만 |

## 8. 복구 리허설 기록 (1회 이상 수행, 템플릿)

> 아래 표를 복사해 실제 수행 날짜·값을 채운다. 하지 않은 항목은 "미실행"으로 남긴다(성공으로 적지 않는다).

### 8-1. 로컬 리허설 1회차 (실행 완료)

| 항목 | 값 |
| --- | --- |
| 리허설 일시 / 담당 | 2026-12-14 09:57 KST / 로컬 MSA 스크립트(`msa-local.sh rehearsal`) |
| 대상 백업 | `.msa-backups/20261214-095725-b_z42qm0` (DB 49,834B·7테이블·1,186행, 벡터 80,713B·400행) |
| 환경 | 로컬 일회용 컨테이너(서비스 DB `pgvector/pgvector:pg16`, 벡터 `pgvector/pgvector:0.8.7-pg18`) |
| 백업 파일 검증 | manifest SHA-256 일치 |
| DB 복원 소요 시간 | 임시 기동 1.43s + `pg_restore` 0.10s |
| 지식 베이스 복원 소요 시간 | 임시 기동 1.54s + `pg_restore` 0.18s |
| 행 수 일치 | 서비스 DB 1,186/1,186, 벡터 400/400 |
| 스키마 일치 | 컬럼·인덱스 전부 일치(`schema_match: true`, drift 없음) |
| 읽기 전용 강제 | 쓰기 거부 확인(`write_refused: true`, PGOPTIONS read-only) |
| 원본 S3 접근(표본) | 이 로컬 픽스처에는 S3 원본이 없어 **미실행**(운영 리허설에서 확인) |
| 변조 감지 | 덤프 1바이트 변경 시 해시 불일치로 중단 확인 |
| 임시 자원 정리 | `weave-dr-check-*` 컨테이너·`weave.local.check` 네트워크/볼륨 자동 삭제 확인 |
| 발견한 문제·조치 | 첫 실측에서 5건 수정: (1) `system_identifier` 조회를 `pg_control_system()`으로, (2) PG18 덤프를 PG16 사이드카로 열던 문제 → 메이저별 이미지, (3) pg18 데이터 경로 마운트, (4) `-qAt` 정렬 출력·`SET;CREATE` 미적용 → `-qtA`·`PGOPTIONS`, (5) `public` 제외 스키마를 드리프트로 오판 → manifest에 스키마 기록 |
| 결론(RTO 추정, 개선 항목) | 스크립트 복원 경로 정상. 이 수치는 소량 픽스처 기준이므로 **운영 규모 RTO는 운영 리허설(§8-2)에서 측정**해야 한다 |

### 8-2. 로컬 리허설 2회차 — 최신 dev(MinIO 원본 포함) 기준 (실행 완료)

| 항목 | 값 |
| --- | --- |
| 리허설 일시 / 담당 | 2026-12-15 09:12 KST / 로컬 MSA 스크립트(`msa-local.sh rehearsal`) |
| 대상 백업 | `.msa-backups/20261215-091236-q0rw3ojo` (DB 49,834B·7테이블·1,186행, 벡터 80,713B·400행, **원본 객체 2개·27B**) |
| 환경 | 최신 `origin/dev` — PostgreSQL은 일회용 컨테이너, 원본은 MinIO `weave-dev-files` |
| 백업 파일 검증 | manifest SHA-256 일치(덤프·벡터·객체) |
| DB 복원 소요 시간 | 임시 기동 1.39s + `pg_restore` 0.10s |
| 지식 베이스 복원 소요 시간 | 임시 기동 1.48s + `pg_restore` 0.20s |
| 행 수 일치 | 서비스 DB 1,186/1,186, 벡터 400/400 |
| 스키마 일치 | 컬럼·인덱스 전부 일치(`schema_match: true`) |
| 읽기 전용 강제 | 쓰기 거부 확인(`write_refused: true`) |
| 원본 객체 일치 | 2/2, 키·크기·SHA-256 일치, 라이브 MinIO 목록과도 일치(`matches_live: true`, drift 없음) |
| 변조 감지 | 덤프 1바이트 변경·원본 객체 1바이트 변경 모두 해시 불일치로 중단 확인 |
| 발견한 문제·조치 | 최신 dev의 로컬 S3→**MinIO 전환(#132)**으로 원본 PDF/xlsx가 백업 대상에서 빠져 있던 갭을 발견 → `objects/` 백업·개별 해시·리허설 대조 추가 |
| 결론(RTO 추정, 개선 항목) | 최신 dev 기준 DB·벡터·원본 모두 백업/검증 경로 정상 |

### 8-3. 운영 리허설 (미실행 — 승인 후)

| 항목 | 값 |
| --- | --- |
| 리허설 일시 / 담당 | |
| 대상 백업 | snapshot id / PITR 시각 |
| 환경 | 운영 DR 인스턴스(`*-dr`) |
| DB 복원 소요 시간 | |
| 지식 베이스 복원 소요 시간 | |
| 행 수 일치 | |
| 스키마 일치 | |
| 읽기 전용 강제 | |
| 원본 S3 접근(표본) | |
| 발견한 문제·조치 | |
| 결론(RTO 추정, 개선 항목) | |

## 9. 리스크와 후속 작업

| 리스크 | 영향 | 조치 |
| --- | --- | --- |
| S3 버저닝 꺼짐 | 원본 삭제/덮어쓰기 복구 불가 | 버저닝 + 수명 주기(비현재 버전 30일 후 만료) 적용(승인) |
| 단일 리전 | 리전 장애 시 전멸 | S3 CRR + AWS Backup 교차 리전 볼트(승인) |
| `DeletionProtection` 꺼짐 | 실수 삭제 | 켜기(승인), 최종 스냅샷 옵션은 RDS 백업 동작과 함께 검토 |
| 임베딩 프로필 드리프트 | 복구한 벡터가 현재 모델과 다름 | manifest `vector_embedding`·`embedding_profile_id` 대조, 필요 시 재임베딩(`msa-local.sh embed`) |
| 7일 초과 삭제 발견 | 자동 백업만으로는 불가 | 월간 AWS Backup 사본 12개월 보존 |
| 리허설 미실행 | 복구 실패를 장애 때 처음 알게 됨 | 분기 1회, §8 기록 |

## 10. 참고

- 로컬 스크립트: `scripts/msa-backup.py`, 호출부 `scripts/msa-local.sh backup|rehearsal|backups`, 테스트 `scripts/test_msa_backup.py`.
- 운영 문서/매니페스트: `eks/backup/README.md`(설계·승인 절차), `k8s/overlays/dev/ai-agent/config.env`의 `VECTOR_DB_URL`은 복구 시 **DR 인스턴스로 바꿔 일회용으로만** 사용한다.
