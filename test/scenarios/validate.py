"""Offline catalog validation: every world, reference key, chapter and check type exists."""

import sys

from test.scenarios.attachments import ATTACHMENT_SPECS
from test.scenarios.checks import CHECKS
from test.scenarios.schema import Scenario, load_catalog
from test.scenarios.worlds import WORLD_CHAPTERS, WORLD_REFS, WORLDS, chapter_key

_ATTACHMENT_VALUE_CHECKS = {'asset_image_set', 'variant_image_set', 'scene_frame_set', 'scene_reference_media_set'}
_NEW_CHAPTER_CHECKS = {
    'screenplay_filled', 'screenplay_contains', 'chapter_content_contains',
    'scene_count', 'scene_created', 'scene_prompt_contains',
}


def catalog_errors(scenarios: list[Scenario]) -> list[str]:
    errors = []
    for scenario in scenarios:
        where = scenario.id
        if scenario.world not in WORLDS:
            errors.append(f'{where}: unknown world {scenario.world}')
            continue
        refs, chapters = WORLD_REFS[scenario.world], WORLD_CHAPTERS[scenario.world]
        seen_attachments: set[str] = set()
        for index, step in enumerate(scenario.steps, start=1):
            at = f'{where} step {index}'
            if step.new_conversation:
                seen_attachments.clear()
            for att_key in step.attachments:
                if att_key not in ATTACHMENT_SPECS:
                    errors.append(f'{at}: unknown attachment fixture {att_key!r}')
                else:
                    seen_attachments.add(att_key)
            for key in step.targets + step.focus:
                if key not in refs or chapter_key(key):
                    errors.append(f'{at}: target {key!r} not selectable in world {scenario.world}')
            if step.chapter is not None and step.chapter not in chapters:
                errors.append(f'{at}: chapter {step.chapter} missing in world {scenario.world}')
            for check in step.expect.checks:
                if check.type not in CHECKS:
                    errors.append(f'{at}: unknown check {check.type}')
                if check.type in _ATTACHMENT_VALUE_CHECKS and isinstance(check.value, str) and check.value:
                    if check.value not in ATTACHMENT_SPECS:
                        errors.append(f'{at}: check {check.type} unknown attachment key {check.value!r}')
                    elif check.value not in seen_attachments:
                        errors.append(f'{at}: check {check.type} attachment {check.value!r} was not uploaded in this conversation')
                for key in check.refs:
                    if key not in refs:
                        errors.append(f'{at}: check {check.type} ref {key!r} missing in world {scenario.world}')
                if isinstance(check.chapters, list) and index == 1:
                    missing = [n for n in check.chapters if n not in chapters]
                    if missing and check.type not in _NEW_CHAPTER_CHECKS:
                        errors.append(f'{at}: check {check.type} chapters {missing} missing in world {scenario.world}')
    return errors


if __name__ == '__main__':
    loaded = load_catalog()
    problems = catalog_errors(loaded)
    print(f'{len(loaded)} scenarios, {sum(len(s.steps) for s in loaded)} steps, {len(problems)} errors')
    for problem in problems:
        print(' -', problem)
    sys.exit(1 if problems else 0)
