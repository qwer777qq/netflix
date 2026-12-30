# 영상 생성 서버

제작자의 소재와 스타일을 입력으로 받는 독립 실행형 서버다. 로그인된 외부 앱 없이 요청을 받고, 워커가 동영상을 만든다. 단일 팀의 비공개 작업 공간 한 개를 기준으로 한다.

```mermaid
flowchart LR
  C[클라이언트] -->|JSON 및 선택한 파일| A[HTTP API]
  A -->|내용 해시별로 한 번 접수| Q[(디스크 대기열)]
  Q --> W[별도 워커]
  W -->|sequence| L[로컬 영상 모델 + 컷 캐시]
  W -->|showhost| E[진행자와 시연 편집]
  W -->|performance| P[UHD 원본 발화 분석과 오디오 보정]
  P --> V
  L --> V[전체 디코딩과 검수]
  E --> V
  V -->|통과한 산출물| A
  A -->|MP4와 해시 검증| C
```

## 빠른 시작

FFmpeg·한국어 글꼴·Python이 들어 있는 기본 컨테이너는 제공한 영상 편집을 실행한다. GPU 생성을 쓰려면 아래 GPU 설정을 추가한다. 먼저 터미널 세션에 무작위 토큰을 설정한다. 토큰과 개인 자료는 Git에 넣지 않는다.

```sh
export NETFLIX_RENDER_TOKEN="$(python -c 'import secrets;print(secrets.token_hex(32))')"
docker build -t local-video-renderer .
docker compose up -d --no-build
docker compose exec -T api python - < tests/server_smoke.py
```

PowerShell에서는 `$env:NETFLIX_RENDER_TOKEN = python -c "import secrets; print(secrets.token_hex(32))"`을 먼저 실행한다. 테스트는 `Get-Content -Raw -Encoding utf8 tests/server_smoke.py | docker compose exec -T api python -`으로 실행한다. 테스트 패턴과 단일 주파수 신호로 업로드, 중복 방지, 작업 처리, 내려받기와 체크섬을 검증한다.

## GPU 생성

4K 크기로 직접 추론하는 실험에는 [native_4k 규격](NATIVE_PERFORMANCE.md)을 사용한다. 같은 문서의 performance는 원음이 있는 4K 영상을 검사하고 발화 시점을 맞춘다. 기본 워커와 GPU 생성 워커에는 발화 검사기가 포함되지 않는다.

[가중치 준비](GENERATION.md)를 따라 LTX-Video를 내려받고, CUDA BF16과 GPU 컨테이너 사용이 가능한 호스트에서 실행한다. 기본 컨테이너 안에 모델 가중치는 없다.

```sh
python video/download_ltx.py weights/ltx
export NETFLIX_LTX_DIR="$PWD/weights/ltx"
docker compose -f compose.yaml -f compose.gpu.yaml up -d --build
python -m video.workflow sequence-init sequence.json
python -m video.render_client sequence sequence.json --out output/movie
```

- `sequence.json`의 style은 전체에, shots[].prompt와 direction은 개별 컷에 적용한다. 카메라 이동, 조명, 색상 유지, 피할 요소는 direction의 camera, lighting, preserve, avoid로 지정한다. direction.mode는 natural, action, dialogue, product, tracking, portrait, locked 중 하나다.
- 각 컷은 24fps에서 25, 49, 73, 97프레임 중 하나다. 최대 32컷이다. first 또는 last에 참조 PNG/JPEG, reference_video에 동작 가이드 MP4/MOV를 쓴다. 참조 영상은 충분한 길이와 목표 비율로 준비한다. 스틸과 영상 가이드는 함께 쓰지 않는다. 이어 찍기는 두 번째 컷부터 continue_previous를 true로 두고 첫 이미지와 동작 가이드를 생략한다.
- 로컬 모델은 무음 영상을 생성한다. 선택한 audio 파일(WAV/M4A)은 완성 길이에 맞춰 50ms 이내로 준비한다. 제공된 음성을 합치는 경로이며 새 목소리나 입 모양을 생성하지 않는다. 말하는 진행자는 [승인된 촬영·립싱크 경로](LOCAL_DIRECTOR.md)로 먼저 준비할 수 있다.
- 이전 결과와 다른 컷의 seed나 문구만 수정해 새 출력 폴더로 보낸다. 입력, 가중치 버전과 이전 컷에 의존하는 캐시를 확인해 변경된 컷만 생성한다. 이어진 컷은 선행 컷의 마지막 프레임을 사용하므로 선행 영상이 바뀌면 다시 생성할 수 있다. 상태 보고서에 cache_hit와 경계 밝기 변화가 남는다.
- quality 기본값 native는 가로 768×432 또는 세로 432×768이다. hd와 uhd는 같은 원본에서 확대하며 qa.json의 native_crop과 upscaled를 확인한다. 원본의 실제 세부 묘사가 늘어나는 것은 아니다. 4K는 10비트 SDR 출력이다.

