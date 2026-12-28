# 독립 실행 가능한 강의 제작 구조

공개 문서와 오픈소스의 입출력 계약을 분석해 재구현한 제작 계층이다. Higgsfield, Seedance, Muse의 비공개 가중치나 서버를 복제한 프로젝트가 아니다. 계정·사진·목소리·브랜드는 설정으로 주입하고 저장소에 넣지 않는다.

```mermaid
flowchart LR
  A[원고 또는 승인 원음] --> V[voice: 파일 / 승인 TTS]
  P[승인 인물 사진] --> L[local: SadTalker]
  V --> L
  P -. 선택적 API .-> C[Higgsfield / Seedance]
  V -.-> C
  L --> R[움직이는 강사 MP4]
  C -. 검수 후 연결 .-> R
  S[실제 미러링 녹화] --> M[고정 강의 템플릿 합성]
  R --> M
  V --> M
  M --> Q[해시·전체 디코드·길이·음량·자막]
  Q --> H[얼굴·입 모양·말끝 실제 검수]
```

## 기능과 실제 구현 범위

| 기능 | 구현 | 서비스 없이 가능한 범위 |
|---|---|---|
| 사진+음성→말하는 얼굴 | `presenter.py`, SadTalker CLI | 로컬 추론. 별도 Python 환경·모델 필요 |
| 본인 목소리 | 파일/ElevenLabs + F5/Chatterbox 로컬 어댑터 | 파일·ElevenLabs 실실행. 로컬 TTS 두 엔진은 구현/계약검증, 실제 모델 추론·한국어 청취는 미검증 |
| 중앙 미러링+오른쪽 인물 | `lecture.py`의 구간별 `presenter_video` | FFmpeg/Pillow 로컬 처리 |
| 자막·챕터·단일 배속·로고 | 기존 lecture 파이프라인 | 로컬. 입 모양과 음성에 동일 배속 적용 |
| Seedance 참조 생성 | `providers.py`의 공개 계약·제출/조회 | 선택적인 유료 API. 실계정 실행 검증 전 |
| MuseTalk 립싱크 | 아키텍처 분석 | 아직 어댑터·모델 설치 안 됨 |
| LivePortrait 동작 전달 | 아키텍처 분석 | 음성만으로 움직임 생성하는 모델이 아님. 아직 미연결 |
| Muse Video 2 / Meta Muse 앱 | 이름·역할 구분 | 모델 계약/앱 공개 API 미검증. 자동 대체 안 함 |
| 범용 텍스트→영화, 의상·배경 교체, 임의 동작 전달 | 미구현 | 말하는 사진 모델로 이 기능을 구현했다고 표시하지 않음 |

하나의 장면이 완료된 것과 여러 분 강의가 자연스럽게 완성된 것은 다르다. 긴 원고는 의미 단위로 나누고 각 구간마다 음성/사진/실제 화면의 출처와 길이를 고정한다. 입 모양 검수는 해시나 음량 검사로 대체하지 않는다.

전체 숏폼·롱폼·4K 구조는 [STUDIO_ARCHITECTURE](../STUDIO_ARCHITECTURE.md), 음성과 디테일은 [시네마틱 스킬](../cinematic-kit/SKILL.md)에 있다. `local_voice.py`는 별도 설치한 F5TTS의 `infer`와 ChatterboxMultilingualTTS의 `from_local/generate`를 사용한다. 가중치 자동 다운로드와 미확인 공급자 대체는 하지 않는다. F5의 공식 코드 라이선스와 기본 가중치의 비상업 조건은 별도이며 한국어 특화 모델의 지원/허가도 따로 확인한다. Chatterbox 공개 소스의 한국어 지원이 자연스러운 본인 한국어 재현을 증명하지 않는다.

TTS 공개 계약: https://github.com/SWivid/F5-TTS/blob/main/src/f5_tts/api.py · https://github.com/resemble-ai/chatterbox/blob/master/src/chatterbox/mtl_tts.py . 2026-12-28 원문 확인. 내부 가중치 역설계가 아니라 기능·실행 계약 분석이다.

## 공개 구조에서 반영한 설계

- **Higgsfield**: 모델 탐색 → 입력 업로드 → 비동기 작업 접수 → 상태 조회 → 결과 다운로드 구조. 계정 인증과 웹 구독 크레딧을 API 잔액으로 혼동하지 않는다. 제출 전 요청 ID 키를 저장하고 불명확한 응답에서 같은 논리 요청을 새로 만들지 않는다.
- **Seedance**: 이미지·오디오·비디오 참조와 시작/끝 프레임 입력은 역할이 다르다. 현재 코드는 공식 app-templates의 2.5 참조 계약만 제한적으로 매핑한다. 2.6 등 다른 버전을 이름만 바꿔 호출하지 않는다.
- **SadTalker**: 사진 특징/3D 얼굴 계수 → 음성 기반 표정·포즈 계수 → 얼굴 프레임 렌더 → 원본에 합성. 외부 프로세스로 격리하고 작은 배치부터 실행한다. 신체 전체의 임의 동작 생성기로 취급하지 않는다.
- **MuseTalk**: 얼굴 영역 잠재공간에 음성 조건을 넣어 입 모양을 수정하는 구조. 움직임을 제공하는 원본 영상 또는 다른 모션 엔진과 결합하는 역할이며 Meta Muse 앱과 별개다.
- **LivePortrait**: 기준 인물과 구동 영상/동작 표현을 분리한다. 향후 포즈 제어 어댑터 후보이며 새 음성의 정확한 립싱크와 동일 기능이 아니다.

