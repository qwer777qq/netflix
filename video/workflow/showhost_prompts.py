"""Export shot directions for manual Meta Muse/Pickle use and local LTX."""
from . import local_video


def product_scene(subject, set_description, action, portrait=True):
    """One illustrative insert, never a factual image of a real listing."""
    job = local_video.template()
    job.update(width=448 if portrait else 768, height=768 if portrait else 448,
               frames=73, fps=24, seed=271, steps=36, prompt=action,
               direction={
                   "mode": "product", "subject": subject, "setting": set_description,
                   "camera": "Medium wide tracking shot. Show the complete object with space on every side.",
                   "lighting": "Soft side light.",
                   "preserve": "object count, geometry, colour and orientation.",
                   "avoid": "extreme closeup, offscreen, cropping, graphics, extra objects, melting, jumps, cuts"
               })
    return local_video.validate(job)


def scripts(job, shots):
    """Use only the approved cue text. Never ask a generator to typeset claims."""
    continuity = (f"{job['subject']} / {job['setting']} / {job['identity']}\n"
                  "승인된 진행자와 상품 레퍼런스를 유지한다. 얼굴과 손, 의상, 빛의 방향, "
                  "제품의 수량·윤곽·색상·로고를 바꾸지 않는다. 손과 상품의 접촉 시 그림자를 유지한다. "
                  "글자, 가격, 채팅, 자막, 배경음악을 생성하지 않는다.")
    frame = "세로 9:16" if job["format"] == "portrait" else "가로 16:9"
    continuity = f"{frame} · {job['fps']}fps · " + continuity
    muse = [continuity, "진행자 원본은 한 테이크로 계속 재생한다. 인서트 구간에도 음성이 끊기지 않는다."]
    pickle = [continuity, "각 구간을 개별 촬영 지시로 사용한다. 아래 대사는 타이밍 참고용이며 새 음성을 넣지 않는다."]
    for s in shots:
        cut = f"{s['start']:.3f}–{s['end']:.3f}초 · {s['role']} · {s['view']}"
        framing = {"host": "진행자 정면, 눈과 양손을 한 구도에 둔다.",
                   "cutaway": "기능과 동작이 보이는 디테일 컷. 제품과 손이 닿는 위치까지 담는다.",
                   "duet": ("시연은 위에, 진행자는 아래 오른쪽." if job["format"] == "portrait"
                            else "시연은 왼쪽 크게, 진행자는 오른쪽.")}[s["view"]]
        action = f"{framing} {s['action']}"
        spoken = " ".join(c["text"] for c in s["captions"])
        muse.append(f"{cut}\n{action}\n발화 기준 — {spoken}")
        pickle.append(f"{cut}\n{continuity}\n한 번의 행동 — {action}\n"
                      f"발화 기준 — {spoken}\n앞뒤 테이크와 시선 축을 맞추고 동작이 끝나면 잠깐 유지한다.")
    return {"meta-muse.txt": "\n\n".join(muse), "pickle.txt": "\n\n".join(pickle)}
