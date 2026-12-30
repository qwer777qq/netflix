# 넷플릭스 — 숏폼·롱폼 제작 아키텍처

[서버 작업 대기열과 GPU 워커](SERVER.md) · [쇼호스트와 자료 영상 편집](SHOWHOST.md) · [중립형 제작 스킬](showhost-kit/SKILL.md)

[생성·원본 부분 편집·동작 검수 실행법](GENERATION.md) · [공개 결과물 관찰 근거](cinematic-kit/references/motion-benchmarks.md)

공개 생성 서비스의 작업 흐름과 오픈소스 실행 계약을 분석해 만든 중립형 제작 계층이다. Netflix 공식 제품이나 Higgsfield/Seedance 비공개 모델 복제본이 아니다.

```mermaid
flowchart TD
 R[요청·원본·사실 근거] --> P[장면·카메라·광원·원고·템플릿]
 P --> D[장면별 주체·행동·광원·카메라·보존 조건]
 P --> H[승인 인물 영상 또는 사진과 음성으로 만든 presenter]
 H --> T[입술 위치와 음성 시차 측정]
 T --> M[원래 발화 시점 보정 또는 MuseTalk 재생성]
 M --> V[보호 픽셀·음성·시차·쉼 비교와 수동 검수]
 V --> G
 P --> W[움직이는 원본의 피사체 특징점과 매끄러운 카메라 경로]
 W --> L
 D --> L[로컬 LTX / GitHub CPU]
 D --> B[선택 실행 BytePlus Seedance 2.6]
 L --> Q[프레임 변화·광류·정지 구간과 후보 검수]
 L --> K[가이드 대비 매 프레임 관심 영역 대조]
 K --> Q
 B --> Q
 Q --> G[검토할 영상 파일]
 P --> G
 L --> E[원본 구간·영역 합성 후 외부 픽셀과 오디오 비교]
 E --> G
 G --> F[중앙 미러링·실제 증빙·발화별 단계 강조]
 P --> V[음성 파일 / ElevenLabs / F5 / Chatterbox]
 V --> T[사진+음성 → 로컬 SadTalker]
 G --> C[숏폼 또는 중앙 미러링 롱폼 조립]
 T --> C
 C --> M[4K 10비트 SDR 마스터]
 H[별도 색보정된 진짜 HDR 입력] --> HM[PQ/HLG 보존 마스터]
 M --> Q[디코드·시간축·음량·색정보·해시]
 HM --> Q
 Q --> REVIEW[연속 시청·직접 청취·인물·립싱크·디테일 검수]
 REVIEW --> D[납품 / 별도 승인된 게시]
```

## 구현과 검증

| 기능 | 코드 | 실제 범위 |
|---|---|---|
|32개 카테고리·장면 프롬프트|`build.py`, `categories.json`, `prompts`|기존 구현. 프롬프트 문구가 화질 보증은 아님|
|컷 분석|`reverse.py`|로컬 영상 컷·메타데이터. 비공개 모델/프롬프트 복원 아님|
|2D 카메라 모션·키프레임|`motion.py`, `keyframes.py`, `shotplan.py`|사진 변환. 실제 인물 동작 생성과 구분|
|다중 컷·후보·연결|`generate.py`, `longform.py`|파일/Wan 선택. Wan 이번 장치 실추론 미검증|
|HF 비동기 생성|`workflow/providers.py`|공개 Seedance2.5 참조 계약·idempotency·조회. 실계정 호출 미검증|
|사진+음성→움직이는 얼굴|`workflow/presenter.py`|SadTalker 로컬 GPU 실실행. 얼굴 생성256 프로토타입|
|다중 TTS|`presenter.py`, `local_voice.py`, `voice_worker.py`|파일/ElevenLabs 실실행. F5/Chatterbox 어댑터 구현, 모델 실추론·실청 미검증|
|동일 원고 음성 비교|`voice_quality.py`|음량·피크·무음 측정. 자연스러움 자동 우승자 없음|
|숏폼|`workflow/shortform.py`|다중 컷·검정/노랑/흰 훅·로고·자막·비례 템플릿|
|롱폼|`workflow/lecture.py`|중앙 실제 미러링·오른쪽 인물 영상·챕터·PCM 중간음성|
|통합 제작|`workflow/studio.py`|생성 바인딩→합성→선택 마스터링. 정지 카드+TTS 거부|
|4K·색보정|`workflow/cinema.py`|UHD HEVC10비트, SDR중립/대비곡선/LUT, 실제 PQ/HLG입력 보존|
|출고|`media.py`, `pipeline.py`|기술 검사/사람 검수 분리, 입력·출력SHA, 중복 생성 방지|

## 실행

```sh
pip install -r video/requirements-lecture.txt
python -m video.workflow --help
python -m video.workflow presenter-init output/presenter.json
python -m video.workflow presenter-check output/presenter.json
python -m video.workflow presenter-run output/presenter.json --out output/avatar
python -m video.workflow short-init output/composition.json
# 롱폼이면 lecture-init. 실제 자산/자막 타임코드를 설정한다.
python -m video.workflow studio-init output/studio.json --format shortform
python -m video.workflow studio-run output/studio.json --out output/attempt-1
python -m video.workflow cinema-init output/master.json
python -m video.workflow cinema-render output/master.json --out output/master-1
python -m video.workflow voice-audit output/attempt-1/render/final.mp4 --out output/voice-audit.json
```

presenters 배열은 section ID와 job 경로를 연결한다. 빈 captions는 공급자가 실제 문자 타임스탬프를 반환할 때만 채운다. 최대0.15초의 인코딩 경계차는 측정된 음성 끝으로 제한하고 큰 차이는 오류다. 원고 균등 분할로 가짜 시간축을 만들지 않는다.

이미 완료된 음성/아바타는 실패한 합성 때문에 다시 생성하지 않는다. 각 시도는 새 출력 폴더이며 해시가 다른 파일에 기존 검수를 옮기지 않는다. `awaiting_review`는 영화급 보증이나 게시 승인이 아니다.

## 남은 기술 범위

HF/Seedance 비공개 내부·가중치, HF Muse Video2 미검증 스키마, Meta Muse 앱 공개 자동조작 API, MuseTalk/LivePortrait 실행 어댑터는 구현 완료라고 하지 않는다. SadTalker는 전신 연기·정교한 손·장편 인물 일관성 엔진이 아니다.

템플릿 합성은 현재8비트SDR. 10비트SDR마스터 출력은 가능하지만 잃은 명암/디테일 복원은 아니다. 진짜HDR은 별도색관리10비트PQ/HLG입력을 보존하는 경로에서 검증했다. HDR10 mastering-display/CLL 수치는 창작하지 않으며 HDR디스플레이 감상 검수는 미완료다. 256얼굴/1080p합성을 4K로 확대해도 네이티브4K가 아니다.

[제작 스킬](cinematic-kit/SKILL.md) · [실제 실행 기록](lecture-kit/RUN_EVIDENCE.md) · [모델 출처](lecture-kit/PROVIDER_ARCHITECTURE.md)
