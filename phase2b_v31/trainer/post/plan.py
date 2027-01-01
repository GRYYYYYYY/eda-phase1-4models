"""Frozen student-side projection of M's experiment plan."""
from dataclasses import asdict, dataclass
import math
import re

from ..online import D_ARMS
from ..run import Recipe
from ..student import digest, require

MAIN = ("W2+", "W3", "W4-R", "W4-K")
O = ("O-soft", "O-hard")
P = ("P+", "P0")
B16 = "B16-K"
TEACHERS = ("deepseek-v4-pro", "deepseek-flash")


def check_sha(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value), "SHA-256 required")
    return value


@dataclass(frozen=True)
class Plan:
    batch: str
    prelock_sha256: str
    teacher: str | None
    steps: int
    tau_seconds: float | None
    seeds: tuple[int, ...] = (17,)
    o_steps: int = 0
    p_steps: int = 0
    b16: bool = False
    precision: str = "Q4"
    context: int = 2048
    cap: int = 512
    local_only: bool = False

    def __post_init__(self):
        require(isinstance(self.batch, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", self.batch),
                "batch name")
        check_sha(self.prelock_sha256)
        object.__setattr__(self, "seeds", tuple(self.seeds))
        require(all(type(x) is int for x in (
                *self.seeds, self.steps, self.o_steps, self.p_steps, self.context, self.cap)),
                "integer plan fields")
        require(type(self.local_only) is bool and type(self.b16) is bool, "boolean flags")
        require(self.precision in ("Q4", "Q8") and self.context in (2048, 4096)
                and 1 <= self.cap <= 1024, "student configuration")
        require(self.o_steps in (0, 8, 32) and self.p_steps in (0, 8, 32), "paired branch length")
        if self.local_only:
            require(self.teacher is None and self.seeds == (17,) and self.steps == 8
                    and not self.b16 and max(self.o_steps, self.p_steps) == 8
                    and self.tau_seconds is None, "LOCAL_ONLY plan")
        else:
            require(self.teacher in TEACHERS and self.steps in (32, 64, 128), "four-arm plan")
            require(self.seeds == (17,) or (self.steps == 128 and self.seeds == (17, 29, 43)),
                    "technical pilots are single seed")
            require(type(self.tau_seconds) in (float, int) and math.isfinite(self.tau_seconds)
                    and self.tau_seconds > 0, "common training time cap")

    @property
    def sha256(self):
        return digest(asdict(self))

    def length(self, arm, seed):
        require(type(seed) is int and seed in self.seeds, "seed outside plan")
        if arm == "S0":
            require(seed == 17, "single S0")
            return 32
        if arm in MAIN:
            require(not self.local_only or arm == "W2+", "external arm disabled")
            return self.steps
        count = {**dict.fromkeys(O, self.o_steps), **dict.fromkeys(P, self.p_steps),
                 B16: 8 if self.b16 else 0}.get(arm)
        require(seed == 17 and count, "arm outside plan")
        return count

    def recipe(self, arm, seed, base_sha256, origin_sha256, lock_sha256=None):
        number = self.length(arm, seed)
        warm = arm == "S0"
        recipe = Recipe(batch=self.batch, arm=arm, seed=seed, phase="warmup" if warm else "train",
                        steps=number, lock_sha256=self.prelock_sha256 if warm else check_sha(lock_sha256),
                        base_sha256=check_sha(base_sha256), origin_sha256=check_sha(origin_sha256),
                        precision="B16" if arm == B16 else self.precision,
                        teacher=self.teacher if arm in D_ARMS else None, context=self.context, cap=self.cap,
                        tau=self.tau_seconds if arm in MAIN else None, local_only=self.local_only)
        recipe.validate()
        return recipe

    def targets(self, node):
        """All required endpoints for a node, including already committed 2B.1 rows."""
        require(node in ("2B.1", "2B.2"), "node")
        first = node == "2B.1"
        yield "S0", 17, 32
        for seed in ((17,) if first else self.seeds):
            for arm in (("W2+",) if self.local_only else MAIN):
                yield arm, seed, self.steps
        for pair, count in ((O, self.o_steps), (P, self.p_steps)):
            if count:
                for arm in pair:
                    yield arm, 17, 8 if first else count
        if self.b16:
            yield B16, 17, 8
