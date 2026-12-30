# 넷플릭스 · Netflix

[실제 강사 표정과 손동작을 보존하는 로컬 강의 제작](video/LOCAL_DIRECTOR.md) · 녹화에서 웹캠 한 컷을 추출해 중앙 시연과 함께 사용합니다.

중립형 **숏폼·롱폼 영상 제작 코드와 스킬**. 실제 영상, 움직이는 인물, 승인 음성, 고정 템플릿을 조립하고 4K 10비트 마스터와 검수 기록을 만듭니다. Netflix 공식 서비스와는 관계없는 사용자 프로젝트 이름입니다.

## 바로 보기

- [원래 크기 그대로 4K 상품 시연과 립싱크 검사](video/NATIVE_PERFORMANCE.md) · 실제 발화 구간 비교, 음성 시점 보정, 손과 얼굴 검사, 실험적 UHD 생성

- [영상 생성 서버 시작하기](video/SERVER.md) · 프롬프트·참조 영상·이어 찍기·부분 재생성·비동기 다운로드
- [진행자와 시연 합성](video/SHOWHOST.md) · [메타 뮤즈·피클 제작 스킬](video/showhost-kit/SKILL.md) · 가로/세로·실제 발화·선택형 질문과 답변

- [로컬 립싱크와 피사체 추적](video/LOCAL_DIRECTOR.md) · 25fps 단일 인물 · 원음 보존 · 영상별 시차 비교 · 이동 경로를 반영한 재생성

**문장으로 영상 뽑기** · [GitHub에서 생성](https://github.com/qwer777qq/netflix/actions/workflows/generate-video.yml) · [로컬 설치와 명령어](video/GENERATION.md) · [실제 화면 비교 기록](video/cinematic-kit/references/motion-benchmarks.md)

본인 저장소로 Fork한 뒤 Actions → Generate video → Run workflow에서 공개해도 되는 장면을 영어로 입력합니다. 비율, 시드, 동작, 카메라, 조명을 지정합니다. 완료 후 Artifacts → video에서 MP4와 동작 보고서를 받습니다. 처음에는 quick으로 확인하세요. 공개 실행에 개인 사진·음성·비밀값을 넣지 마세요.

- [전체 아키텍처와 구현 상태](video/STUDIO_ARCHITECTURE.md)
- [시네마틱·고품질 음성 제작 스킬](video/cinematic-kit/SKILL.md)
- [실제 실행 결과와 한계](video/lecture-kit/RUN_EVIDENCE.md)
- [중앙 미러링 롱폼](video/lecture-kit/SKILL.md)
- [모델 공개 구조와 출처](video/lecture-kit/PROVIDER_ARCHITECTURE.md)
- [설정 예제](video/cinematic-kit/examples)
- [32개 영상 프롬프트](VIDEO_PROMPTS.md)

## 시작

Python 3.10+, FFmpeg/FFprobe(libx265, zscale, libass), 한글 폰트가 필요합니다.

```sh
pip install -r video/requirements-lecture.txt
python -m video.workflow --help
python -m video.workflow short-init output/composition.json
# 롱폼은 lecture-init. 실제 원본/음성/자막/로고 경로를 설정합니다.
python -m video.workflow studio-init output/studio.json --format shortform
python -m video.workflow studio-run output/studio.json --out output/attempt-1
python -m video.workflow cinema-init output/master.json
python -m video.workflow cinema-render output/master.json --out output/master-1
python -m unittest discover -s tests -p "test_*.py"
```

사진을 움직이려면 별도 SadTalker 엔진/모델을 설치하고 `presenter-init`, `presenter-check`, `presenter-run`을 사용합니다. [검증된 Windows 설치 스크립트](video/lecture-kit/setup-local.ps1)는 독립 환경을 만듭니다.

음성은 원음 파일, 승인된 기존 ElevenLabs 음성, 선택적 F5-TTS/Chatterbox 로컬 어댑터를 지원합니다. F5/Chatterbox 모델은 포함하지 않으며 별도 설치·지원 언어·라이선스 확인이 필요합니다. API 키는 환경변수로만 전달합니다. 사진·음성·모델 가중치·계정 정보는 저장소에 없습니다.

## 현재 확인된 것

Higgsfield 없이 SadTalker 실제 얼굴 생성과 중앙 미러링 롱폼/세로 숏폼을 실행했습니다. 가로3840×2160, 세로2160×3840 HEVC10비트 SDR 샘플을 출력했습니다. 코드의 PQ/HLG HDR 보존 경로는 합성 테스트 원본으로 검증했습니다. 정지 카드+TTS는 통합 제작 경로에서 거부합니다.

**현재 얼굴 생성은256 프로토타입이며 영화급 완성 판정이 아닙니다.** 1080p합성의 4K 출력은 업스케일입니다. SDR을 HDR로 이름만 바꾸지 않습니다. 다중 로컬 TTS·Wan·HF API는 구현 상태와 실제 모델 실행 검증을 구분합니다. 고품질 자연스러움은 직접 청취·시청을 통과해야 하며 자동 수치만으로 통과시키지 않습니다.

## 출처

사용자 소유 `qwer777qq/muse-pickle-cardnews-studio`의 영상 모듈을 분리·확장했습니다. 공개 문서와 오픈소스의 기능/계약을 분석한 재구현이며 상용 서비스의 비공개 가중치·서버 복제본이 아닙니다. 외부 모델 소스·가중치의 라이선스는 각각 적용됩니다. 자동 게시·음악 추가·계정 생성은 포함하지 않습니다.
