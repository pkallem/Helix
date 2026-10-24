"""Settings of the witness check."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..verify.sandbox import Limits


@dataclass(frozen=True)
class Prices:
    """USD per million tokens. A prompt longer than ``long_prompt`` tokens is charged at ``long`` instead."""

    input: float
    output: float
    cache_write: float
    cache_read: float
    long_prompt: int = 0  # 0: one price for every length
    long: Prices | None = None

    def at(self, prompt_tokens: int) -> Prices:
        return self.long if self.long and prompt_tokens > self.long_prompt else self


# Checked on 2026-12-26. Whoever uses another model has to state its prices: without them no cost cap can hold.
PRICES = {
    "claude-haiku-5-5": Prices(0.10, 0.50, 0.125, 0.01, 100_000, Prices(0.50, 2.50, 0.625, 0.05)),
    "claude-sonnet-5-6": Prices(2.00, 10.00, 2.50, 0.10),
    "claude-opus-5-6": Prices(4.00, 20.00, 5.00, 0.20),
}


@dataclass(frozen=True)
class WitnessConfig:
    """Generated tests for pairs of open changes. OFF BY DEFAULT, BECAUSE IT SENDS SOURCE CODE TO A MODEL PROVIDER.

    With ``enabled=True`` the following leaves this machine for the provider of ``model``, under your account there:
    the titles and tasks of the open changes, their patches, and the program with these changes merged, as far as it fits.

    Never sent: files that Git ignores, also if they are tracked; ``.env`` files, keys and other files whose name says
    that they hold secrets; every file in which something looks like a secret, in any of the versions involved. These
    rules recognise obvious secrets. They are no guarantee: do not enable this for code that must not leave the machine.

    Tests written by the model run only in the sandbox, without network and credentials. If this machine cannot isolate
    them, nothing is sent and nothing is run.
    """

    enabled: bool = False
    model: str = "claude-haiku-5-5"  # the only one measured, see research/w-study.md
    effort: str = "low"
    prices: Prices | None = None  # default: the entry for ``model`` in PRICES

    # Money. Both are hard: a request whose worst case does not fit is not sent.
    check_usd: float = 0.05  # one check, with its repair
    total_usd: float = 1.00  # all checks of this repository together, across restarts, until this number is raised

    # Size. What does not fit is left out whole and named in the report.
    # The default keeps the worst case (a token per byte) below 100,000 tokens, where the price of the default model rises,
    # and so within check_usd. Whoever raises one has to raise the other.
    prompt_chars: int = 90_000
    file_chars: int = 60_000  # a longer file is represented by its patch only
    answer_tokens: int = 16_000

    repair: bool = True  # send tests that could not be used back once
    max_tests: int = 20  # per answer, in the model's order
    limits: Limits = field(default_factory=lambda: Limits(timeout=30, cpu_seconds=30, memory_mb=1024, processes=32))
    python: str | None = None  # interpreter for the tests; default: the repository's virtualenv, else ours
    lock_timeout: float = 300.0  # wait this long for another check of the same repository

    def __post_init__(self) -> None:
        for name in ("enabled", "repair"):
            if type(getattr(self, name)) is not bool:  # the text "false" would count as true
                raise ValueError(f"{name} must be True or False, not {getattr(self, name)!r}")
        for name in ("check_usd", "total_usd", "prompt_chars", "file_chars", "answer_tokens", "max_tests"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
                raise ValueError(f"{name} must be a positive number, not {value!r}")

    @property
    def rates(self) -> Prices:
        rates = self.prices or PRICES.get(self.model)
        if rates is None:
            raise ValueError(f"no prices are known for {self.model!r}; set WitnessConfig.prices, or no cost cap can hold")
        return rates
