# 상품을 들고 말하는 사람을 4K로 유지하기

서버는 촬영 또는 생성된 한 테이크의 발화가 원래 동작에 맞는지 확인한다. 새 대사에 맞게 입을 그려야 하는 경우에는 권한이 있는 소스로 [별도 로컬 립싱크 작업](LOCAL_DIRECTOR.md)을 먼저 진행한다. 아래 검사기는 이미 발화가 있는 결과의 일정한 시간차만 조정한다. 이름이나 브랜드, 상품, 인물, 계정은 고정하지 않는다.

| 요청 | 입력 | 실제 처리 |
|---|---|---|
| `performance` | 소리 포함 3840×2160 또는 2160×3840 | 동일한 프레임과 속도를 유지한다. 발화 시점만 맞추고 자막과 출처를 선택적으로 얹어 Main10 SDR로 출력한다. |
| `sequence`에 `native_4k` | 프롬프트 및 선택적인 UHD 이미지 또는 연속 동작 | 처음부터 3840×2176 또는 2176×3840 픽셀에 해당하는 잠재 격자로 합성한다. 가장자리 8픽셀씩 제거한다. 실험용이다. |
| `sequence`에 기존 `uhd` | 작은 모델 격자 | 기존 확대 납품 방식이다. 직접 UHD 생성이 필요할 때 사용하지 않는다. |

해상도는 입력의 픽셀 수를 나타낸다. 촬영 센서의 세부 묘사나 업로드 전에 일어난 보간은 파일 크기만으로 입증할 수 없다. 10비트 인코딩이 원본보다 많은 촬영 정보를 복원하지는 않는다.

## 설정

[서버 사용법](SERVER.md)에 따라 비공개 작업 공간에서 실행한다. FFmpeg와 ffprobe, 한글 지원 글꼴, `video/requirements-server.txt`가 필요하다. CPU 검사기는 [로컬 설치 안내](LOCAL_DIRECTOR.md)의 MediaPipe 환경과 SyncNet 환경을 사용한다. 모델 및 소스 사용 조건은 운영자가 확인한다. 모델 자동 다운로드나 외부 서비스 호출은 없다.

다음 파일을 읽기 전용으로 준비한다. 평가기 코드와 가중치의 해시는 `video/lip_audit.py`에서 확인한다.

```text
models/
  syncnet/SyncNetModel.py
  syncnet_v2.model
```

서버와 워커를 분리해 실행한다. `NETFLIX_RENDER_TOKEN`은 [서버 설정](SERVER.md)의 방식으로 세션에만 둔다. Docker를 쓸 때 다음 명령은 CPU 평가 워커를 선택한다. GPU 생성용 워커와는 별도 구성이며 다른 작업 공간을 사용한다.

```sh
export NETFLIX_SYNC_ROOT="$PWD/models"
# 8090 is available to a separate GPU API. Omit this line for the default port.
export NETFLIX_RENDER_PORT=8091
docker compose -p performance -f compose.yaml -f compose.performance.yaml up -d --build
```

로컬 가상환경을 쓰면 API 프로세스에 `NETFLIX_ENABLE_PERFORMANCE=1`을 설정한다. 워커에는 `NETFLIX_SYNC_ROOT`, `NETFLIX_FACE_PYTHON`(MediaPipe), `NETFLIX_SYNC_PYTHON`(Torch, SciPy, python_speech_features, OpenCV)을 지정한다. 실행 파일 경로 및 모델 위치는 작업 JSON에 넣지 않는다. 각 명령은 저장소 루트의 별도 셸에서 실행한다.

```sh
python -m video.render_service api --root private-jobs --port 8091
python -m video.render_service worker --root private-jobs
```

## 실사 또는 생성 영상 검사

1. 입이 보이며 손에 물건이 잡힌 구간을 고른다. 전체 촬영본에서 발화가 또렷한 모든 구간을 표시한다. 영상은 정사각 픽셀, 일정한 초당 23~60프레임, 길이 1.68~60초, 영상 1개와 음성 1개 트랙이어야 한다. 최대 요청 크기는 512MiB다. 양 끝에 80ms 이상 조용한 여유를 둔다.
2. 아래 예시의 시간과 자막을 실제 발화에 맞춘다. `visible_speech`는 초 단위로 지정하는 1~6개의 비중첩 구간이며 각각 1.68~10초다. `origin`에는 직접 촬영이면 `camera`, 생성 결과면 `generated`를 쓴다. 입력 파일과 `take.json`은 같은 폴더에 둔다.
3. 두 후보를 비교하고 싶으면 각각 별도 입력 JSON을 준비한다. 비교 도구는 등록한 파일만 읽으며 미디어를 수정하지 않는다.

