# 직접 생성과 부분 편집

## GitHub에서 공개 프롬프트 실행

1. 이 저장소를 본인 계정으로 Fork한다. 본인 저장소의 Actions에서 Generate video를 열고 Run workflow를 누른다. 원 저장소에 쓰기 권한이 있는 운영자는 바로 실행할 수 있다.
2. 영어로 한 장면을 적는다. 예를 들어 `A tram glides past a station in falling snow.`라고 적고 방향은 tracking, 카메라는 `Low shot beside the rail.`로 시작할 수 있다. 카메라와 광원을 비워도 된다.
3. 빠른 확인은 quick(320×192, 25장), 일반은 standard(512×288, 49장), 상세는 detail(768×448, 73장)이다. portrait는 폭과 높이를 바꾼다. 모두 24fps, 무음, SDR이다. CPU 생성은 수십 분 이상 걸릴 수 있다. 실행 시간 제한은 90분이다. 설치 공간·실행 시간은 본인 계정의 Actions 정책에 따른다.
4. Artifacts의 video를 7일 안에 내려받아 scene.mp4, scene.json, motion.json을 확인한다. 초기 버전에는 motion.json이 없다. 테스트 통과, 모델 생성 성공, 시청 품질 승인을 각각 구별한다.

공개 워크플로는 공개 가능한 텍스트 전용이다. 프롬프트와 실행 자료가 노출될 수 있다. 비밀값과 사적인 미디어는 로컬에 둔다. 이 프로젝트는 모델을 재배포하지 않는다. [LTX-Video 0.9.5](https://huggingface.co/Lightricks/LTX-Video-0.9.5)의 사용 조건을 확인한다.

## 로컬 실행

Python 3.10 또는 3.11 가상환경에서 아래를 실행한다. FFmpeg와 ffprobe가 PATH에 있어야 한다. 모델 파일은 약 25.4 GB이며 설치 공간은 별도다. 전용 환경을 권장한다.

```bash
python -m pip install torch==2.5.1 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r video/requirements-ltx.txt
python video/download_ltx.py weights/ltx
python -m video.workflow scene-init scene.json
```

NVIDIA BF16 환경은 CPU 설치줄 대신 torch의 cu121 빌드를 설치하고 device를 cuda로 둔다. CPU에서는 scene.json의 device를 cpu로 바꾼다. 모델 설치기는 17개 파일을 고정 버전과 대조한다. 중단되면 같은 폴더에 재실행한다. 설치 이후 추론은 로컬 전용이다. scene.json 안의 경로는 그 파일 기준이다. 신뢰하는 본인 설정만 사용한다. python 항목이 외부 실행 파일을 지정할 수 있다.

```bash
python -m video.workflow scene-check scene.json
python -m video.workflow scene-run scene.json --out output/one
python -m video.audition scene.json --takes 2 --out output/two
python -m video.benchmark output/one/scene.mp4 --mode tracking --out output/measure.json
```

- 첫 프레임 first, 끝 프레임 last, 앞 장면의 마지막 프레임 extend를 지정할 수 있다. first와 extend는 함께 쓸 수 없다. reference_video를 쓰면 이 세 값은 비운다. reference_strength는 0.01~0.99다. 영상은 요청 프레임 수를 충족해야 한다. [Diffusers LTX 파이프라인](https://huggingface.co/docs/diffusers/v0.35.1/en/api/pipelines/ltx_video)을 이용한다.
- direction에는 subject, setting, camera, lighting, materials, preserve, avoid와 mode를 넣을 수 있다. action, dialogue, product, tracking, locked, portrait, natural 중 하나를 고른다. preserve는 생성 지시다. 픽셀 단위 보호는 아래 부분 편집에서만 검사한다.
- audition은 로컬에서 1~6개 시드를 순서대로 생성한다. 본인 참조 파일을 `--reference path.mp4`로 추가하면 움직임 면적과 정지 비율 차가 작은 후보부터 검토한다. 참조가 없으면 경고 없는 첫 번째를 제안한다. 전부 경고면 종료코드 2와 revise_motion을 반환한다. 재실행은 같은 폴더에서 기존 성공 파일의 해시를 확인한다. 인물·말투·실제성이 뛰어나다는 뜻은 아니다.
- benchmark에도 `--reference path.mp4`와 `--strict`를 지정할 수 있다. URL 다운로드는 지원하지 않는다. [비교 표본과 판독법](cinematic-kit/references/motion-benchmarks.md)을 따른다.

## 숏폼·롱폼 제작

```bash
python -m video.create --format lecture --device cpu --prompt "A tram passes." --prompt "The tram slows down." --connect --direction video/cinematic-kit/examples/shot-direction.json --out output/lesson --plan-only
python -m video.workflow studio-run output/lesson/studio.json --out output/lesson/result
python -m video.create --format shortform --device cpu --prompt "Snow settles on the rail." --hook "겨울 여행" "출발 전 확인" --out output/short
```

--plan-only를 쓰면 먼저 composition.json의 제목·설명과 각 장면을 고칠 수 있다. --connect는 직전 생성 컷의 마지막 프레임을 이어 쓴다. 강의는 가운데 세로 영상, 숏폼은 세로 화면 안 가로 영상을 기본으로 한다. --size는 생성 장면 긴 변이며 320·512·768·1024·1280을 받는다. 긴 영상은 짧은 컷을 여러 개 편집한다. 장시간 동일 인물이 유지된다는 보장은 없다. 음성은 기본 무음이며 [제작 구조](STUDIO_ARCHITECTURE.md)의 실제 녹음·승인 음성·발표자 단계를 사용한다.

강의용 `python -m video.focus lesson.json --out output/focus`는 중앙의 실제 영상을 자르지 않고 원본 증빙과 시간별 설명을 합성한다. `python -c "from video import focus; from video.workflow.pipeline import save; save('lesson.json',focus.template())"`로 새 설정을 만든 후 video, audio, duration, offset, cues, captions를 수정한다. offset은 영상에만 적용한다. 증빙이 있을 때 evidence를 `{"file":"notice.png","credit":"공식 안내 발췌"}`로 설정하고 첫 설명 전 1.6초 이상 확보한다. 1080p30 SDR 데모이며 오디오가 자동 생성되지 않는다. 시간은 초 단위이며 최종 길이와 자막은 직접 지정한다.

## 원본에서 시간과 위치만 골라 바꾸기

edit.json 예시. 실제 파일 이름과 영역에 맞춰 편집한다.

```json
{
  "source":"original.mp4", "start":1, "end":3,
  "box":[30,40,384,216], "feather":8,
  "prompt":"A warm light flickers behind this window.",
  "direction":{"mode":"locked","preserve":"window frame and surrounding wall"},
  "strength":0.58, "model_dir":"weights/ltx", "device":"cuda"
}
```

```bash
python -m video.edit edit.json --out output/change
python -m video.edit edit.json --patch my-generated.mp4 --out output/insert
```

첫 명령은 지정 구간을 추출하고 원본 영상 조건으로 다시 생성해 합성한다. 두 번째는 이미 있는 영상을 합성한다. box는 짝수 픽셀의 x·y·폭·높이이며 null이면 전체 화면이다. 시간 구간은 시작 포함 끝 제외, 0.4~10초다. 고정 영역만 보호하므로 화면을 가로지르는 사람을 자동 추적하지 않는다. 입력은 회전 없는 8비트 SDR yuv420p다. 편집 후 영역 밖 디코딩 픽셀과 나머지 시간, 오디오 패킷, 길이, 실제 변화 여부를 비교한다. 결과는 무손실 x264 작업 파일이므로 배포용 변환 뒤 재검수가 필요하다.

## GPU 메모리

CUDA 추론은 텍스트 인코더를 한 층씩 처리한다. 여유 메모리가 5500 MiB 미만이거나 전체 메모리 8 GiB 이하에서 참조 이미지·영상을 사용할 때는 영상 모델도 순차적으로 올린다. 모델 전체가 올라가는 방식보다 느릴 수 있다. 첫 시험은 33프레임과 24스텝으로 시작해 실제 성능을 확인한다. CPU 메모리와 GPU 사용량에 따라 실행 시간이 달라진다.

## 선택 연결

[BytePlus Seedance 2.6](https://docs.byteplus.com/en/docs/modelark/seedance-2-6)의 [작업 요청 API](https://docs.byteplus.com/en/docs/modelark/create-video-generation-task-api)를 별도 CLI에 구현했다. 로컬·Actions는 이를 자동 호출하지 않는다. `python -m video.seedance video/cinematic-kit/examples/seedance-direct.json --out output/direct --check`로 전송 없이 검사한다. 사용 가능한 계정과 비용을 확인한 운영자만 ARK_API_KEY를 환경에서 제공하고 --check를 --allow-paid로 바꾼다. 확인이 불분명하면 새 작업을 다시 만들지 말고 공급사에서 기존 작업을 조회한다. 동일 요청과 출력 경로를 유지해야 중복 제출이 방지된다. 유료 실호출 검증은 미완료다.

Muse 2, Kling 4.5, Nano Banana 3의 공개 작품은 연출 참고로 사용했다. 해당 독점 모델이나 가중치를 포함하지 않는다. 승인된 결과 파일은 일반 미디어 또는 첫 프레임으로 사용할 수 있다. 화면 표기와 실제 API 모델 버전 및 설치 가능 여부를 구별한다.
