"""Declarative scenario catalog contract.

A scenario = starting project world + one or more user turns. Each turn states how the
UI would submit it (phase, write scope, chapter, selected targets) and what must be true
afterwards. Checks are structural facts read from the database and run record; creative
quality is left to the model and its skills.
"""

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CATALOG_DIR = Path(__file__).parent / 'catalog'

Outcome = Literal['write', 'answer', 'clarify', 'refuse', 'production_pending', 'any']
Phase = Literal['script', 'settings', 'storyboard', 'video']
WriteScope = Literal['selected', 'chapter', 'project', 'read_only']
Op = Literal['==', '>=', '<=', '>', '<']


class Check(BaseModel):
    """One postcondition. Only the fields used by `type` are read; see checks.CHECKS."""
    model_config = ConfigDict(extra='forbid')
    type: str
    # Object selectors: world reference keys, chapter numbers, or 'any' / 'all'.
    refs: list[str] = Field(default_factory=list)
    chapters: list[int] | Literal['any', 'all', 'new'] | None = None
    asset_type: Literal['person', 'scene', 'item', 'any'] | None = None
    field: str | None = None
    # Comparison payload.
    op: Op = '>='
    value: int | float | str | None = None
    values: list[str] = Field(default_factory=list)
    match: Literal['any', 'all'] = 'any'
    min_chars: int | None = None
    note: str | None = None


class Expectation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    outcome: Outcome
    checks: list[Check] = Field(default_factory=list)
    # Selected-scope runs may create brand-new objects (e.g. "add a shot after this one").
    allow_create: bool = False
    max_seconds: int = 300


class Step(BaseModel):
    model_config = ConfigDict(extra='forbid')
    message: str = Field(min_length=1, max_length=8000)
    phase: Phase | None = None
    write_scope: WriteScope = 'project'
    chapter: int | None = Field(None, ge=1, description='World chapter number shown in the workspace')
    targets: list[str] = Field(default_factory=list, description='World reference keys selected in the picker')
    focus: list[str] = Field(default_factory=list)
    attachments: list[str] = Field(default_factory=list, description='Attachment fixture keys uploaded in this turn')
    new_conversation: bool = False
    expect: Expectation

    @model_validator(mode='after')
    def scope_matches_selection(self):
        if self.write_scope == 'selected' and not self.targets:
            raise ValueError('selected write_scope needs targets')
        if self.write_scope == 'chapter' and self.chapter is None:
            raise ValueError('chapter write_scope needs chapter')
        return self


class Scenario(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(pattern=r'^[A-Z]+-\d{3}$')
    area: Literal['script', 'settings', 'storyboard', 'video', 'qa', 'scope', 'clarify',
                  'multiturn', 'robustness', 'phase', 'attachments']
    title: str
    world: str
    priority: Literal['P0', 'P1', 'P2'] = 'P1'
    tags: list[str] = Field(default_factory=list)
    steps: list[Step] = Field(min_length=1)
    notes: str | None = None


class CatalogFile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    area: str
    description: str
    scenarios: list[Scenario]


def load_catalog(directory: Path = CATALOG_DIR) -> list[Scenario]:
    scenarios: list[Scenario] = []
    for path in sorted(directory.glob('*.json')):
        catalog = CatalogFile.model_validate(json.loads(path.read_text(encoding='utf-8')))
        scenarios.extend(catalog.scenarios)
    ids = [scenario.id for scenario in scenarios]
    duplicates = sorted({id for id in ids if ids.count(id) > 1})
    if duplicates:
        raise ValueError(f'duplicate scenario ids: {duplicates}')
    return scenarios
