"""写事务看门狗：持锁过久必须留下可定位的日志，正常事务不能刷屏。"""

import asyncio
import logging

import pytest

from models.novel import Novel
import services.creation_objects as objects


@pytest.mark.asyncio
async def test_long_write_hold_reports_the_holder(monkeypatch, caplog):
    monkeypatch.setattr(objects, "WRITE_HOLD_WARN_SECONDS", 0.01)
    novel = await Novel.create(name="持锁观测")
    with caplog.at_level(logging.WARNING, logger=objects.__name__):
        async with objects.project_write(novel.id):
            await asyncio.sleep(0.05)
    assert any("持锁超过" in record.message for record in caplog.records)


@pytest.mark.asyncio
async def test_normal_write_does_not_log(monkeypatch, caplog):
    monkeypatch.setattr(objects, "WRITE_HOLD_WARN_SECONDS", 5)
    novel = await Novel.create(name="正常写")
    with caplog.at_level(logging.WARNING, logger=objects.__name__):
        async with objects.project_write(novel.id):
            pass
    assert not any("持锁超过" in record.message for record in caplog.records)
