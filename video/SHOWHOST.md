# 진행자와 시연을 함께 편집하기

[서버에 보내기](SERVER.md) · [제작 스킬](showhost-kit/SKILL.md) · [로컬 생성 준비](GENERATION.md)

## 공개 동작을 어떻게 옮겼나

[Consolework의 공개 시연](https://aishowhost.consolework.com/)에서 재생 가능한 8편의 구도와 전환을 표본으로 관찰했다. 질문이 미리 준비된 데모였으므로 질문과 복귀 시각을 대본에 기록한다. 원본 미디어, 화면 속 수치와 인물은 배포하지 않는다.

| 공개 데모 | 크기·길이 | 살펴본 시점(초) | 설계에 반영한 부분 |
|---|---|---|---|
| vertical-live | 720×1280 · 272.1초 | 0.3, 5, 15, 34, 85, 153, 219 | 얼굴과 상품을 서로 다른 영역에 유지 |
| latest-demo | 1280×720 · 395.6초 | 1, 8, 26, 57, 105, 171, 251, 341, 390 | 진행자는 옆으로, 상품 설명은 크게 |
| demo | 1280×720 · 140초 | 1, 17, 62, 97 | 손짓 시각과 하단 설명 맞추기 |
| live-qa | 1280×860 · 70.2초 | 1, 20, 47 | 질문과 자료를 나눠 보여주기 |
| hero-b | 1080×1920 · 15초 | 1, 6, 12 | 손과 물건에 여백 확보 |
| short-mug | 720×1280 · 20초 | 0.2, 4, 5~17 매초 | 5초 인물 근접, 8초 두 잔, 12~14초 손잡이, 15초 인물 복귀 |
| short-jam | 720×1280 · 20초 | 1, 8, 10, 12, 15 | 사용 동작, 질문, 확인 요청, 복귀 |
| short-bag | 720×1280 · 20초 | 1, 8, 10, 12, 15 | 색상 비교, 착용, 진행자 복귀 |

[Meta의 Muse 공식 설명](https://about.fb.com/news/2026/12/introducing-muse-image-2-muse-video-2-new-ai-features/amp/)에서 참조 기반 생성, 여러 컷 연결, 이어 찍기, 특정 시점 편집을 참고했다. 여기서는 공개 LTX 모델, 직전 마지막 프레임 조건, 컷별 캐시와 별도 음성 트랙으로 구현한다. [Pickle 개발자 앱 소개](https://play.google.com/store/apps/details?id=com.pickle.client&hl=ko&gl=KR)에서 요청과 실행을 구분하는 방식을 참고했다. 피클 전용 영상 모델의 세부 동작이나 두 앱의 영상 생성 API는 확인하지 못했다. 두 텍스트 파일은 사람이 옮겨 쓸 수 있는 제작 지시다. 어느 앱에도 자동 전송하지 않는다.

## 편집 예제

저장소 루트에서 실행한다. Python, FFmpeg와 ffprobe, 한글 글꼴, `video/requirements-server.txt` 설치가 필요하다.

```sh
python -m video.workflow showhost-init job.json
python -m video.workflow showhost-plan job.json --out output/plan
# 예시 대사를 실제 녹음과 맞추고 host.mp4, handle.mp4 및 필요시 발화 원본 SRT를 준비한다.
python -m video.workflow showhost-render job.json --out output/cut1
```

- format은 portrait 또는 landscape다. quality는 preview, hd, uhd다. UHD는 Rec.709 SDR 10비트 출력이며 원본의 픽셀 수와 확대 여부는 manifest에 남긴다. 진행자 눈·손을 늘리거나 프레임마다 크기를 바꾸지 않는다. 저해상도 카메라는 작은 영역에 배치한다.
- label과 theme의 accent, text, background를 프로젝트별로 바꾼다. host는 음성이 있는 연속 테이크다. start는 원본의 시작 초다. 음성은 시연 중에도 진행되며 인서트 음성은 섞이지 않는다.
- 각 shot의 end와 captions[].end는 완성본 기준 절대 초다. fps로 반올림한다. 마지막 대사의 end는 생략할 수 있다. 한 컷은 최소 0.5초, 최대 24자막이다. heading은 두 줄 이내다.
- view는 host, cutaway, duet 중 하나다. 후자 둘은 insert.file과 insert.start(소재 내부 초)를 지정한다. 선택 사항인 insert.crop은 원본의 짝수 픽셀 [x,y,폭,높이]다. protect는 디자인 좌표(1080×1920 또는 1920×1080)의 보호 사각형 배열이다. 자막이나 제목이 침범하면 실패한다.
- 질문을 넣으려면 question → answer → resume을 붙여 둔다. 답변은 fact로 facts 항목을 선택한다. approved가 true이고 source가 있어야 해당 문장을 쓴다. 출처의 진위는 제작자가 확인한다. 미확인은 담당자 확인 대사로 전환하고 해당 시연은 숨긴다. 실제 상담을 접수하지 않는다. 이때는 대체 문장을 말한 원본의 spoken_srt가 필요하다. 기존 음성을 자동으로 바꾸지 않는다.
- spoken_srt는 선택한 원본 구간의 시작을 0초로 잡은 발화 전사다. 큐 수, 문구와 시각을 한 프레임 오차 이내로 대조한다. 음성 인식 결과로 간주하지 않는다.
- 로컬 전용 선택 기능으로 `python -m video.workflow showhost-product shot.json --subject "A white teacup" --setting "A sunlit cafe" --action "Steam rises above the rim"`을 실행할 수 있다. 신뢰하는 로컬 파일에서 model_dir·python을 설정한 뒤 insert의 file 대신 scene_job에 shot.json을 넣는다. 프로그램은 한 작업당 같은 설정 경로를 한 번 생성하고 AI 연출 표기를 붙인다. 질문·답변에는 원본만 쓴다. 서버에서는 sequence로 생성한 뒤 검수한 영상 파일을 직접 넣고 생성 장면 표기를 유지한다.

기술 검수는 합성 전 화면 움직임, 전체 디코딩, 프레임 수, 오디오 길이와 피크, 원음 대비 시작·가운데·끝 구간의 파형 시차를 점검한다. 거의 정지한 시연이나 무음 구간은 별도 확인이 필요하다. 입 모양과 제품 형태의 자연스러움은 사람이 확인한다. 전체 시청·청취 후에만 기존 `review` 명령으로 파일 해시에 결론을 기록한다.
