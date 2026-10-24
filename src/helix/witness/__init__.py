"""Generated tests that fail on the combination of two changes. Optional, off by default, needs a language model.

One prompt over the open changes asks a model to name pairs that may not work together and to write a test for each.
The sandbox runs every test on each change alone and on the two together. See ``rules`` for what counts, ``material``
for what is sent to the model, and ``check`` for the entry points.
"""

from .check import WitnessChecker, review
from .config import Prices, WitnessConfig
from .provider import AnthropicProvider, Prompt, Provider, ProviderError, Reply, Usage
from .report import Change, Dropped, Omitted, Outcome, Warned, Witness, WitnessReport

__all__ = ["AnthropicProvider", "Change", "Dropped", "Omitted", "Outcome", "Prices", "Prompt", "Provider", "ProviderError", "Reply", "Usage",
           "Warned", "Witness", "WitnessChecker", "WitnessConfig", "WitnessReport", "review"]  # fmt: skip
