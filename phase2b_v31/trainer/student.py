"""Standalone text student shared with the offline judge. No training-side imports."""
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import sys
import types

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      TIKTOKEN_CACHE_DIR="", TOKENIZERS_PARALLELISM="false")
    # stdout is exclusively the judge's protocol. Prevent third party import noise.
    _wire = os.fdopen(os.dup(1), "w", encoding="utf-8")
    _null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(_null, 1)
    os.dup2(_null, 2)

import torch
from torch import nn
from torch.nn import functional as F

STUDENT = "Qwen/Qwen4-35B-A3B"
META = {
    "config.json": "14f1a7430d1af641c545ad54bff3c0541994dc5a8061cd58245ff6f484a0b1ba",
    "generation_config.json": "fd7aeda4b1c5c23c80381ab32a06bde66a1da9a0266a3ae75eff7395c83a09fc",
    "model.safetensors.index.json": "0e83dee470bca51ebfd44394ac57cd7136e3ce497660af7c47c171348242e947",
    "tokenizer_config.json": "905ca410d792e6ac350c8b3047f49ea51ab5e9a2e83f054226a68cf458112d15",
    "tiktoken.model": "0962a705e31bbe4a227efd28017240ad97378a5aeb16ea0fa0b818048dda7315",
    "tokenization_qwen4.py": "ce4252e2cbc736892abbb28b20270c3aa72246c42699367d926de1128e6eaa18",
    "encoding_qwen4.py": "65b904c1196040fce39387469b9c94a80d005a031eef441fdcdc282f2ee50ad7",
}
RULES = (
    "Return one JSON object only, with action and evidence_ref copied from the current "
    "evidence for the latter field. action is uppercase. CHECK, DIAGNOSE and REBUILD "
    "also require tool check, diagnose or clean respectively and args []. For EDIT "
    "also supply path dut.sv and diff, a complete unified diff from a/dut.sv to b/dut.sv. "
    "Change only combinational RHS expressions. Preserve the module declaration and K. "
    "HOLD and SUBMIT take no extra fields. Submit only on current passing evidence."
)
VISIBLE = frozenset(("spec", "rtl", "source_digest", "artifact_source_digest",
                     "dependency_digest", "artifact_dependency_digest", "public_check", "evidence_ref"))
PLE = "model.layers.1.ple.ple_embedding.ngram_embedding"
TARGET = re.compile(r"model\.layers\.\d+\.self_attn\.[qkvo]_proj")


def require(cond, error):
    if not cond:
        raise ValueError(error)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def checksum(p):
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify_meta(root):
    require(all(checksum(root / k) == v for k, v in META.items()), "student metadata drift")


def tokenizer(snapshot="../cache/student"):
    root = Path(snapshot)
    verify_meta(root)
    # Only the two pinned modules, no automatic remote code or snapshot __init__.
    pkg = "_pinned_qwen4"
    if pkg not in sys.modules:
        module = types.ModuleType(pkg)
        module.__path__ = []
        sys.modules[pkg] = module
        for stem in ("encoding_qwen4", "tokenization_qwen4"):
            name = pkg + "." + stem
            spec = importlib.util.spec_from_file_location(name, root / (stem + ".py"))
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
    cls = sys.modules[pkg + ".tokenization_qwen4"].Qwen4Tokenizer
    tok = cls.from_pretrained(str(root), local_files_only=True)
    require((tok.eos_id, tok.pad_id, tok.n_words) == (248046, 248044, 248320), "special ids")
    return tok


def prefix(t, visible):
    require(VISIBLE <= set(visible) <= VISIBLE | {"diagnosis", "check_detail"}, "non-public input")
    return render(t, canonical(visible))


def render(t, content):
    return t.apply_chat_template(
        [dict(role="system", content=RULES), dict(role="user", content=content)],
        tokenize=True, reasoning_effort="off", add_generation_prompt=True,
    )


