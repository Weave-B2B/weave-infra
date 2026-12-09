# documents 버킷 CORS

프론트(브라우저)가 백엔드에서 받은 Presigned URL로 S3에 파일을 직접 올린다(PUT).
브라우저는 다른 출처(CloudFront → S3)로 보내는 요청이라 버킷에 CORS가 있어야 한다.

- 대상 버킷: `weave-dev-documents-054554729280-ap-northeast-2-an`
- 허용 출처: 서비스 도메인(`zipercent.cloud`, `www.zipercent.cloud`), 옛 CloudFront 기본 주소(도메인 전환 기간 동안만 유지, 안정화 후 삭제), 로컬 Vite(`localhost:5173`)
- 허용 메서드: `PUT`(업로드), `GET`·`HEAD`(다운로드·미리보기)
- 프론트 도메인이 바뀌거나 운영 도메인이 생기면 `AllowedOrigins`에 추가한다

## 적용

`put-bucket-cors`는 기존 규칙을 통째로 바꾼다. 적용 전에 현재 값을 백업하고, 레포 파일에 없는 규칙이 있으면 먼저 레포 파일에 옮긴다.
이 파일은 Argo CD가 반영하지 않는다. PR이 dev에 머지된 뒤 dev 브랜치 기준으로 직접 적용한다.

```bash
BUCKET=weave-dev-documents-054554729280-ap-northeast-2-an
aws s3api get-bucket-cors --bucket "$BUCKET" > /tmp/documents-cors.backup.json   # 백업. 없으면 NoSuchCORSConfiguration
aws s3api put-bucket-cors --bucket "$BUCKET" --cors-configuration file://eks/s3/documents-cors.json
aws s3api get-bucket-cors --bucket "$BUCKET"          # 적용 확인
```

## 확인

브라우저 개발자 도구 Network 탭에서 S3로 가는 `OPTIONS`(preflight)가 200이고
응답에 `Access-Control-Allow-Origin`이 있으면 된다.

터미널에서는 preflight를 직접 보내 확인할 수 있다 (자격 증명 불필요. 객체가 없는 경로여도 된다).

```bash
curl -s -i -X OPTIONS "https://$BUCKET.s3.ap-northeast-2.amazonaws.com/cors-test" \
  -H "Origin: https://zipercent.cloud" \
  -H "Access-Control-Request-Method: PUT" \
  -H "Access-Control-Request-Headers: content-type" | head -5
# 허용된 출처: 200 + Access-Control-Allow-Origin, 허용되지 않은 출처: 403 CORSResponse
```

브라우저는 preflight 결과를 `MaxAgeSeconds`(1시간) 동안 캐시하므로, 적용 직후 오류가 남아 있으면 시크릿 창에서 확인한다.

## 되돌리기

```bash
aws s3api put-bucket-cors --bucket "$BUCKET" --cors-configuration file:///tmp/documents-cors.backup.json
# 백업 때 NoSuchCORSConfiguration이었다면: aws s3api delete-bucket-cors --bucket "$BUCKET"
```
