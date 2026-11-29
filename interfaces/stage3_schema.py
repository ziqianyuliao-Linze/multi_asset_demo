"""Optional third-stage schemas.

These definitions intentionally live outside ``interfaces.data_schema`` so the
frozen second-stage contract remains unchanged.
"""

from typing import Literal, TypedDict

from interfaces.data_schema import ModelInput


StateLayerName = Literal["strategic", "tactical"]
StateDataStatus = Literal["ok", "partial", "missing"]
EvidenceUnit = Literal["percent", "index", "ratio", "bp"]
EvidenceSource = Literal["official", "media", "synthetic"]


class StateEvidence(TypedDict):
    name: str
    value: float
    unit: EvidenceUnit
    observation_date: str
    available_date: str
    source: EvidenceSource


class StateLayer(TypedDict):
    status: StateDataStatus
    evidence: list[StateEvidence]


class DualStateContext(TypedDict):
    as_of_date: str
    strategic: StateLayer
    tactical: StateLayer


class Stage3ModelInput(ModelInput, total=False):
    state_context: DualStateContext