class Frozen(nn.Module):
    """Uniform storage interface for dense and expert matrices. Groups never span experts."""
    def __init__(self, w, precision):
        super().__init__()
        require(precision in ("Q4", "Q8", "B16"), "precision")
        require(w.dtype == torch.bfloat16 and w.is_contiguous() and w.shape[-1] % 64 == 0, "matrix")
        self.precision, self.shape = precision, w.shape
        if precision == "B16":
            self.register_buffer("data", w.detach())
        else:
            from bitsandbytes import functional as bnb
            quant = bnb.quantize_nf4 if precision == "Q4" else bnb.quantize_blockwise
            q, state = quant(w.detach(), blocksize=64)
            require(q.dtype == torch.uint8 and q.numel() * (2 if precision == "Q4" else 1) == w.numel(),
                    "packed coverage")
            require(state.absmax.numel() * 64 == w.numel(), "scale coverage")
            self.register_buffer("data", q.reshape(w.shape[0], -1))
            self.register_buffer("scale", state.absmax.reshape(w.shape[0], -1))
            self.register_buffer("code", state.code)

    def unpack(self, ids=None):
        if self.precision == "B16":
            return self.data if ids is None else self.data.index_select(0, ids)
        from bitsandbytes import functional as bnb
        q, scale = self.data, self.scale
        if ids is not None:
            q, scale = q.index_select(0, ids), scale.index_select(0, ids)
        shape = (q.shape[0], *self.shape[1:])
        state = bnb.QuantState(absmax=scale.flatten(), code=self.code, shape=shape,
                               dtype=torch.bfloat16, blocksize=64,
                               quant_type="nf4" if self.precision == "Q4" else None)
        if self.precision == "Q4":
            return bnb.dequantize_nf4(q.reshape(-1, 1), state).reshape(shape)
        return bnb.dequantize_blockwise(q, state).reshape(shape)


class Projection(nn.Module):
    """FP32 master parameters, gradients and Adam moments. BF16 products."""
    def __init__(self, w, precision, tune):
        super().__init__()
        self.base = Frozen(w, precision)
        self.enabled = tune
        if tune:
            self.lora_A = nn.Parameter(torch.empty(16, w.shape[1], device=w.device, dtype=torch.float32))
            self.lora_B = nn.Parameter(torch.zeros(w.shape[0], 16, device=w.device, dtype=torch.float32))
            nn.init.kaiming_uniform_(self.lora_A, a=math.sqrt(5))

    def forward(self, x):
        y = F.linear(x, self.base.unpack())
        if self.enabled:
            y = y + F.linear(F.linear(x, self.lora_A.to(x.dtype)), self.lora_B.to(x.dtype)) * 2
        return y


