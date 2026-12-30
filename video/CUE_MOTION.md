# 강의 도입과 실제 화면 녹화를 잇는 로컬 편집

승인된 로컬 파일만 사용합니다. 웹 로그인, 생성 요청, 결제, 네트워크 호출은 없습니다. 별도 사이트에서 생성한 영상이 있으면 움직임의 시간 분포를 측정합니다. 직접 그린 도형이 그 속도에 맞춰 움직입니다. 동작의 종류는 작업자가 고릅니다. 임의의 문장으로 사람이나 풍경을 생성하는 범용 모델은 포함하지 않습니다.

## 실행

저장소 루트에서 Python 3.11 이상, FFmpeg와 ffprobe, Pillow와 NumPy가 필요합니다. 자막을 구울 때 FFmpeg의 libass와 자막 언어를 지원하는 글꼴을 설치하세요. 각 명령의 출력은 새 폴더여야 합니다.

```sh
python -m pip install -r video/requirements-server.txt
python -m video.intro_workflow unfold --width 1920 --fps 30 --seconds 5 --out run-designed
python -m video.cue_motion measure --reference export.mp4 --fps 25 --out run-analysis
python -m video.intro_workflow unfold --reference export.mp4 --width 1920 --fps 30 --seconds 5.2 --out run-replay
```

- `unfold`는 중앙 한 장이 커지고 두 장이 순차 회전한 뒤 세 장이 수평으로 정착합니다. 종이 모서리의 깊이를 투영해 뒷면과 그림자를 그립니다.
- `fan`은 문서에서 빈 카드 세 장이 부채꼴로 퍼집니다. `split`은 그림, 문서, 영상 기호로 나뉩니다. `inspect`는 문서 옆에 점검 칸을 엽니다.
- `receipt.json`은 선택한 동작, 설명, 설정, 렌더 상태와 파일 해시를 기록합니다. `insert/diagram.mp4`는 무음입니다. `insert/motion.json`에는 실측 또는 설계 시간표, 색상 검수와 프레임 수가 남습니다. 로컬 실행의 0크레딧은 외부 사이트의 과거 결제 내역을 뜻하지 않습니다.
- 960·1920 너비는 H.264 8비트 4:2:0, 3840은 HEVC Main 10으로 그림을 원래 출력 크기에 배치합니다. 모두 limited-range Rec.709 SDR입니다.

## 시간 측정과 실제 한계

입력은 0.4~30초 단일 장면입니다. 지정 주기로 288×162 RGB를 읽어 인접 화면에서 채널별 최대 차가 18을 넘는 픽셀의 변화량과 중심을 계산합니다. 작은 변화는 제거하고 5개 표본으로 평활화한 누적 변화량을 0~1로 정규화합니다. 활동이 거의 없거나 화면 65%를 넘는 동시 변화가 있으면 자동 적용을 멈춥니다. 인물 움직임과 카메라 이동은 별도로 분리하지 않습니다. 밝기 변화도 시간 분포에 영향을 줍니다.

관찰된 한 가지 제작 흐름에서는 무음 16:9 단일 샷을 5초로 요청했지만 파일은 25fps 130프레임, 즉 5.2초였습니다. 이 예시에서는 첫 4.5초를 30fps 135프레임으로 편집한 뒤 실제 녹화 165프레임을 붙였습니다. 위 5.2초 값은 이 예시에 한정됩니다. 새 작업은 파일의 실제 길이와 사용 구간을 각각 확인하세요. 소재, 자막, 음성, 계정 정보는 저장소에 넣지 않습니다.

## 무음 도입 + 실제 시연 + 승인 음성

```sh
python -m video.cue_cut --intro run-replay/insert/diagram.mp4 --demo screen.mp4 --cut 4.5 --voice opening.wav 0 --voice instruction.wav 5.5 --captions ko.srt --out run-cut
```

`screen.mp4`는 직접 촬영한 시연입니다. 두 입력은 동일한 정수 fps·화면 크기·픽셀 형식의 무음 16:9 H.264 Rec.709 limited 파일이어야 합니다. 예시처럼 5.5초 시연을 쓰면 10초짜리 `cut.mp4`가 생성됩니다. 오프셋은 초 단위이고 실제 편집은 48kHz 표본 기준입니다. 발화가 겹치거나 장면 길이를 넘으면 중지합니다. `cut.json`에 타이밍과 전체 디코드·색상·화면 수 검증 결과를 기록합니다. 음성·자막을 모두 생략해 무음 편집도 가능합니다.

## 이미 음성이 들어간 강의에서 도입만 교체

```sh
python -m video.intro_workflow fan --seconds 6 --fps 30 --width 1920 --body lecture.mp4 --keep-bottom 172 --out run-edit
```

첫 180프레임 위쪽 그림만 교체합니다. 아래 172픽셀의 기존 자막은 유지하고 본문은 이어서 인코딩합니다. `--keep-bottom`은 짝수이며 높이의 1/3 이하여야 합니다. 기본값 0은 전체 화면 교체입니다. 첫 오디오 스트림은 재인코딩 없이 복사합니다. 같은 길이, 프레임 수, 음성 패킷 해시, 색 정보, 전체 디코드를 검사합니다. 입력의 색공간 정보가 없으면 원본 변환 과정을 확인하세요. 확인 없이 HDR 또는 다른 색공간을 SDR로 표시하지 마세요.

휴대폰이 멈춘 화면의 프레임 전송을 생략하는 경우 `video.workflow.screen_time.screen_input(path, start_s, fps)`가 반환하는 FFmpeg 입력 인자와 필터를 함께 사용하세요. 앞 키프레임부터 디코딩하고 기준 시점에 실제로 표시되던 마지막 화면을 유지합니다. 이 단계 이전에 PTS를 0부터 다시 쓰면 닫힌 메뉴가 예상보다 일찍 나타날 수 있습니다. 실제 메뉴·저장 알림은 녹화와 직접 비교하세요.

자동 검사는 시연의 사실성, 발음, 자막의 의미, 입모양까지 판정하지 않습니다. 파일 검수와 직접 시청·청취를 구분합니다.