```json
{
  "origin": "camera",
  "take": "original.mp4",
  "visible_speech": [[0.35, 3.4], [4.1, 7.1]],
  "captions": [
    {"start": 0.35, "end": 3.4, "text": "이 손잡이, 한 손으로 열어 볼게요."},
    {"start": 4.1, "end": 7.1, "text": "엄지로 누르면 여기서 열려요."}
  ]
}
```

```sh
python -m video.compare_takes A/take.json B/take.json --out comparison.json
python -m video.render_client performance A/take.json --out delivery --url http://127.0.0.1:8091
```

- `credit`은 화면 출처, `source`는 파일 메타데이터에 담을 출처다. 자막은 화면과 SRT에 함께 기록된다. 입력 자막이 실제 말과 맞는지는 별도로 듣고 확인한다.
- 검사에는 25fps 사본을 사용한다. 화면 합성은 원본 크기와 원본 프레임을 쓴다. 얼굴 한 명, 입술 움직임, 손 검출, 입 가림, 구간별 SyncNet 신뢰도를 확인한다. 음성 지연이 여러 구간에서 동일하고 최대 80ms일 때만 보정한다. 조절 때문에 말이 잘릴 수 있으면 중단한다.
- 최종본을 다시 검사한다. 지정한 발화 구간에서 40ms 단위 최적 오프셋이 0이어야 한다. 눈·머리 비율, 디테일, 손 검출, 원음 세 지점의 파형과 프레임별 중앙부 변화도 검사한다. 전체 픽셀 보존이나 1ms 정확도를 보장하는 지표는 아니다. 가려진 입과 지정되지 않은 구간은 측정 범위에서 빠진다.
- 자동 검사 통과 후에도 상태는 `awaiting_review`다. 포커스가 얼굴로 넘어가는 시점, 제품의 각인과 버튼 위치, 손가락 접촉, 입이 닫히는 발음과 말끝을 정상 속도로 직접 확인한다. 손 검출은 손가락 수나 제품의 형태까지 판정하지 않는다.

### 말끝 잘림 방지

제품명이 끝에 나오는 촬영본은 싱크가 맞아도 마지막 단어를 잃을 수 있다. 작업에 `"spoken_tail": "한 손으로 열려요"`처럼 실제로 발음한 마지막 몇 단어를 **발화 원어**로 지정한다. 위 예시를 그대로 쓸 경우 마지막 발화는 `여기서 열려요`다. 번역 자막은 쓰지 않는다.

워커에서 `NETFLIX_ASR_PYTHON`은 faster-whisper가 설치된 파이썬, `NETFLIX_ASR_DIR`는 이미 준비된 로컬 CTranslate2 모델 폴더를 가리킨다. 기본 장치는 CPU이며 GPU를 쓸 때는 `NETFLIX_ASR_DEVICE=cuda`를 설정한다. 기본 컨테이너에는 이 선택적 모델과 가상환경이 없다. 로컬 실행 또는 별도의 이미지에서 준비한다.

이 필드를 지정하면 입력과 완성본의 마지막 최대 12초를 독립적으로 전사한다. 대소문자·띄어쓰기·문장 부호를 제외한 끝부분이 일치하지 않거나 모델을 불러올 수 없으면 중단한다. 숫자 표기와 인식 오류가 있을 수 있으므로 실패할 때는 원음과 전사를 대조한다. 이 필드를 생략한 작업은 말끝 인식 여부를 판정하지 않는다.

## 직접 UHD 생성 실험

[GPU 설정](SERVER.md)을 적용한다. 가로는 120×68, 세로는 68×120의 공간 잠재 격자에서 시작한다. VAE가 출력 타일을 CPU 메모리에 모은다. 계산이 실패해도 작은 규격으로 바꾸지 않는다. `first`를 제공할 경우 가로 3840×2160 또는 세로 2160×3840 파일만 허용한다. 입력은 프레임 양쪽에 8픽셀을 채워 맞춘다. 공간 좌표만 조정하며 영상 픽셀을 확대하지 않는다.

```json
{
  "format": "landscape",
  "quality": "native_4k",
  "shots": [
    {"seed": 193, "frames": 9, "first": "camera.png",
     "prompt": "Locked overhead view. Fingers gently lift the action camera from its fitted case."}
  ]
}
```

```sh
python -m video.render_client sequence scene.json --out direct
```