class Experts(nn.Module):
    def __init__(self, up, down):
        super().__init__()
        self.up, self.down = up, down
        e, h, k = up.shape
        require(down.shape == (e, k, h // 2), "expert layout")

    def forward(self, hidden_states, top_k_index, top_k_weights):
        x, idx, weights = hidden_states, top_k_index, top_k_weights
        n, k = idx.shape
        if n <= 4:
            # One-token decoding touches only selected experts.
            flat = idx.flatten()
            inputs = x.repeat_interleave(k, dim=0)
            gate, up = torch.bmm(self.up.unpack(flat), inputs.unsqueeze(-1)).squeeze(-1).chunk(2, -1)
            out = torch.bmm(self.down.unpack(flat), (F.silu(gate) * up).unsqueeze(-1)).squeeze(-1)
        else:
            # Activation checkpointing discards the expanded matrices between layers.
            flat, perm = idx.flatten().sort(stable=True)
            e = self.up.shape[0]
            offs = torch.searchsorted(flat, torch.arange(e, device=x.device), right=True).int()
            inputs = x.index_select(0, perm // k)

            def grouped(values, storage):
                w = storage.unpack()
                if x.is_cuda:
                    return F.grouped_mm(values, w.transpose(1, 2), offs=offs)
                sizes = offs.diff(prepend=offs.new_zeros(1)).tolist()
                return torch.cat([F.linear(tx, wt) for tx, wt in zip(values.split(sizes), w)])

            gate, up = grouped(inputs, self.up).chunk(2, -1)
            sorted_out = grouped(F.silu(gate) * up, self.down)
            out = sorted_out.index_select(0, perm.argsort())
        return (out.view(n, k, -1) * weights.unsqueeze(-1)).sum(1)


def trainable(m):
    return {n: p for n, p in m.named_parameters() if n.endswith((".lora_A", ".lora_B"))}


def fingerprint(weights):
    h = hashlib.sha256()
    for name, v in sorted(weights.items()):
        h.update(canonical([name, list(v.shape), str(v.dtype)]).encode())
        h.update(v.detach().cpu().contiguous().view(torch.uint8).numpy())
    return h.hexdigest()


@torch.no_grad()
def install(m, weights):
    params = trainable(m)
    require(params.keys() == weights.keys() and params, "adapter keys")
    for name, p in params.items():
        value = weights[name]
        require(value.dtype == p.dtype and value.shape == p.shape and torch.isfinite(value).all(), "adapter")
        p.copy_(value)
    require(fingerprint(params) == fingerprint(weights), "adapter reload")


def skeleton(root):
    from accelerate import init_empty_weights
    from transformers import Qwen4MoeConfig, Qwen4MoeForCausalLM
    cfg = Qwen4MoeConfig.from_pretrained(str(root), local_files_only=True).text_config
    require(cfg.hidden_act == "silu" and cfg.num_hidden_layers == 40 and cfg.num_experts == 256, "model")
    with init_empty_weights(include_buffers=False):
        return Qwen4MoeForCausalLM(cfg)


def mappings(m, root):
    index = json.loads((root / "model.safetensors.index.json").read_text())["weight_map"]
    shards = sorted(set(index.values()))
    require(len(shards) == 33, "shards")
    gram, keys = {}, {}
    for name in index:
        if name.startswith(("mtp.", "model.visual.")):
            continue
        dest = name.replace("model.language_model.", "model.", 1)
        if dest.startswith(PLE + ".shard_"):
            gram[int(dest.split("_")[-1].split(".")[0])] = name
        else:
            keys[dest] = name
    require(set(gram) == set(range(128)), "ngram shards")
    require(set(m.state_dict()) == set(keys) | {PLE + ".weight"}, "incompatible text model")
    return index, keys, gram, shards


def load_student(snapshot, manifest, seed=17, progress=None):
    """Only call in the M-controlled single H100 process."""
    from safetensors import safe_open
    require(torch.cuda.is_available() and torch.cuda.device_count() == 1, "one H100")
    props = torch.cuda.get_device_properties(0)
    require("H100" in props.name and "MIG" not in props.name and
            75 <= props.total_memory / 2**30 <= 81 and props.major == 9, "full H100 80GB required")
    root = Path(snapshot)
    verify_meta(root)
    m = skeleton(root)
    index, keys, gram, shards = mappings(m, root)
    precision = manifest["precision"]
    require(manifest["student"] == STUDENT and manifest["revision"] and
            set(manifest["shards"]) == set(shards) and manifest["context"] in (2048, 4096), "manifest")
    for i,file in enumerate(shards,1):
        require(checksum(root / file) == manifest["shards"][file], "shard fingerprint")
        if progress:
            progress(dict(stage="check_shards",count=i,total=len(shards)))
    torch.manual_seed(seed)
    m.requires_grad_(False)

    def read(name):
        with safe_open(root / index[name], framework="pt", device="cpu") as f:
            return f.get_tensor(name)

    # Official PLE.forward sends only the requested indices to this host table.
    embedding = m.get_submodule(PLE)
    table = torch.empty(embedding.weight.shape, dtype=torch.bfloat16, device="cpu")
    start = 0
    for i in range(128):
        part = read(gram[i])
        end = start + len(part)
        require(part.dtype == table.dtype and table[start:end].shape == part.shape, "ngram layout")
        table[start:end].copy_(part)
        start = end
        if progress and (i+1)%8==0:
            progress(dict(stage="host_table", count=i+1, total=128))
    require(start == len(table), "ngram size")
    embedding.weight = nn.Parameter(table, requires_grad=False)
    for name, value in list(m.named_buffers()):
        if name not in keys:
            path, key = name.rsplit(".", 1)
            setattr(m.get_submodule(path), key, value.cuda())

    def get(k):
        w = read(keys[k])
        target = m.get_buffer(k) if k in buffers else m.get_parameter(k)
        require(w.shape == target.shape, "shard shape")
        return w.to(device="cuda", dtype=torch.bfloat16 if w.is_floating_point() else w.dtype)

    buffers = set(dict(m.named_buffers()))
    for i,name in enumerate(sorted(keys)):
        if progress and i%32==0:
            progress(dict(stage="text_weights", count=i,total=len(keys)))
        path, attr = name.rsplit(".", 1)
        if attr == "gate_up_proj":
            continue
        module = m.get_submodule(path)
        if attr == "down_proj":
            require(path.endswith(".mlp.experts"), "expert key")
            m.set_submodule(path, Experts(Frozen(get(path + ".gate_up_proj"), precision),
                                          Frozen(get(name), precision)))
        else:
            w = get(name)
            if name in buffers:
                setattr(module, attr, w)
            elif isinstance(module, nn.Linear) and path != "lm_head":
                require(attr == "weight" and module.bias is None, "linear layout")
                m.set_submodule(path, Projection(w, precision, bool(TARGET.fullmatch(path))))
            else:
                setattr(module, attr, nn.Parameter(w, requires_grad=False))
    require(all(p.device.type == ("cpu" if n == PLE + ".weight" else "cuda")
                for n, p in m.named_parameters()) and all(b.is_cuda for b in m.buffers()), "placement")
    tuned = trainable(m)
    require(len(tuned) == 80 and set(tuned) == {n for n,p in m.named_parameters() if p.requires_grad},
            "only attention adapters may train")
    info = {name: dict(shape=list(x.shape), bytes=sum(b.nbytes for b in x.buffers()),
                       precision=x.precision, elements=math.prod(x.shape))
            for name, x in m.named_modules() if isinstance(x, Frozen)}
    require(sum(len(v["shape"]) == 3 for v in info.values()) == 80, "expert coverage")
    m.activation_checkpointing_enable(activation_checkpointing_kwargs={"use_reentrant": False})
    m.eval()
    m.base_sha256 = digest({k:manifest[k] for k in ("student","revision","shards","precision","context")})
    return m, dict(matrices=info, ngram_host_bytes=table.nbytes, lora={k:list(v.shape) for k,v in tuned.items()},
                   torch=str(torch.__version__), cuda=torch.version.cuda, gpu=props.name,
                   uuid=str(props.uuid), memory=props.total_memory, peak=torch.cuda.max_memory_allocated(),
                   activation="BF16", lora_compute="BF16", lora_master="FP32", scale=2, dropout=0,
                   frozen={k: [str(v.dtype),v.nbytes] for k,v in m.named_parameters() if not v.requires_grad})


@torch.no_grad()
def decode(m, t, p, seed, cap, limit, sample=True):
    """Fresh KV state and private RNG for each visit. Termination consumes one token."""
    require(0 < len(p) < limit and 1 <= cap <= 1536, "context")
    dev = next(iter(trainable(m).values())).device
    m.eval()
    ids = torch.tensor([p], device=dev)
    rng = torch.Generator(device=dev).manual_seed(seed)
    cache, gen, entropy = None, [], []
    for _ in range(min(cap, limit - len(p))):
        outputs = m(input_ids=ids, cache=cache, use_cache=True, logits_to_keep=1)
        cache = outputs.cache
        logits = outputs.logits[0, -1].float()
        if sample:
            pr = (logits / 0.8).softmax(-1)
            token = torch.multinomial(pr, 1, generator=rng)
            entropy.append(torch.special.entr(pr).sum() / math.log(pr.numel()))
        else:
            require(torch.isfinite(logits).all(), "nonfinite decode")
            token = logits.argmax().view(1)
        val = token.item()
        if val in (t.eos_id, t.pad_id):
            break
        gen.append(val)
        ids = token.view(1,1)
    count = len(gen)
    stop = val in (t.eos_id, t.pad_id)
    return dict(text=t.model.decode(gen), tokens=count + int(stop), stopped=stop, stop_id=val if stop else None, output_ids=gen,
                entropies=torch.stack(entropy[:count]).tolist() if sample and count else [],
                prefix_sha256=digest(p), context=len(p), seed=seed)


def serve(read, emit, infer):
    no_teacher = dict(teacher_forwards=0, teacher_requests=0)
    emit(dict(ready=True, model=STUDENT, **no_teacher))
    for line in read:
        q = json.loads(line)
        require(set(q) == {"id","visible","max_new_tokens","seed","do_sample"} and
                re.fullmatch("[0-9a-f]{32}", q["id"]) and q["do_sample"] is False and
                type(q["seed"]) is int and type(q["max_new_tokens"]) is int and
                1 <= q["max_new_tokens"] <= 1536 and set(q["visible"]) == VISIBLE, "wire")
        result = infer(q)
        emit(dict(text=result["text"], tokens=result["tokens"], **no_teacher))


def main():
    root = Path(os.environ.get("J_ADAPTERS", "/adapters"))
    base = Path(os.environ.get("J_BASE", "/base"))
    manifest = json.loads((root / "base.json").read_text())
    t = tokenizer(base)
    m, _ = load_student(base, manifest)
    m.requires_grad_(False)

    def infer(q):
        from safetensors.torch import load_file
        path = root / q["id"] / "adapter.safetensors"
        require(checksum(path) == manifest["adapters"][q["id"]], "adapter digest")
        install(m, load_file(path))
        return decode(m, t, prefix(t, q["visible"]), q["seed"], q["max_new_tokens"],
                      manifest["context"], sample=False)
    serve(sys.stdin, lambda obj: print(canonical(obj), file=_wire, flush=True), infer)


if __name__ == "__main__":
    main()
