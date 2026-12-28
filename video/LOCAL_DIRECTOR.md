# 로컬 립싱크와 피사체 추적

## 실제 강의의 표정과 제스처 유지

본인의 승인된 녹화에서 얼굴과 손, 어깨가 한 화면에 담긴 구간을 선택한다. 아래 설치를 마친 뒤 저장소 루트에서 실행한다. 좌표는 1920×1080 녹화의 오른쪽 아래 480×270 웹캠 예시다. 원본의 124.5초에 나타나는 손짓을 강의의 4.5초에 두려면 구간 전체를 120초부터 가져온다. 손만 따로 잘라 붙이거나 눈 깜빡임을 반복하지 않는다.

```powershell
& $py -m video.live_take media/lecture.mp4 --crop 1440 810 480 270 --duration 12 --gesture-at 124.5 --cue-at 4.5 --measure-python $face --consent --out output/take01
```

- 원음이 기본이다. 손짓 기준이 없으면 두 시간 대신 `--start 120`을 쓴다. 1.6~30초, 25fps 정수 프레임 길이로 준비한다.
- 새 대사에는 같은 길이의 음성과 아래의 MuseTalk·SyncNet 파일을 지정한다. 추가 옵션은 `--audio media/voice.wav --weights weights/musetalk --module engines/syncnet/SyncNetModel.py --syncnet weights/syncnet_v2.model`이다. 입 주변만 다시 합성한다. 손이 입술을 가릴 가능성이 감지되거나 지정한 시점에 손을 찾지 못하면 더빙을 중단한다. 검출에는 누락과 오탐이 가능하다.
- 기존 강의 레시피에 `"performances":[{"section":"intro","receipt":"output/take01/take.json"}]`을 넣는다. 해당 절의 audio.mode는 none, presenter_video는 null, 전체 배속은 1로 둔다. 중앙 시연은 원래 소스를 유지하고 강사 칸과 음성만 이 파일에서 읽는다. 원본과 생성 결과는 검토용이며 자동 승인이 아니다.

