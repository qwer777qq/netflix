"""python -m video.workflow --help"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import pipeline, spec


# @effect
def main(argv=None):
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="중립형 숏폼·롱폼: 준비 → 선택적 음성·인물 생성 → 실제 자산 조립 → 검수. 자동 게시 없음.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("sequence-init", help="여러 장면과 이어 찍기 예제").add_argument("job", type=Path)
    seq = sub.add_parser("sequence-render", help="로컬 생성, 이어 찍기와 부분 수정")
    seq.add_argument("job", type=Path)
    seq.add_argument("--out", type=Path, required=True)
    seq.add_argument("--cache", type=Path, required=True)
    sub.add_parser("showhost-init", help="진행자·시연·질문 구성 예제").add_argument("job", type=Path)
    product = sub.add_parser("showhost-product", help="로컬 상품 연출용 LTX 설정")
    product.add_argument("job", type=Path)
    for field in ("subject", "setting", "action"):
        product.add_argument("--"+field, required=True)
    product.add_argument("--landscape", action="store_true")
    for command in ("showhost-plan", "showhost-render"):
        sh = sub.add_parser(command, help="뮤즈·피클 연출안 또는 실제 미디어 합성")
        sh.add_argument("job", type=Path)
        sh.add_argument("--out", type=Path, required=True)
    for action in ("scene-init", "scene-check", "scene-run"):
        scene = sub.add_parser(action, help="Offline LTX text/image to video")
        scene.add_argument("job", type=Path)
        if action == "scene-run":
            scene.add_argument("--out", type=Path, required=True)
    init = sub.add_parser("init", help="중립형 작업 JSON 생성")
    init.add_argument("job", type=Path)
    init.add_argument("--mode", choices=["motion_edit", "source_clip"], default="motion_edit")
    init.add_argument("--category", type=int, default=11)
    prepare = sub.add_parser("prepare", help="원본 클립·첫 프레임·생성 요청문 준비; 생성 제출 없음")
    prepare.add_argument("job", type=Path)
    prepare.add_argument("--out", type=Path, required=True)
    register = sub.add_parser("register", help="실제 생성 완료 파일과 작업 ID·비용을 등록")
    register.add_argument("job", type=Path)
    register.add_argument("clip", type=Path)
    register.add_argument("--out", type=Path, required=True)
    for key in ("provider", "model", "job-id"):
        register.add_argument("--" + key, required=True)
    register.add_argument("--credits", type=float, help="확인한 실제 사용량, 모르면 생략(null)")
    finish = sub.add_parser("finish", help="배속·원음 정렬·MP4·표지·기술 검수")
    finish.add_argument("job", type=Path)
    finish.add_argument("--result", type=Path)
    finish.add_argument("--out", type=Path, required=True)
    review = sub.add_parser("review", help="실제 시청·청취 결과를 최종 파일 해시에 연결")
    review.add_argument("folder", type=Path)
    review.add_argument("--reviewer", required=True)
    review.add_argument("--visual", choices=["pass", "fail"], required=True)
    review.add_argument("--audio", choices=["pass", "fail", "not_applicable"], required=True)
    review.add_argument("--notes", required=True)
    lecture_init = sub.add_parser("lecture-init", help="16:9 롱폼 강의·중앙 미러링 설정 생성")
    lecture_init.add_argument("job", type=Path)
    sub.add_parser("lecture-color-check", help="일반 강의 H.264 4:2:0 BT.709 SDR 검사").add_argument("file", type=Path)
    for command in ("lecture-prepare", "lecture-render"):
        lp = sub.add_parser(command, help="롱폼 요청서 준비" if command.endswith("prepare") else "실제 강의 자산으로 조립·검수")
        lp.add_argument("job", type=Path)
        lp.add_argument("--out", type=Path, required=True)
    sub.add_parser("presenter-init", help="독립 음성·말하는 사진 생성 설정").add_argument("job", type=Path)
    sub.add_parser("short-init", help="검정·노랑·흰색 다중 컷 숏폼 설정").add_argument("job", type=Path)
    sub.add_parser("cinema-init", help="4K 10비트 마스터링 설정").add_argument("job",type=Path)
    cm=sub.add_parser("cinema-render", help="명시적 SDR/HDR 마스터링; SDR을 HDR로 표시하지 않음")
    cm.add_argument("job",type=Path);cm.add_argument("--out",type=Path,required=True)
    va=sub.add_parser("voice-audit",help="음량·피크·무음 측정; 자연스러움은 직접 청취로 판단")
    va.add_argument("file",type=Path);va.add_argument("--out",type=Path,required=True)
    vb=sub.add_parser("voice-audition",help="동일 원고로 명시한 음성 엔진 비교; 자동 우승자 없음")
    vb.add_argument("job",type=Path);vb.add_argument("--out",type=Path,required=True)
    sr=sub.add_parser("short-render", help="숏폼 고정 템플릿·자막·음성·검수")
    sr.add_argument("job", type=Path);sr.add_argument("--out",type=Path,required=True)
    si=sub.add_parser("studio-init",help="생성부터 합성까지 연결하는 제작 레시피")
    si.add_argument("job",type=Path);si.add_argument("--format",choices=["lecture","shortform"],default="lecture")
    ss=sub.add_parser("studio-run",help="로컬 생성 단계와 숏폼/롱폼 합성을 순서대로 실행")
    ss.add_argument("job",type=Path);ss.add_argument("--out",type=Path,required=True)
    sub.add_parser("presenter-check", help="로컬 모델·음성 연결 사전 검사").add_argument("job", type=Path)
    for command in ("presenter-voice", "presenter-run"):
        sp = sub.add_parser(command, help="음성만 생성" if command.endswith("voice") else "사진과 음성으로 로컬 말하는 인물 생성")
        sp.add_argument("job", type=Path)
        sp.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    try:
        if a.command.startswith("sequence-"):
            from . import sequence
            if a.command == "sequence-init":
                a.job.parent.mkdir(parents=True, exist_ok=True)
                with a.job.open("x", encoding="utf8") as f:
                    json.dump(sequence.example(), f, ensure_ascii=False, indent=2)
                result = a.job
            else:
                result = sequence.render(a.job, a.out, a.cache)
        elif a.command.startswith("showhost-"):
            from . import showhost, showhost_prompts
            if a.command in ("showhost-init", "showhost-product"):
                job = (showhost.template() if a.command == "showhost-init"
                       else showhost_prompts.product_scene(a.subject, a.setting, a.action, not a.landscape))
                a.job.parent.mkdir(parents=True, exist_ok=True)
                with a.job.open("x", encoding="utf8") as f:
                    json.dump(job, f, ensure_ascii=False, indent=2)
                result = a.job
            elif a.command == "showhost-plan":
                result = showhost.plan(a.job, a.out)
            else:
                from . import showhost_render
                result = showhost_render.render(a.job, a.out)
        elif a.command.startswith("scene-"):
            from . import local_video
            if a.command == "scene-init":
                a.job.parent.mkdir(parents=True, exist_ok=True)
                with a.job.open("x", encoding="utf8") as f:
                    json.dump(local_video.template(), f, ensure_ascii=False, indent=2)
                result = a.job
            elif a.command == "scene-check":
                result = json.dumps(local_video.check(local_video.prepare(a.job), deep=True))
            else:
                result = local_video.run(a.job, a.out)
        elif a.command in ("voice-audit","voice-audition"):
            from . import voice_quality
            if a.command=="voice-audit":
                if a.out.exists():raise FileExistsError("Use a new audit output")
                pipeline.save(a.out,voice_quality.audit(a.file));result=a.out
            else:result=voice_quality.audition(a.job,a.out)
        elif a.command.startswith("cinema-"):
            from . import cinema
            if a.command=="cinema-init":
                a.job.parent.mkdir(parents=True,exist_ok=True)
                with a.job.open("x",encoding="utf8") as f:json.dump(cinema.template(),f,ensure_ascii=False,indent=2)
                result=a.job
            else:result=cinema.render(a.job,a.out)
        elif a.command in ("short-init","short-render","studio-init","studio-run"):
            from . import shortform,studio
            if a.command.endswith("init"):
                d=shortform.template() if a.command=="short-init" else studio.template(a.format)
                if a.command=="studio-init":
                    d["quality"]="cinematic_4k"
                a.job.parent.mkdir(parents=True,exist_ok=True)
                with a.job.open("x",encoding="utf8") as f:json.dump(d,f,ensure_ascii=False,indent=2)
                result=a.job
            else:
                result=shortform.render(a.job,a.out) if a.command=="short-render" else studio.run(a.job,a.out)
        elif a.command.startswith("presenter-"):
            from . import presenter
            if a.command == "presenter-init":
                a.job.parent.mkdir(parents=True, exist_ok=True)
                with a.job.open("x", encoding="utf-8") as f: json.dump(presenter.template(), f, ensure_ascii=False, indent=2)
                result = a.job
            elif a.command == "presenter-check":
                result = json.dumps(presenter.preflight(a.job), ensure_ascii=False, indent=2)
            else:
                result = presenter.run(a.job, a.out, voice_only=a.command=="presenter-voice")
        elif a.command in ("init", "lecture-init"):
            if a.command == "lecture-init":
                from . import lecture
                job = lecture.validate(lecture.template())
            else:
                job = spec.validate(spec.template(a.mode, a.category))
            a.job.parent.mkdir(parents=True, exist_ok=True)
            with a.job.open("x", encoding="utf-8") as f:
                json.dump(job, f, ensure_ascii=False, indent=2)
            result = a.job
        elif a.command == "lecture-color-check":
            from . import lecture_sdr
            check = lecture_sdr.check(a.file)
            print(json.dumps(check, indent=2))
            if not check["passed"]:
                p.exit(1)
            return
        elif a.command in ("lecture-prepare", "lecture-render"):
            from . import lecture
            result = lecture.prepare(a.job, a.out) if a.command == "lecture-prepare" else lecture.render(a.job, a.out)
        elif a.command == "prepare":
            result = pipeline.prepare(a.job, a.out)
        elif a.command == "register":
            result = pipeline.register_result(a.job, a.clip, a.out, a.provider, a.model, a.job_id, a.credits)
        elif a.command == "finish":
            result = pipeline.finish(a.job, a.out, a.result)
        else:
            result = pipeline.review(a.folder, a.reviewer, a.visual, a.audio, a.notes)
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        p.exit(2, f"오류: {error}\n")
    print(result)


if __name__ == "__main__":
    main()
