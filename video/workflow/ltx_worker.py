"""LTX-Video inference. Called only in the isolated local model environment."""
import gc
import json
import os
from pathlib import Path
import sys

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
import torch
from transformers import T5EncoderModel, T5TokenizerFast
from diffusers import (AutoencoderKLLTXVideo, FlowMatchEulerDiscreteScheduler,
                       LTXConditionPipeline, LTXVideoTransformer3DModel)
from diffusers.pipelines.ltx.pipeline_ltx_condition import LTXVideoCondition
from PIL import Image, ImageOps


def component(cls, root, name, **kwargs):
    return cls.from_pretrained(str(root / name), local_files_only=True, **kwargs)


@torch.inference_mode()
def generate(request):
    root = Path(request["model_dir"])
    device = request["device"]
    if device == "cuda" and not (torch.cuda.is_available() and torch.cuda.is_bf16_supported()):
        raise RuntimeError("CUDA with BF16 is required for the cuda profile")
    dtype = torch.bfloat16
    # Release the 4.7B encoder before allocating the diffusion transformer.
    print("Encoding prompt", device, flush=True)
    tokenizer = component(T5TokenizerFast, root, "tokenizer")
    texts = [request["prompt"], request["negative"]]
    tokens = tokenizer(texts, padding=True, return_tensors="pt")
    if tokens.input_ids.shape[1] > 256:
        raise ValueError("Shorten the prompt to 256 tokens")
    encoder = component(T5EncoderModel, root, "text_encoder", torch_dtype=dtype,
                        low_cpu_mem_usage=True, use_safetensors=True).eval()
    if device == "cuda":
        # Stream the encoder one layer at a time. CPU BF16 emulation can be
        # extremely slow on laptops without hardware BF16 instructions.
        from accelerate import cpu_offload
        cpu_offload(encoder, execution_device=torch.device("cuda:0"))
        tokens = tokens.to("cuda:0")
    embeddings = encoder(**tokens).last_hidden_state.cpu()
    del encoder
    gc.collect()
    if device == "cuda":
        torch.cuda.empty_cache()
    if not torch.isfinite(embeddings).all():
        raise ValueError("Invalid text embedding")
    print("Loading video model", flush=True)
    def load(cls, name):
        return component(cls, root, name, torch_dtype=dtype, use_safetensors=True).eval()
    pipe = LTXConditionPipeline(
        scheduler=component(FlowMatchEulerDiscreteScheduler, root, "scheduler"),
        tokenizer=tokenizer, text_encoder=None,
        vae=load(AutoencoderKLLTXVideo, "vae"),
        transformer=load(LTXVideoTransformer3DModel, "transformer"))
    if device == "cuda":
        free, total = torch.cuda.mem_get_info()
        conditioned = any(request.get(k) for k in ("first", "last", "reference_video"))
        # Reference encoding also loads the VAE before the diffusion loop.
        # On 8 GB devices leave space for its buffers and the desktop compositor.
        large = max(request["width"], request["height"]) == 3840
        if free < (5500 << 20) or ((large or conditioned) and total <= (8192 << 20)):
            print("Low free VRAM: sequential CPU offload",flush=True)
            pipe.enable_sequential_cpu_offload()
        else:
            pipe.enable_model_cpu_offload()
    pipe.vae.enable_tiling(tile_sample_min_height=256, tile_sample_min_width=256,
                           tile_sample_stride_height=192, tile_sample_stride_width=192)
    w, h, n = (request[k] for k in ("width", "height", "frames"))
    if max(w, h) == 3840:
        # Accumulate overlapping VAE tiles in system RAM, without resampling.
        pipe.vae.decoder.register_forward_hook(lambda module, args, result: result.cpu())
        # Normalize only the rotary coordinates, never the frames or latent grid.
        # Keep roughly the spatial field of view of the training clips.
        pipe.transformer.rope.base_height *= 3
        pipe.transformer.rope.base_width *= 3
        print("Direct synthesis grid", w, h, "frames", n, flush=True)
    conditions = []
    if request.get("reference_video"):
        reference = []
        for i in range(n):
            with Image.open(Path(request["dest"]) / f"ref-{i:04d}.png") as frame:
                reference.append(frame.convert("RGB"))
        conditions.append(LTXVideoCondition(video=reference, frame_index=0,
                                            strength=request["reference_strength"]))
    for key, index in (("first", 0), ("last", n-1)):
        if request.get(key):
            with Image.open(request[key]) as im:
                pic = ImageOps.exif_transpose(im).convert("RGB")
                if max(w,h) == 3840:
                    expected = (3840, 2160) if w > h else (2160, 3840)
                    if pic.size != expected:
                        raise ValueError("Opening frame must already be UHD")
                    pic = ImageOps.expand(pic, ((w-pic.width)//2, (h-pic.height)//2), fill=0)
                else:
                    pic = ImageOps.fit(pic, (w,h), method=Image.Resampling.LANCZOS)
            conditions.append(LTXVideoCondition(image=pic, frame_index=index, strength=1.0))
    mask = tokens.attention_mask.bool().to(device)
    vectors = embeddings.to(device)
    options = {}
    if max(w,h) == 3840 and request.get("reference_video"):
        # All latent tokens have the same conditioning strength. Skip the
        # prefix where the pipeline would keep every token untouched.
        level = 1000 * (1 - request["reference_strength"])
        options["timesteps"] = [level*(1-i/request["steps"]) for i in range(request["steps"])]
    frames = pipe(conditions=conditions or None, **options,
                  prompt_embeds=vectors[:1], prompt_attention_mask=mask[:1],
                  negative_prompt_embeds=vectors[1:], negative_prompt_attention_mask=mask[1:],
                  width=w, height=h, num_frames=n, frame_rate=request["fps"],
                  num_inference_steps=request["steps"], guidance_scale=request["guidance"],
                  generator=torch.Generator(device="cpu").manual_seed(request["seed"]),
                  decode_timestep=0.03, decode_noise_scale=0.025, output_type="pil").frames[0]
    if len(frames) != n:
        raise RuntimeError(f"Expected {n} frames, got {len(frames)}")
    for i, frame in enumerate(frames):
        frame.save(Path(request["dest"]) / f"{i:04d}.png")
    print("Generated", len(frames), "frames", torch.__version__, device, flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "--check":
        print(json.dumps({"cuda_bf16": torch.cuda.is_available() and torch.cuda.is_bf16_supported(),
                          "torch": torch.__version__}))
    else:
        generate(json.loads(Path(sys.argv[1]).read_text(encoding="utf8")))