[Higgsfield Lipsync Studio](https://higgsfield.ai/lipsync-studio)의 공개 입력 흐름을 참고했다. 사진으로 말하는 장면 만들기, 기존 영상과 발화 맞추기, 별도 음성 넣기를 나누고, [공식 설명](https://higgsfield.ai/creator-hub/help-center/ai-models/how-do-i-use-lipsync-voiceover-and-aspect-ratios)에 나온 모델 선택 단계를 로컬 후보 비교로 구현했다. 이 경로에는 Higgsfield 연결이나 계정이 필요 없다. Meta Muse Video 2와 Tencent Music의 MuseTalk 1.5는 서로 다른 모델이다.

## 무엇부터 실행할까

- 사진과 발화가 있으면 기존 [presenter-run](STUDIO_ARCHITECTURE.md)으로 짧은 진행자 클립을 만든다. 원고만 있으면 먼저 승인된 음성을 만든다. 아래 명령은 목소리를 다시 복제하지 않는다.
- 이미 말하는 영상이 있으면 아래 자동 비교에서 원래 입모양을 유지하고 발화 시점만 맞추는 경로부터 시험한다. 이 경로는 MuseTalk 가중치가 필요 없다.
- 다른 대사로 더빙할 때만 새 음성을 지정한다. 모델이 입을 다시 그려야 하므로 기존 대사를 단순히 이동하는 후보가 제외된다.
- 움직이는 물체를 따라갈 때는 이 문서 마지막의 `video.follow`를 사용한다.

### 입력과 보관

본인 또는 동의를 받은 자료에만 `--consent`를 사용한다. 한 컷에 가려지지 않은 인물 한 명, 얼굴 폭 90px 초과, 입 너비 20px 초과, 최대 변 2160px, 짝수 해상도, 시작 시각 0, 고정 25fps가 필요하다. 자동 비교는 1.6~30초, 단독 합성은 0.4~30초다. 강의는 말이 끝나는 지점에서 나눈다. 장면 전환·가림·여러 사람·빠른 회전은 별도 검수가 필요하다. 원음과 영상 길이가 다르면 먼저 맞춘다. 과도한 차이는 거부한다.

모든 출력은 새 폴더로 지정한다. 원본, 인물 위치 기록, 시차 측정 파일, 모델 가중치는 기기 안에만 둔다. 공개 GitHub Actions에 개인 파일이나 인증값을 넣지 않는다. 초벌 합성의 무손실 RGB 마스터는 파일이 크다.

## 설치

저장소 루트에서 Python 3.10/3.11, Git, FFmpeg, ffprobe를 사용한다. 아래는 Windows PowerShell 예다. Linux에서는 Scripts/python.exe 대신 bin/python을 쓴다. 추론 환경과 얼굴 검출 환경을 분리한다. 첫 설치 때만 공개 자료를 내려받는다.

```powershell
py -3.11 -m venv .venv-video
py -3.11 -m venv .venv-face
$py = ".venv-video/Scripts/python.exe"
$face = ".venv-face/Scripts/python.exe"
& $py -m pip install torch==2.5.1 --index-url https://download.pytorch.org/whl/cu121
& $py -m pip install -r video/requirements-ltx.txt scipy==1.15.3 python_speech_features==0.6
& $face -m pip install mediapipe==0.10.21 opencv-contrib-python==4.11.0.86 numpy==1.26.4
git clone https://github.com/joonson/syncnet_python.git engines/syncnet
git -C engines/syncnet checkout 907c0b579c2e2d83f0eae1b2ac9e720cde4e5623
New-Item -ItemType Directory -Force weights | Out-Null
curl.exe -fL https://www.robots.ox.ac.uk/~vgg/software/lipsync/data/syncnet_v2.model -o weights/syncnet_v2.model
```

CPU 환경은 Torch 설치 줄에서 cu121을 cpu로 바꾼다. GPU 버전으로 실제 시험했고 CPU 속도는 보장하지 않는다. 검사기는 지정 버전 SyncNetModel.py의 LF 정규화 해시와 모델 SHA-256을 확인한다. 다르면 실행을 중단한다.

## 원음과 입모양 맞추기

```powershell
$check = @("--module","engines/syncnet/SyncNetModel.py","--syncnet","weights/syncnet_v2.model","--measure-python",$face,"--consent")
& $py -m video.lip_auto media/speaker.mp4 @check --out output/first
```

1. MediaPipe에서 얼굴과 입술을 찾고 근처 프레임의 얼굴 범위를 부드럽게 연결한다.
2. 별도 SyncNet으로 입 영상 5장과 16kHz 음성에서 뽑은 특징을 비교한다. 각 지연 후보는 동일한 유효 구간을 사용한다. 가장 가까운 음성 시점이 영상보다 한 프레임 뒤라면 영상의 입 부분을 한 프레임 늦춘다. 시간 이동은 최대 4프레임으로 제한된다.
3. 긴 휴지기에는 같은 컷에서 입을 다문 유사 자세를 찾고 경계를 섞는다. 5프레임 미만의 짧은 자음 구간에는 이 조작을 하지 않는다. 입을 다문 표본이 없으면 자동 시점 보정은 휴지기 대체를 생략한다.
4. 무손실 master.mp4에서 매 프레임 입 주위 보호 사각형 **밖**의 RGB 값을 검사한다. 재생용 synced.mp4는 H.264 4:2:0이므로 RGB 일치 검사는 마스터에만 적용한다. 원래 AAC 음성은 패킷 데이터를 대조하고 나머지 코덱은 AAC 변환을 기록한다.
5. selection.json의 recommendation은 시청할 후보의 상대 경로다. 원음 비교에서는 0시차 거리 감소, 추정 오프셋, 신뢰도 차이, 쉼, 정지 입과 보호 영역을 검사한다. 후보가 없으면 종료코드 2다. 영상이 자동 승인되거나 게시되지 않는다.

분석은 ±12프레임 범위에서 같은 시간창의 특징 거리 평균을 계산한다. 25fps에서 한 칸은 40ms다. `ms=0`은 가장 가까운 칸이 0이라는 의미다. 모든 음소의 일치, 자연스러운 호흡, 인물 동일성을 증명하지 않는다. 낮은 신뢰도나 거의 무음인 원본은 자동 보정에 부적합하다. 치아, 입술과 턱 경계, ㅂ·ㅍ·ㅁ 및 문장 사이를 확인한다.

## 선택 사항 — 입모양 재생성

[공식 MuseTalk 사용 FAQ](https://github.com/TMElyralab/MuseTalk#commercial-use-faq)는 가중치의 상업적 사용에 HDTF 측 확인을 안내한다. 상업용 자동 실행은 기본값이 아니다. 코드 라이선스와 각 가중치의 조건을 따로 확인한다. 가중치는 저장소에 포함하지 않는다.

```powershell
& $py -m video.download_musetalk weights/musetalk
& $py -m video.lip_auto media/speaker.mp4 @check --weights weights/musetalk --out output/both
& $py -m video.lip_auto media/speaker.mp4 @check --weights weights/musetalk --audio media/new.wav --out output/dub
```

[Whisper tiny](https://huggingface.co/openai/whisper-tiny)로 50Hz 발화 특징을 추출한다. [VAE](https://huggingface.co/stabilityai/sd-vae-ft-mse)로 인물과 아래쪽을 가린 얼굴을 각각 인코딩한다. [MuseTalk 1.5](https://huggingface.co/TMElyralab/MuseTalk)에서 256×256 얼굴 영역을 예측한 뒤 원본 영상의 입 주변만 부드럽게 합성한다. 7개 설치 파일은 고정 리비전과 파일 검증값을 사용하며 가중치를 다시 검증한다. 발화가 같은 영상은 `--rest neutral`과 `--model-shift 1`을 별도로 실험할 수 있다. 양수는 다음 프레임의 음성 특징을 먼저 가져온다. 직접 합성은 `python -m video.lipsync --help`에서 확인한다.

[SyncNet 원본](https://github.com/joonson/syncnet_python)과 [MuseTalk 구현](https://github.com/TMElyralab/MuseTalk/tree/69963839c0cdb66f63a6530c98a329dc3015138b)을 참고했다. 외부 모듈과 모델은 각 프로젝트의 사용 조건을 적용한다. 외부 모델별 점수와 직접 비교하는 공식 벤치마크가 아니다.

## 움직이는 피사체와 카메라

[기본 설치와 생성](GENERATION.md)에서 LTX를 준비한다. 움직이는 원본 영상의 첫 프레임에서 따라갈 특징이 뚜렷한 부분을 x, y, 폭, 높이로 지정한다. 예시는 512×288, 24fps, 49프레임 전차 장면이다. scene.json에는 원본과 동일한 크기, 정수 fps, 프레임 수, 모델 위치, 원하는 연출을 입력하고 first, last, extend, reference_video는 비운다.

```powershell
& $py -m video.follow scene.json media/tram.mp4 --rect 231 108 88 88 --crop 0.72 --push 0.06 --strength 0.62 --out output/follow
```

- 길이 11초 이내의 한 컷을 사용한다. 정지 소스, 특징점 부족, 갑작스러운 이동, 선택 영역 손실은 거부한다.
- 양방향 광류로 처음 선택한 점의 움직임을 추적하고 이상치를 제외한다. 화면 가장자리에서 자르지 않도록 가상 카메라 범위를 제한한다. crop은 한 변에 남길 비율, push는 전체 촬영 중 추가로 좁히는 비율이다. 이 디지털 팬은 실제 3D 카메라 이동과 다르다.
- 무음 guide.mp4를 LTX 입력으로 넣어 render/scene.mp4를 다시 생성한다. 원래 음성이 필요한 경우 편집 프로젝트에서 보존한 원음을 사용한다.
- review.json에는 전체 프레임의 관심 영역 색 차이, 정규화 상관도, 위치 오차와 카메라 이동 경고를 기록한다. 위치 오차는 해당 영역 대각선 대비 비율이다. 상관도 0.65 미만, 오차 0.14 초과, 정규화 색 차이 0.15 초과 또는 카메라 경고가 있으면 종료코드 2다. 이 값은 초기 검토 기준이며 다른 물체와의 구분을 보장하지 않는다.

## 로컬 시험 결과

기존 5.04초 한국어 인사 126프레임에서 자동 비교가 원 발화 한 프레임 지연 후보를 추천했다. 97개 공통 시간창의 추정 시차가 +40ms에서 0ms로, 영점 거리가 9.499에서 8.069로 바뀌었다. MuseTalk 재생성 후보도 시차는 0ms였으나 거리가 11.130으로 더 컸다. 더빙 일반화는 검증하지 않았다. 49프레임 전차는 관심 영역 최저 상관도 0.9054, 최대 위치 오차 0.0103이었다. 짧은 SDR 시험이며 상용 모델 대비 우위나 4K HDR 결과를 뜻하지 않는다. GitHub CI는 작은 합성 입력과 계약을 검증하고 대용량 GPU 추론은 로컬에서 별도로 수행한다.

## 4K 강의 및 세로 영상 합성

새 `studio-init` 파일은 `"quality": "cinematic_4k"`로 생성한다. 기존 레시피에는 이 필드를 추가하면 된다. `performances`를 쓰는 강의는 25fps로 만든 카메라 클립의 프레임을 그대로 배치하기 위해 25fps UHD로 합성한다. 그 외의 기존 레시피는 생략 시 원래 크기를 유지한다.

- 가로 3840×2160, 세로 2160×3840으로 글자와 로고를 배치한다. FFmpeg에 libass, 10비트 libx265 및 10비트 overlay 지원이 필요하다. HEVC Main10, Rec.709 SDR이다. HDR 입력은 별도 색관리 후 사용한다.
- 중앙 시연과 강사 영상은 별도로 스케일한다. 강사 레이어에만 완만한 명도 곡선을 적용한다. 오른쪽 아래 강사 화면은 원본보다 확대하지 않는다. 실측값이 있는 촬영분은 컷별 머리 너비 중앙값을 기준으로 가장 작은 유효 크기에 맞춘다. 소스가 작으면 강사 영역이 줄어든다. 원본보다 더 많은 피부나 손가락 디테일을 복원하지 않는다.
- `render/manifest.json`의 `layers`에서 원본 유효 크기와 확대율, 색 정보 누락 여부를 확인한다. `uhd`는 출력 스트림 정보다. 원본에 색 태그가 없으면 SDR 가정이 맞는지 확인한다.
- 로컬 더빙은 SyncNet 특징을 한 번 추출해 최대 3초 창을 1초 간격으로 분석한다. 마지막 구간도 포함한다. 신뢰 지표가 1 이상이고 시차가 40ms를 넘는 창은 자동 추천을 막는다. 낮은 신뢰도 창은 `uncertain_intervals`에 남겨 직접 확인한다. 이 수치는 제작 규칙이며 지각 품질의 보증치가 아니다.
- `video.lip_auto --refine-offset`은 전체 시차가 1~3프레임이고 보정치가 모델 허용 범위이면 원본에서 후보를 한 번 더 만든다. `video.live_take`의 더빙 경로에서 기본 적용한다. 입 가장자리 색 차이만 시간축으로 완화하고 얼굴과 손의 동작을 다른 프레임으로 덮지 않는다.

## 얼굴과 손이 자연스러운 강사 화면

| 공개 기능에서 참고한 점 | 이 저장소의 로컬 처리 |
|---|---|
| [Lipsync Studio](https://higgsfield.ai/lipsync-studio)의 얼굴 영상과 대사 입력 | MuseTalk가 예측한 얼굴 중 입술 외곽 20점과 발음 여유 영역만 사용한다. 코 아래와 턱에 경계를 두고, 무손실 RGB 마스터의 보호 영역을 원본과 픽셀 해시로 비교한다. |
| [Kling Motion Control](https://higgsfield.ai/creator-hub/help-center/ai-models/how-do-i-use-kling)의 연속된 동작과 손이 보이는 구도 | 강사 본인이 나온 연속 카메라 영상을 사용한다. 손이나 눈을 따로 옮기지 않는다. 입을 가리면 더빙을 보류한다. 연속 촬영분을 다른 사람에게 옮기는 모델은 포함하지 않는다. |
| [Video Upscaler](https://higgsfield.ai/ai-video-upscaler)의 인물 디테일과 출력 해상도 구분 | 얼굴과 중앙 미러링을 별도 레이어로 유지한다. 측정한 강사 레이어는 원래 픽셀보다 확대하지 않고, 컷별 크기를 맞춘다. 눈 주변의 선명도를 같은 크기에서 비교한다. 초해상도 모델이나 가상의 디테일은 사용하지 않는다. |

실제 강의는 위의 `performances` 경로를 우선한다. 사진을 사용할 때는 새 `presenter-init`의 얼굴 크기 512와 해당 SadTalker 체크포인트가 필요하다. UHD `studio-run`의 `presenters`는 실행 전에 MediaPipe Face Mesh 환경을 확인한다. 격리 환경을 사용하는 경우 PowerShell에서 `$env:NETFLIX_FACE_PYTHON = $face`로 지정한다. 설정이 없으면 현재 Python 환경을 확인한다. 256 설정을 512로 임의 변경하거나 가중치를 자동 설치하지 않는다.

- `performance.json`과 `take.json`에서 눈 양쪽 폭과 간격, 얼굴 높이와 너비, 선명도 저하 구간을 본다. 머리 크기의 대용값은 양쪽 광대 사이 거리다. 머리카락 경계 전체의 실측값이 아니다.
- 사진 기반 `generation/<section>/portrait.json`에는 사진 대비 눈과 얼굴 비율 변화, 컷 안에서의 크기 급변, 선명도 비율을 기록한다. 눈을 자연스럽게 감을 수 있도록 눈꺼풀의 세로 간격은 크기 판정에 쓰지 않는다. 과도한 회전이나 조명 변화도 검출될 수 있다.
- `dub/selection.json`에서 실제 영상과 더빙 후보의 같은 프레임을 대조한다. `render/manifest.json`의 `matched_presenter_boxes`는 컷별 합성 좌표다. 한 컷 안에서 크기를 계속 재조정하지 않는다. 최종 HEVC 압축본은 RGB 중간본과 별도로 검수해야 한다.
- 이미 합쳐진 영상이나 임의로 만든 `presenter_video`에는 인물 분리와 원본 대조가 자동 적용되지 않는다. 기존 합성본을 다시 확대하지 말고 승인된 원본 카메라에서 시작한다.

공개 입력·출력과 사용 지침을 참고한 독립 구현이다. 임계값은 경험적이며 실제 영상으로 조정이 필요하다. 전체 얼굴과 손의 품질을 수치만으로 승인하지 않는다.