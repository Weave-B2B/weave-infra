# documents 버킷 CORS

프론트(브라우저)가 백엔드에서 받은 Presigned URL로 S3에 파일을 직접 올린다(PUT).
브라우저는 다른 출처(CloudFront → S3)로 보내는 요청이라 버킷에 CORS가 있어야 한다.

- 대상 버킷: `weave-dev-documents-054554729280-ap-northeast-2-an`
- 허용 출처: dev 프론트(CloudFront), 로컬 Vite(`localhost:5173`)
- 허용 메서드: `PUT`(업로드), `GET`·`HEAD`(다운로드·미리보기)
- 프론트 도메인이 바뀌거나 운영 도메인이 생기면 `AllowedOrigins`에 추가한다

## 적용

`put-bucket-cors`는 기존 규칙을 통째로 바꾼다. 적용 전에 현재 값을 확인한다.

```bash
BUCKET=weave-dev-documents-054554729280-ap-northeast-2-an
aws s3api get-bucket-cors --bucket "$BUCKET"          # 없으면 NoSuchCORSConfiguration
aws s3api put-bucket-cors --bucket "$BUCKET" --cors-configuration file://eks/s3/documents-cors.json
aws s3api get-bucket-cors --bucket "$BUCKET"          # 적용 확인
```

## 확인

브라우저 개발자 도구 Network 탭에서 S3로 가는 `OPTIONS`(preflight)가 200이고
응답에 `Access-Control-Allow-Origin`이 있으면 된다.
