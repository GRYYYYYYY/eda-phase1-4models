"""CPU-only architecture smoke with random tiny tensors, no checkpoint payloads."""
import unittest
import torch
from torch import nn
from .student import Experts, Frozen, Projection, TARGET, decode, trainable
from .test_cpu import Bytes
from .update import causal_sum


class ModuleSmoke(unittest.TestCase):
    def test_checkpoint_and_cache(self):
        from transformers import Qwen4MoeForCausalLM, Qwen4MoeTextConfig
        config = Qwen4MoeTextConfig(
            vocab_size=258,hidden_size=64,num_hidden_layers=2,num_attention_heads=2,
            num_key_value_heads=1,head_dim=64,linear_key_head_dim=32,linear_value_head_dim=32,
            linear_num_key_heads=2,linear_num_value_heads=2,moe_intermediate_size=64,
            shared_expert_intermediate_size=64,num_experts_per_tok=2,num_experts=4,
            layer_types=["linear_attention","indexed_attention"],eos_token_id=256,
            hc_lowrank=64,ple_layer_ids=[1],ple_embed_dim=64,ngram_vocab_size_base=128,
            indexer_head_dim=64,indexer_budget=64,rope_parameters=dict(
                rope_type="default",rope_theta=1e7,partial_rotary_factor=.25,mrope_section=[3,3,2]))
        torch.manual_seed(21)
        model = Qwen4MoeForCausalLM(config).bfloat16().requires_grad_(False)
        for k,sub in list(model.named_modules()):
            if k.endswith(".mlp.experts"):
                model.set_submodule(k,Experts(Frozen(sub.gate_up_proj,"Q4"),Frozen(sub.down_proj,"Q4")))
            elif isinstance(sub,nn.Linear) and k!="lm_head":
                model.set_submodule(k,Projection(sub.weight,"Q4",bool(TARGET.fullmatch(k))))
        model.activation_checkpointing_enable(activation_checkpointing_kwargs={"use_reentrant":False})
        self.assertEqual(len(trainable(model)),8)
        model.train()
        row = dict(ids=list(range(1,33))+[256],prompt_len=16,positions=[16,17,18])
        loss=causal_sum(model,row,[16,18])
        loss.backward()
        self.assertTrue(torch.isfinite(loss).item())
        self.assertTrue(all(p.grad is not None for p in trainable(model).values()))
        self.assertTrue(all(p.grad is None for k,p in model.named_parameters() if k not in trainable(model)))
        from transformers import Qwen4MoeConfig
        from .development import text_parity, base_probe
        multimodal=Qwen4MoeConfig(text_config=config,vision_config=dict(depth=1,hidden_size=64,
                    num_heads=1,out_hidden_size=64,intermediate_size=64))
        self.assertEqual(text_parity(model,multimodal,row["ids"][:16])["max_abs"],0.)
        self.assertTrue(torch.isfinite(base_probe(model,row["ids"][:16])).all())
        sample=decode(model,Bytes(),row["ids"][:16],17,5,64)
        self.assertTrue(0<sample["tokens"]<=5)
        self.assertEqual(sample,decode(model,Bytes(),row["ids"][:16],17,5,64))


if __name__=="__main__":
    unittest.main()