## 로컬 실행

```sh
python -m video.workflow presenter-init output/demo/presenter.json
# consent, image, voice.file, engine.repo, engine.python 설정
python -m video.workflow presenter-check output/demo/presenter.json
python -m video.workflow presenter-run output/demo/presenter.json --out output/demo/avatar
```

기본 `voice.mode=file`은 외부 호출을 하지 않는다. `elevenlabs`로 바꿀 때는 기존 승인 음성의 환경변수 `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`와 정확한 `voice.model`을 지정한다. `expected_name`을 지정하면 실제 기존 음성 이름을 확인한다. 새 음성 복제는 수행하지 않는다. 원격 TTS의 타임아웃은 자동 재청구하지 않고 중단한다.

`avatar/presenter.mp4`는 다음과 같이 해당 강의 구간에 연결한다. 강사 영상의 오디오는 중복 혼합하지 않고 같은 구간의 음성 파일 한 개를 사용한다.

```json
{
  "presenter_video": {"file": "avatar/presenter.mp4", "start": 0},
  "audio": {"mode": "file", "file": "avatar/voice.wav", "start": 0, "end": null}
}
```

실제 반환 음성이 MP3이면 `voice.mp3`를 사용한다. 화면/인물 영상이 짧으면 정지·반복으로 숨기지 않고 실패한다. 변경된 입력은 새 출력 폴더를 사용한다. 기술 검수가 통과해도 `visual_review`, `lip_sync_review`, `direct_listening`은 별도로 남긴다.

### 재현한 로컬 런타임

SadTalker 공식 소스 `ede53c597821f74383b1e5d4d217b1a18d36197d`, Python 3.10, PyTorch 2.5.1 CUDA 12.1. 공식 requirements에서 웹 UI와 사용하지 않는 face_alignment는 제외하고 CLI 의존성만 별도 환경에 설치한다. `numpy==1.23.4`, `numba==0.60.0`, `opencv-python<4.12`, `setuptools<81` 호환 제약을 사용했다. 재현 스크립트는 `setup-local.ps1`에 있다. 모델·가중치·외부 코드는 이 저장소에서 재배포하지 않으며 각각의 라이선스가 유지된다.

## 템플릿 원칙

- 16:9, 실제 세로 미러링은 가운데, 오른쪽 인물은 화면을 가리지 않는다.
- 검정/짙은 남색·노랑·흰색, 짧은 제목과 의미 단위 자막.
- 로고와 브랜드명은 사용자 자산/설정으로 주입한다. 자막은 하단 브랜드 영역을 피한다.
- 생성 장면으로 실제 서비스 UI·성과를 만들지 않는다. 원음·자막·화면·인물은 같은 시간축을 사용한다.
- 무음 확대 사진을 말하는 인물 생성 성공으로 표시하지 않는다.

## 공식 근거와 확인 범위 (2026-12-28)

1. https://docs.higgsfield.ai/docs/llms.txt — 모델별 문서 우선, 프로덕션/프리뷰 구분. Muse Video 링크는 목록 존재만 확인, 세부 문서 접근 실패.
2. https://docs.higgsfield.ai/docs/quickstart.md — Key 인증·동일 idempotency key 재사용·상태 조회.
3. https://github.com/higgsfield-ai/app-templates/tree/2b6343a7f2cbe9f629aeb84e7fd98e7ad32a1af3/generation/catalog — Seedance 2.5 입력 매핑. 공개 계약을 독립 구현했으며 소스 전체를 복사하지 않음.
4. https://github.com/OpenTalker/SadTalker — 사진·음성 기반 얼굴 생성. 실제 체크아웃·설치·추론 결과는 별도 실행 보고서.
5. https://github.com/TMElyralab/MuseTalk — 잠재공간 립싱크, 공개 구현과 문서 검토. 로컬 실행 미검증.
6. https://github.com/KlingAIResearch/LivePortrait — 구동 영상 기반 인물 애니메이션, 문서 검토. 로컬 실행 미검증.

클라우드 인증이 실패해도 다른 계정이나 비공개 endpoint로 우회하지 않는다. 이 프로젝트의 `implemented`와 `live_verified`는 별도 상태다.
