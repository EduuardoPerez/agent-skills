import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/agent-skills"
sys.path.insert(0, str(PLUGIN / "scripts"))

SOL = "gpt-6.2-sol"
LUNA = "gpt-6-luna"
TERRA = "gpt-6.1-terra"
ASTRA = "gpt-6.3-astra"


def model(name, efforts=("low", "medium", "high")):
    return {
        "model": name,
        "inputModalities": ["text", "image"],
        "supportedReasoningEfforts": [{"reasoningEffort": e} for e in efforts],
    }


CATALOG = [model(name) for name in [SOL, LUNA, TERRA, ASTRA]]
LIMITS = {
    "planType": "plus",
    "primary": {"usedPercent": 10, "windowDurationMins": 300},
    "secondary": {"usedPercent": 25, "windowDurationMins": 10080, "resetsAt": 302400},
}
