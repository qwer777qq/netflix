"""Run only inside the chosen optional voice engine's Python environment."""
import json
import sys


def main(path):
    with open(path,encoding="utf8") as f:d=json.load(f)
    if d["engine"]=="f5":
        from f5_tts.api import F5TTS
        model=F5TTS(model=d["model"],ckpt_file=d["checkpoint"],vocab_file=d["vocab"],
                    vocoder_local_path=d["vocoder"],device=d["device"])
        model.infer(ref_file=d["reference"],ref_text=d["reference_text"],gen_text=d["text"],
                    speed=1.0,file_wave=d["output"],seed=d["seed"])
    elif d["engine"]=="chatterbox":
        import torch
        import torchaudio
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS
        torch.manual_seed(d["seed"])
        model=ChatterboxMultilingualTTS.from_local(d["model_dir"],device=d["device"],t3_model=d["model_version"])
        wav=model.generate(d["text"],language_id=d["language"],audio_prompt_path=d["reference"],
                           exaggeration=d["exaggeration"],cfg_weight=d["cfg_weight"])
        torchaudio.save(d["output"],wav,model.sr)
    else:raise ValueError("Unsupported local voice engine")


if __name__=="__main__":main(sys.argv[1])