각 컷은 24fps의 9, 17, 25프레임 중 하나로 한정한다. 처음에는 9프레임으로 시작한다. 메모리 요구량은 프레임 수에 따라 크게 달라진다. [LTX 모델 설명](https://huggingface.co/Lightricks/LTX-Video-0.9.5)의 권장 범위를 벗어나는 실험이다. 새 인물이나 손의 정확한 묘사를 보장하지 않는다. 화면의 대비와 윤곽이 너무 적으면 움직임이 검출되어도 보류한다. 컷에 음성 파일만 결합하면 립싱크 검사를 통과한 것으로 표시하지 않는다.

### 손과 제품이 함께 움직이는 경우

첫 장만 지정하면 뒤쪽에서 제품 형태가 달라질 수 있다. 짧은 동작을 참조할 때는 위 예시의 `first`를 빼고 `"reference_video": "grip.mp4"`를 쓴다. 영상은 출력과 같은 방향의 UHD 24fps로 준비한다. 첫 9프레임을 크기 변경 없이 읽고 소리는 사용하지 않는다. 동작 참조 강도는 0.92이고, 참조 토큰에 실제로 변화를 줄 수 있는 구간에서 5단계로 추론한다. 이 방식으로 만든 0.375초는 기존 동작의 변형이다. 긴 대화나 새로운 연기는 별도로 준비한다.

각 컷의 앞 세 프레임과 끝 세 프레임에서 경계 강도와 명암을 비교한다. 두 값이 함께 급락하거나 흐린 프레임이 많으면 해당 컷을 보류하고 작업 기록에 검사 결과를 남긴다. 이 검사는 자연스러운 초점 이동에도 반응할 수 있다. 세부 형태가 유지되는지 확인하려면 같은 시각의 원본과 비교한다.

참조 영상과 생성 영상은 128×128픽셀 영역별 밝기 차이도 검사한다. 전체 선명도를 유지해도 손가락이 두 겹으로 보이는 부분은 이 검사에서 드러날 수 있다. 기본값은 차이가 큰 컷의 출력 중단이다. 시연 원본을 섞을 수 있는 경우에만 컷에 `"restore_reference_frames": true`를 지정한다. 최대 두 프레임을 같은 시점의 전체 원본 프레임으로 교체한다. 최종 인코딩까지 다시 대조하고 `qa.json`의 `restored_source_frames`에 0부터 시작하는 번호를 기록한다.

### 검수한 손동작을 진행자 영상에 넣기

아래 명령은 한 테이크에서 지정한 동작을 추출하고 두 작업의 JSON을 만든다. 클라이언트에 원본 크기만큼의 여유 공간이 필요하다. 24~60fps 영상에서 발화와 겹치지 않는 동작을 선택한다. 예시에서는 GPU API를 8090, 발화 검사 API를 8091에서 실행한다. 두 서버를 별도의 작업 공간으로 구성하고 각각의 토큰을 해당 셸에 설정한다.

```sh
python -m video.prepare_insert take.json --out bundle --start-frame 64 --seed 193 \
    --prompt "A hand gently lifts the camera out of its case." --restore-reference-frames
python -m video.render_client sequence bundle/scene.json --out motion --url http://127.0.0.1:8090
# Inspect motion/final.mp4 and motion/qa.json before combining the shot.
cp motion/final.mp4 bundle/insert.mp4
python -m video.render_client performance bundle/performance.json --out combined --url http://127.0.0.1:8091
```

예시의 원본을 약 29.97fps로 촬영했을 때 `performance.json`에 자동으로 추가되는 항목이다. 수동으로 준비하는 경우에도 실제 표본 추출에 쓰인 프레임 번호를 지정한다.

```json
{
  "motion_insert": {
    "file": "insert.mp4",
    "camera_frames": [64,65,66,67,69,70,71,72,74]
  }
}
```

번호는 0부터 시작한다. 발화 구간과 겹치거나 시간 순서·크기·동작이 맞지 않으면 작업을 중단한다. 원본의 프레임 수, 소리와 발화 구간은 그대로 유지하고 지정한 시점에만 완전한 한 프레임씩 삽입한다. 결과의 `origin`은 바탕 영상의 출처를 뜻하며, 이 삽입을 쓰면 `synthetic`은 항상 참이다. 두 작업의 검수 파일을 함께 보관한다.

## 공개 예시에서 가져온 관찰 기준

[Meta Muse Video 2 공개 영상](https://research.meta.ai/blog/muse-video2-and-image2)의 통화 장면에서 카메라가 움직일 때 손과 전화기가 얼굴 옆에서 함께 유지되는지 관찰했다. [Pickle의 Critter 제작 설명](https://www.pickle.com/how-we-make-critter-act-in-real-time)을 참고해 발화와 얼굴·몸의 동작을 구분하고 검수 절차를 설계했다. 여기서는 발화 중 진행자의 실제 테이크를 보존한다. 두 서비스의 내부 구현이나 모델 가중치를 가져오지 않았다.

직접 시험한 항목은 4K 촬영본의 211프레임 대조, 40ms 지연 보정 후 재검사, 앞뒤로 160ms 어긋난 음성 및 정지 얼굴 거부, 단색으로 무너진 4K 추론 결과와 시간이 지나며 흐려지는 결과의 검출이다. 동작 참조를 쓴 9프레임 중 마지막 손이 겹쳐 보인 사례에서는 1프레임을 원본으로 복원해 다시 검사했다. 같은 프롬프트와 제품으로 외부 모델과 동시 생성한 비교 결과는 없다.