## 일반 서버와 클라이언트

기본 예제는 겨울 운하를 따라가는 73프레임과 이어지는 수면 반사 49프레임으로 구성된다. 로컬 GPU로 만든 초안의 두 번째 컷에 가로등이 새로 생겨 그 컷의 카메라 지시, 프롬프트와 시드를 조정했다. 첫 컷은 동일한 해시로 남고 두 번째 컷만 다시 생성됐다. 이 수정본을 `sequence-init`에 넣었다. 모델과 장치에 따라 결과가 달라질 수 있다. 경계의 밝기 변화가 작아도 새 물체가 생길 수 있어 형태와 움직임은 따로 본다.

Docker 없이 실행할 때는 Python 3.11, FFmpeg, ffprobe, 한국어 글꼴을 준비하고 `python -m pip install -r video/requirements-server.txt`를 실행한다. API와 워커를 같은 디스크를 보는 별도 프로세스에서 실행한다. 토큰은 API와 클라이언트만 사용한다.

```sh
python -m video.render_service api --root output/server
python -m video.render_service worker --root output/server
```

생성 작업은 두 프로세스 모두에 NETFLIX_ENABLE_LTX=1을 지정한다. 워커에는 NETFLIX_LTX_DIR와 전용 가상환경의 NETFLIX_LTX_PYTHON을 지정한다. 기본 장치는 cuda다. 운영자가 명시적으로 NETFLIX_LTX_DEVICE=cpu를 고르면 느린 CPU 실행도 가능하다. 한 GPU당 워커 한 개를 권장한다. 서버에서 쓸 실행 파일과 모델 위치는 요청 본문으로 받지 않는다.

```sh
python -m video.workflow showhost-init job.json
python -m video.workflow showhost-plan job.json --out output/prompts
# 실제 원테이크·시연·근거·자막으로 job.json을 맞춘 뒤 같은 폴더의 선택한 파일만 전송한다.
python -m video.render_client showhost job.json --url http://127.0.0.1:8090 --out output/cut
# 중간에 접속이 끊겼다면 첫 줄에 출력된 작업 ID로 다시 받는다.
python -m video.render_client resume "$JOB_ID" --out output/resumed
```

[진행자·시연 입력 규격](SHOWHOST.md)에서 대사와 컷 편집을 설명한다. 외부에서 접속할 때는 인증된 HTTPS 주소를 사용한다.

## HTTP 계약과 운영

- 모든 요청에 Authorization 헤더로 Bearer 토큰이 필요하다. 기본 공개 포트는 로컬 127.0.0.1:8090만 바인딩한다. 서버 API와 클라이언트는 같은 팀 단위로 격리해서 운영한다. 다수 고객에게 개방하려면 별도 사용자 인증과 사용자별 저장소·할당량·작업 격리가 필요하다.
- POST /v1/jobs 에 `{"kind":"sequence","job":{...}}` 또는 `{"kind":"showhost","job":{...}}`를 보낸다. 파일이 있으면 multipart의 request에 JSON 문자열과 asset에 첨부파일들을 보낸다. 전체 512MiB, 파일 40개 이내이며 파일 이름에는 문자·숫자·밑줄·하이픈과 확장자만 허용한다. 파일 경로와 원격 URL은 입력하지 않는다. 생성이 꺼진 서버는 409를 돌려준다.
- GET /v1/jobs/{id} 에서 queued, running, awaiting_review, failed를 확인한다. 완료 시 GET /v1/jobs/{id}/files/{name} 으로 artifacts에 표시된 파일을 내려받는다. final.mp4를 SHA-256과 대조한다. 실패 로그와 원본, 모델 경로는 다운로드 대상에서 제외한다.
- 동일 내용 재전송은 기존 작업을 돌려준다. 폴더에 남은 claimed 표시는 강제 종료 후에도 자동 해제하지 않는다. 워커를 중지하고 실제 처리 여부와 로그를 확인한 뒤 멈춘 작업 디렉터리만 별도 보관하고 재접수한다. 자동 게시나 자동 과금은 없다.
- 업로드와 생성 캐시는 보존된다. 운영자가 사용 기간을 정해 정리한다. 승인된 미디어만 처리하고, 서버 앞단에서 HTTPS와 요청량 제한을 설정한다. 기본 워커 컨테이너는 외부 네트워크를 사용하지 않는다. 공개 GitHub Actions에는 개인 자료를 넣지 않는다.
