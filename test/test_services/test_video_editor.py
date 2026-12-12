import asyncio
import io
import json
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from tortoise import Tortoise
from auth.deps import AuthContext
from models.chapter import Chapter
from models.novel import Novel
from models.scene import Scene
from models.video import Video
from models.video_edit import ChapterEditDraft
from models.ai_task import AiTask
from schemas.video_edit import EditDocument, EditSave
from services.video_editor.drafts import read_draft, save_draft
from services.video_editor.assets import editor_storage
from services.video_editor.sources import EditSources
from services.video_editor.exports import submit_export, editor_export_worker, describe_export
from services.video_editor.render import wrap_subtitle


def ffmpeg(*args):
    return subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y', *map(str, args)], check=True,
                          capture_output=True, timeout=40).stdout


@pytest.fixture
def media(tmp_path, monkeypatch):
    monkeypatch.setattr('config.settings.MEDIA_PATH', str(tmp_path/'media'))
    monkeypatch.setattr('config.settings.CHAPTER_EXPORT_PATH', str(tmp_path/'private'))
    root = tmp_path/'media'; root.mkdir()
    video = root/'red.mp4'
    ffmpeg('-f','lavfi','-i','color=c=red:s=320x180:r=24:d=2','-f','lavfi','-i',
           'sine=frequency=300:sample_rate=48000:duration=2','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-shortest',video)
    audio = tmp_path/'music.wav'
    ffmpeg('-f','lavfi','-i','sine=frequency=1000:sample_rate=48000:duration=2',audio)
    sticker = tmp_path/'sticker.png'
    ffmpeg('-f','lavfi','-i','color=c=yellow:s=16x16','-frames:v','1',sticker)
    return video, audio, sticker


async def project():
    novel = await Novel.create(name='Editor project', aspect_ratio='16:9')
    chapter = await Chapter.create(novel=novel, number=1, name='First', content='Story')
    scene = await Scene.create(chapter=chapter, sequence=1, prompt='Do not rewrite', duration=2)
    video = await Video.create(scene=scene, model_type=1, status=3, url='/media/red.mp4',
        metadata={'duration':2, 'duration_seconds':2, 'duration_source_ref':'/media/red.mp4'})
    return novel, chapter, scene, video


def video_clip(video_id, **extra):
    return {'id':'v1','type':'video','name':'First shot','start':0,'duration':2,
            'source':{'kind':'video','id':video_id}, **extra}


def test_typed_document_rejects_paths_duplicate_ids_overlap_and_nonfinite_numbers():
    valid = video_clip(1)
    for document in [
        {'clips': [{**valid, 'source': {'kind':'video','id':1,'path':'/etc/passwd'}}]},
        {'clips':[valid,valid]}, {'clips':[valid,{**valid,'id':'v2','start':1}]},
        {'clips':[{**valid,'speed':float('nan')}]}, {'width':3840,'height':3840},
        {'clips':[{'id':'s','type':'subtitle','start':0,'duration':1,'text':'x','color':'red;movie=x'}]},
    ]:
        with pytest.raises(ValidationError): EditDocument.model_validate(document)
    snap = EditDocument(clips=[{**valid, 'start':.1, 'duration':.1}])
    assert snap.clips[0].start == 2/24 and snap.clips[0].duration == 2/24


@pytest.mark.asyncio
async def test_lazy_draft_save_conflict_and_scene_history_remain_untouched():
    novel, chapter, scene, video = await project()
    ctx = AuthContext()
    value = await read_draft(chapter.id,ctx)
    assert value['revision']==0 and not await ChapterEditDraft.all().exists()
    assert value['document']['clips'][0]['source']=={'kind':'video','id':video.id}
    document = EditDocument.model_validate(value['document'])
    saved = await save_draft(chapter.id,EditSave(revision=0,document=document),ctx)
    assert saved['revision']==1
    document.clips[0].volume=.2
    with pytest.raises(HTTPException) as error:
        await save_draft(chapter.id,EditSave(revision=0,document=document),ctx)
    assert error.value.status_code==409
    await scene.refresh_from_db()
    assert scene.prompt=='Do not rewrite' and not scene.metadata
    assert await Video.all().count()==1 and not await AiTask.all().exists()
    assert (await read_draft(chapter.id,ctx))['document']['clips'][0]['volume']==1


@pytest.mark.asyncio
async def test_new_drafts_inherit_project_output_dimensions_without_ai_enhancement():
    novel, chapter, _, _ = await project()
    novel.resolution, novel.aspect_ratio = '480p', '9:16'
    await novel.save(update_fields=['resolution','aspect_ratio'])
    value=await read_draft(chapter.id,AuthContext())
    assert value['document']['width']==480 and value['document']['height']==854
    assert not await AiTask.all().exists()


@pytest.mark.asyncio
async def test_source_ids_are_scoped_and_missing_shots_block_export():
    novel, chapter, scene, video=await project()
    other=await Novel.create(name='Other')
    foreign=await Chapter.create(novel=other,number=1,name='Other',content='')
    foreign_scene=await Scene.create(chapter=foreign,sequence=1,duration=2)
    foreign_video=await Video.create(scene=foreign_scene,model_type=1,status=3,url='/media/secret.mp4')
    with pytest.raises(HTTPException) as error:
        await save_draft(chapter.id,EditSave(revision=0,document=EditDocument(clips=[video_clip(foreign_video.id)])),AuthContext())
    assert error.value.status_code==404
    missing=EditDocument(clips=[{**video_clip(video.id),'source':{'kind':'missing','id':scene.id}}])
    await save_draft(chapter.id,EditSave(revision=0,document=missing),AuthContext())
    with pytest.raises(HTTPException) as error:
        await submit_export(chapter.id,1,AuthContext())
    assert error.value.status_code==422 and not await AiTask.all().exists()


@pytest.mark.asyncio
async def test_actual_upload_render_and_idempotent_export_have_no_model_billing(media, monkeypatch):
    import array, math
    from models.usage_record import ModelUsageRecord
    novel,chapter,scene,video=await project()
    music=await editor_storage.import_file(chapter,UploadFile(filename='music.wav',file=io.BytesIO(media[1].read_bytes())),'audio',AuthContext())
    sticker=await editor_storage.import_file(chapter,UploadFile(filename='sticker.png',file=io.BytesIO(media[2].read_bytes())),'sticker',AuthContext())
    document=EditDocument(width=320,height=180,clips=[
        video_clip(video.id,volume=0),
        {'id':'a','type':'audio','name':'Music','source':music['source'],'start':.5,'duration':1.5,'volume':.5},
        {'id':'s','type':'subtitle','start':.5,'duration':1,'text':"修仙 Hello %{text}",'font_size':90},
        {'id':'i','type':'sticker','source':sticker['source'],'start':.5,'duration':1,'x':75,'y':25},
    ])
    await save_draft(chapter.id,EditSave(revision=0,document=document),AuthContext())
    row=await submit_export(chapter.id,1,AuthContext())
    replay=await submit_export(chapter.id,1,AuthContext())
    assert replay.id==row.id and await AiTask.all().count()==1
    await asyncio.gather(editor_export_worker.execute(row.id),editor_export_worker.execute(row.id))
    result=await describe_export(row)
    task=await AiTask.get(id=row.task_id)
    assert task.status==3,task.error_message
    await row.refresh_from_db()
    assert row.output_probe['width']==320 and row.output_probe['height']==180
    assert abs(float(row.output_probe['duration'])-2)<.1
    from services.video_enhancement.media import export_media
    output=export_media.local_path(row.media_ref)
    def color(at):
        data=ffmpeg('-ss',at,'-i',output,'-frames:v','1','-vf','crop=8:8:236:40','-pix_fmt','rgb24','-f','rawvideo','-')
        return [sum(data[i::3])/len(data[i::3]) for i in range(3)]
    before,during=color(.1),color(.8)
    assert before[0]>180 and before[1]<80
    assert during[0]>180 and during[1]>180  # Yellow sticker actually reaches the encoded video.
    data=ffmpeg('-i',output,'-vn','-f','f32le','-ac','1','-ar','8000','-')
    samples=array.array('f',data)
    def rms(begin,end): return math.sqrt(sum(v*v for v in samples[int(begin*8000):int(end*8000)])/int((end-begin)*8000))
    assert rms(.1,.3)<.002 and rms(.8,1.0)>.01
    assert not await ModelUsageRecord.all().exists()
    assert media[0].is_file() and (await Scene.get(id=scene.id)).prompt=='Do not rewrite'
    assert (await submit_export(chapter.id,1,AuthContext())).id==row.id


@pytest.mark.asyncio
async def test_cancelled_job_cannot_publish_and_expired_leases_recover(media):
    from datetime import datetime,timedelta,timezone
    from models.chapter_export import ChapterExport
    _,chapter,_,video=await project()
    await save_draft(chapter.id,EditSave(revision=0,document=EditDocument(clips=[video_clip(video.id)])),AuthContext())
    row=await submit_export(chapter.id,1,AuthContext())
    await AiTask.filter(id=row.task_id).update(status=5)
    await editor_export_worker.execute(row.id)
    assert not (await ChapterExport.get(id=row.id)).media_ref
    await submit_export(chapter.id,1,AuthContext())
    await ChapterExport.filter(id=row.id).update(collection_lease_until=datetime.now(timezone.utc)-timedelta(seconds=1))
    await editor_export_worker.execute(row.id)
    assert (await AiTask.get(id=row.task_id)).status==3


@pytest.mark.asyncio
async def test_multi_clip_export_has_continuous_audio_timestamps_and_expected_duration(media):
    _, chapter, _, video = await project()
    document=EditDocument(width=320,height=180,clips=[video_clip(video.id),
        video_clip(video.id,id='v2',start=2),
        {'id':'sub','type':'subtitle','start':0,'duration':4,'text':'Two clips / 两个镜头'}])
    await save_draft(chapter.id,EditSave(revision=0,document=document),AuthContext())
    row=await submit_export(chapter.id,1,AuthContext())
    await editor_export_worker.execute(row.id)
    task=await AiTask.get(id=row.task_id)
    assert task.status==3, task.error_message
    await row.refresh_from_db()
    assert abs(float(row.output_probe['duration'])-4)<.1
    from services.video_enhancement.media import export_media
    path=export_media.local_path(row.media_ref)
    ffmpeg('-xerror','-i',path,'-f','null','-')


@pytest.mark.asyncio
async def test_cover_then_zoom_out_matches_preview_framing(media):
    _,chapter,_,video=await project()
    document=EditDocument(width=180,height=320,clips=[video_clip(video.id,fit='cover',scale=.5)])
    await save_draft(chapter.id,EditSave(revision=0,document=document),AuthContext())
    row=await submit_export(chapter.id,1,AuthContext())
    await editor_export_worker.execute(row.id)
    assert (await AiTask.get(id=row.task_id)).status==3
    await row.refresh_from_db()
    from services.video_enhancement.media import export_media
    output=export_media.local_path(row.media_ref)
    def pixel(x):
        data=ffmpeg('-ss','0.5','-i',output,'-frames:v','1','-vf',f'crop=4:4:{x}:158','-pix_fmt','rgb24','-f','rawvideo','-')
        return [sum(data[i::3])/len(data[i::3]) for i in range(3)]
    assert max(pixel(10))<20  # A shrunken viewport has black padding at the left.
    assert pixel(88)[0]>180


def test_subtitle_wrap_is_plain_text_and_preserves_explicit_lines():
    assert wrap_subtitle('你好世界\nHello',100,20)=='你好世界\nHello'
    assert wrap_subtitle('你好世界你好',100,20)=='你好世界\n你好'


@pytest.mark.asyncio
async def test_editor_schema_is_additive_repeatable_and_keeps_existing_rows():
    from services.schema_compat import ensure_video_editor_schema
    _,chapter,_,_=await project()
    draft=await ChapterEditDraft.create(chapter=chapter,document={'version':1,'clips':[]})
    await ensure_video_editor_schema(); await ensure_video_editor_schema()
    assert (await ChapterEditDraft.get(id=draft.id)).document=={'version':1,'clips':[]}
    assert await Scene.all().count()==1 and await Video.all().count()==1


@pytest.mark.asyncio
async def test_worker_discovers_queued_jobs_and_keeps_running_after_user_cancels(monkeypatch):
    from services.video_editor.exports import EditorExportWorker
    from controllers.ai_task import ai_task_controller
    _,chapter,_,video=await project()
    await save_draft(chapter.id,EditSave(revision=0,document=EditDocument(clips=[video_clip(video.id)])),AuthContext())
    row=await submit_export(chapter.id,1,AuthContext())
    worker=EditorExportWorker()
    entered=asyncio.Event()
    async def render(_row,cancelled,progress):
        entered.set()
        while not await cancelled(): await asyncio.sleep(.01)
        raise asyncio.CancelledError
    monkeypatch.setattr(worker,'render',render)
    await worker.start()
    try:
        await asyncio.wait_for(entered.wait(),3)
        await ai_task_controller.cancel(row.task_id)
        await asyncio.sleep(1.2)
        assert not worker.loop_task.done()
        assert (await AiTask.get(id=row.task_id)).status==5
    finally:
        await worker.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize('use_oss,lease_replaced', [(False, False), (True, False), (False, True)])
async def test_stopped_export_storage_discards_its_video_and_cover(media, monkeypatch, use_oss, lease_replaced):
    from types import SimpleNamespace
    from uuid import uuid4
    from config import settings
    from controllers.ai_task import ai_task_controller
    from models.chapter_export import ChapterExport
    from services.video_editor.exports import EditorExportWorker
    from services.video_enhancement.media import export_media

    objects = {}

    async def put(ref, path, content_type):
        objects[ref] = path.read_bytes()

    async def delete(ref):
        objects.pop(ref, None)

    monkeypatch.setattr('services.video_enhancement.media.oss', SimpleNamespace(enabled=use_oss, delete=delete))
    if use_oss:
        monkeypatch.setattr(export_media, 'put', put)
    _, chapter, _, video = await project()
    document = EditDocument(width=320, height=180, clips=[video_clip(video.id)])
    await save_draft(chapter.id, EditSave(revision=0, document=document), AuthContext())
    row = await submit_export(chapter.id, 1, AuthContext())
    wrote_video, release = asyncio.Event(), asyncio.Event()
    original = export_media.store

    async def paused_store(ref, path):
        await original(ref, path)
        if ref.endswith('.mp4'):
            wrote_video.set()
            await release.wait()

    monkeypatch.setattr(export_media, 'store', paused_store)
    worker = EditorExportWorker()
    running = asyncio.create_task(worker.execute(row.id))
    next_owner = None
    try:
        await asyncio.wait_for(wrote_video.wait(), timeout=15)
        if lease_replaced:
            next_owner = uuid4()
            await ChapterExport.filter(id=row.id).update(collection_owner=next_owner)
        else:
            await asyncio.wait_for(ai_task_controller.cancel(row.task_id), timeout=3)
    finally:
        release.set()
        await asyncio.gather(running, return_exceptions=True)

    await row.refresh_from_db()
    assert (await AiTask.get(id=row.task_id)).status == (2 if lease_replaced else 5)
    assert row.collection_owner == next_owner
    assert not row.media_ref and not row.collection_complete
    assert not objects
    directory = Path(settings.CHAPTER_EXPORT_PATH) / str(row.id)
    assert not any(path.is_file() for path in directory.rglob('*'))


def test_legacy_subtitle_position_defaults_and_coordinate_validation():
    legacy={'id':'caption','type':'subtitle','start':0,'duration':1,'text':'Legacy'}
    value=EditDocument(clips=[legacy])
    assert value.clips[0].x == 50 and value.clips[0].bottom == 10
    moved=EditDocument(clips=[{**legacy,'x':25,'bottom':95}])
    assert moved.clips[0].x == 25 and moved.clips[0].bottom == 95
    for patch in ({'x':-1},{'x':101},{'x':float('nan')},{'bottom':101}):
        with pytest.raises(ValidationError): EditDocument(clips=[{**legacy,**patch}])


def test_extended_controls_preserve_legacy_defaults_and_reject_invalid_values():
    old=EditDocument(clips=[video_clip(1),{'id':'a','type':'audio','source':{'kind':'asset','id':1},'start':0,'duration':1}])
    assert old.clips[0].rotation == 0 and old.clips[1].volume == 1
    for patch in ({'speed':.1,'volume':.1,'rotation':-180},{'speed':20,'volume':10,'rotation':180}):
        assert EditDocument(clips=[video_clip(1,**patch)]).clips[0].speed == patch['speed']
    assert EditDocument(clips=[video_clip(1,duration=1/24,speed=20)]).clips[0].duration == 1/24
    for patch in ({'speed':.09},{'speed':20.01},{'volume':10.01},{'rotation':181},{'rotation':float('nan')}):
        with pytest.raises(ValidationError): EditDocument(clips=[video_clip(1,**patch)])


@pytest.mark.asyncio
async def test_overlay_position_defaults_survive_save_and_repeated_initialization():
    _,chapter,_,_=await project()
    legacy={'version':1,'clips':[{'id':'legacy','type':'subtitle','start':0,'duration':1,'text':'Original','bottom':10}]}
    draft=await ChapterEditDraft.create(chapter=chapter,document=legacy)
    from services.schema_compat import ensure_video_editor_schema
    for _ in range(2):
        await Tortoise.generate_schemas(safe=True)
        await ensure_video_editor_schema()
        assert (await ChapterEditDraft.get(id=draft.id)).document == legacy
        assert (await read_draft(chapter.id,AuthContext()))['document']['clips'][0]['x'] == 50
    value=EditDocument.model_validate(legacy)
    value.clips[0].x=25;value.clips[0].bottom=60
    await save_draft(chapter.id,EditSave(revision=draft.revision,document=value),AuthContext())
    reloaded=(await read_draft(chapter.id,AuthContext()))['document']['clips'][0]
    assert reloaded['x'] == 25 and reloaded['bottom'] == 60


@pytest.mark.asyncio
@pytest.mark.parametrize('speed,rotation',[(.1,0),(20,90)])
async def test_real_render_extended_speed_rotation_gain_and_subtitle_coordinates(media,speed,rotation):
    from services.video_editor.render import EditRenderer
    import array,math
    async def no_cancel(): return False
    renderer=EditRenderer(cancelled=no_cancel,progress=AsyncMock())
    value=EditDocument(width=320,height=180,clips=[video_clip(1,duration=min(.5,2/speed),speed=speed,rotation=rotation,volume=2)])
    clip=value.clips[0]
    output=media[1].parent/f'speed-{speed}.mp4'
    await renderer.segment(clip,value,(media[0],{'has_audio':True}),output,output.parent)
    info=ffmpeg('-ss','0.04','-i',output,'-frames:v','1','-vf','crop=4:4:4:88','-pix_fmt','rgb24','-f','rawvideo','-')
    assert (max(info)<25) if rotation==90 else (sum(info[0::3])/len(info[0::3])>180)
    audio=array.array('f',ffmpeg('-i',output,'-vn','-f','f32le','-ac','1','-ar','8000','-'))
    assert math.sqrt(sum(sample*sample for sample in audio)/len(audio))>.05


@pytest.mark.asyncio
async def test_exported_subtitle_uses_dragged_horizontal_and_vertical_position(tmp_path):
    from services.video_editor.render import EditRenderer
    async def no_cancel(): return False
    renderer=EditRenderer(cancelled=no_cancel,progress=AsyncMock())
    document=EditDocument(width=320,height=180,clips=[{'id':'s','type':'subtitle','start':0,'duration':1,'text':'XXXX','font_size':90,'x':25,'bottom':70}])
    output=await renderer.render(document,{},tmp_path)
    pixels=ffmpeg('-ss','0.5','-i',output,'-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','-')
    white=[(i//3%320,i//3//320) for i in range(0,len(pixels),3) if min(pixels[i:i+3])>180]
    assert white
    assert 60<sum(x for x,y in white)/len(white)<100
    assert 25<sum(y for x,y in white)/len(white)<60


def test_sticker_transform_defaults_and_validation():
    from schemas.video_edit import StickerClip
    raw={'id':'sticker','type':'sticker','start':0,'duration':1,'source':{'kind':'asset','id':1}}
    old=StickerClip.model_validate(raw)
    assert old.rotation==0 and old.lock_aspect and old.scale_y is None
    moved=StickerClip.model_validate({**raw,'scale':2,'scale_y':.5,'rotation':90,'lock_aspect':False})
    assert moved.rotation==90 and moved.scale_y==.5
    for patch in ({'rotation':181},{'rotation':float('nan')},{'scale_y':0},{'scale_y':4.1}):
        with pytest.raises(ValidationError):StickerClip.model_validate({**raw,**patch})


@pytest.mark.asyncio
async def test_sticker_stretch_rotation_and_opacity_survive_draft_save_and_render(media):
    from services.video_enhancement.media import export_media
    _,chapter,_,video=await project()
    ffmpeg('-f','lavfi','-i','color=c=yellow:s=16x8','-frames:v','1',media[2])
    sticker=await editor_storage.import_file(chapter,UploadFile(filename='rect.png',file=io.BytesIO(media[2].read_bytes())),'sticker',AuthContext())
    document=EditDocument(width=320,height=180,clips=[video_clip(video.id),
        {'id':'i','type':'sticker','source':sticker['source'],'start':.5,'duration':1,'x':50,'y':50,'scale':1,'scale_y':.5,'lock_aspect':False,'rotation':90,'opacity':1}])
    saved=await save_draft(chapter.id,EditSave(revision=0,document=document),AuthContext())
    from services.schema_compat import ensure_video_editor_schema
    for _ in range(2):
        await Tortoise.generate_schemas(safe=True)
        await ensure_video_editor_schema()
        value=(await read_draft(chapter.id,AuthContext()))['document']['clips'][1]
        assert value['rotation']==90 and value['scale_y']==.5 and not value['lock_aspect']
    row=await submit_export(chapter.id,saved['revision'],AuthContext())
    await editor_export_worker.execute(row.id)
    task=await AiTask.get(id=row.task_id)
    assert task.status==3,task.error_message
    await row.refresh_from_db()
    output=export_media.local_path(row.media_ref)
    def pixel(x,y):
        data=ffmpeg('-ss','0.8','-i',output,'-frames:v','1','-vf',f'crop=4:4:{x}:{y}','-pix_fmt','rgb24','-f','rawvideo','-')
        return [sum(data[i::3])/len(data[i::3]) for i in range(3)]
    assert pixel(158,55)[1]>180  # A tall, narrow sticker after stretching and rotation.
    assert pixel(125,88)[1]<80
    assert pixel(188,55)[0]>180 and pixel(188,55)[1]<80  # Transparent rotation corners retain the video.


@pytest.mark.asyncio
async def test_export_concatenates_short_fast_segment_with_following_gap(media, tmp_path):
    from services.video_editor.render import EditRenderer

    async def cancelled():
        return False

    document = EditDocument(width=320, height=180, clips=[
        video_clip(1, duration=.1, speed=20),
        {'id': 'subtitle', 'type': 'subtitle', 'start': 0, 'duration': 1, 'text': '字幕'},
    ])
    directory = tmp_path / 'short-segment'
    directory.mkdir()
    renderer = EditRenderer(cancelled=cancelled, progress=AsyncMock())
    output = await renderer.render(document, {'video:1': (media[0], {'has_audio': True})}, directory)
    ffmpeg('-xerror', '-i', output, '-f', 'null', '-')
    duration = subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_entries', 'format=duration',
        '-of', 'default=noprint_wrappers=1:nokey=1', str(output),
    ], text=True)
    assert float(duration) == pytest.approx(1, abs=.1)


@pytest.mark.asyncio
async def test_legacy_video_gaps_close_in_preview_save_and_new_exports_without_rewriting_on_startup(media):
    from services.schema_compat import ensure_video_editor_schema

    _, chapter, _, video = await project()
    ctx = AuthContext()
    legacy = EditDocument(clips=[
        video_clip(video.id, start=1),
        video_clip(video.id, id='v2', start=5),
        {'id': 's', 'type': 'subtitle', 'start': 3, 'duration': 1, 'text': 'Caption'},
    ]).model_dump(mode='json')
    row = await ChapterEditDraft.create(chapter=chapter, revision=1, document=legacy)
    for _ in range(2):
        await Tortoise.generate_schemas(safe=True)
        await ensure_video_editor_schema()
        assert (await ChapterEditDraft.get(id=row.id)).document == legacy
    preview = await read_draft(chapter.id, ctx)
    assert [clip['start'] for clip in preview['document']['clips']] == [0, 2, 3]
    exported = await submit_export(chapter.id, 1, ctx)
    assert exported.recipe['document'] == preview['document']
    assert (await ChapterEditDraft.get(id=row.id)).document == legacy
    saved = await save_draft(chapter.id, EditSave(revision=1, document=EditDocument.model_validate(legacy)), ctx)
    assert saved['document'] == preview['document']


@pytest.mark.asyncio
async def test_retimed_clip_uses_saved_source_endpoint_for_validation_and_export(media):
    _, chapter, _, video = await project()
    legacy = EditDocument(clips=[video_clip(video.id, duration=2)]).model_dump(mode='json')
    legacy['clips'][0].pop('trim_out', None)
    row = await ChapterEditDraft.create(chapter=chapter, revision=1, document=legacy)
    from services.schema_compat import ensure_video_editor_schema
    for _ in range(2):
        await Tortoise.generate_schemas(safe=True)
        await ensure_video_editor_schema()
        assert (await ChapterEditDraft.get(id=row.id)).document == legacy
    # One output frame at 20× would otherwise imply 0.83 seconds of source time.
    video.metadata = {'duration': .5}
    await video.save(update_fields=['metadata'])
    retimed = EditDocument(clips=[video_clip(video.id, duration=1/24, speed=20, trim_out=.5)])
    saved = await save_draft(chapter.id, EditSave(revision=1, document=retimed), AuthContext())
    assert saved['document']['clips'][0]['trim_out'] == .5
    draft = await read_draft(chapter.id, AuthContext())
    assert draft['document'] == saved['document']
    exported = await submit_export(chapter.id, saved['revision'], AuthContext())
    await editor_export_worker.execute(exported.id)
    task = await AiTask.get(id=exported.task_id)
    assert task.status == 3, task.error_message
    await exported.refresh_from_db()
    assert float(exported.output_probe['duration']) == pytest.approx(1/24, abs=.05)


def test_explicit_video_source_range_rejects_invalid_endpoints():
    with pytest.raises(ValidationError):
        EditDocument(clips=[video_clip(1, trim_in=.5, trim_out=.25)])
    with pytest.raises(ValidationError):
        EditDocument(clips=[video_clip(1, duration=1, trim_out=5)])


@pytest.mark.asyncio
async def test_measured_duration_keeps_tail_audio_in_initial_timeline_and_export(media):
    import array
    from services.video.reference_media import _probe
    novel, chapter, scene, video = await project()
    scene.duration = 1
    await scene.save(update_fields=['duration'])
    video.metadata = {'duration': 1, 'model_name': 'Keep requested duration for accounting'}
    await video.save(update_fields=['metadata'])
    from services.video.duration import generated_video_duration
    await generated_video_duration(video)  # Completion/background preparation, not the page read.
    value = await read_draft(chapter.id, AuthContext())
    assert value['media'][0]['duration'] == pytest.approx(2, abs=.05)
    assert value['document']['clips'][0]['duration'] == 2
    await video.refresh_from_db()
    assert video.metadata['duration'] == 1
    assert video.metadata['duration_seconds'] == pytest.approx(2, abs=.05)
    assert video.metadata['model_name'] == 'Keep requested duration for accounting'
    document = EditDocument.model_validate({**value['document'], 'width': 320, 'height': 180})
    saved = await save_draft(chapter.id, EditSave(revision=0, document=document), AuthContext())
    export = await submit_export(chapter.id, saved['revision'], AuthContext())
    await editor_export_worker.execute(export.id)
    await export.refresh_from_db()
    from services.video_enhancement.media import export_media
    async with export_media.materialize(export.media_ref) as rendered:
        assert float(_probe(rendered)['format']['duration']) == pytest.approx(2, abs=.1)
        samples = array.array('h', ffmpeg('-ss', '1.4', '-i', rendered, '-t', '0.4', '-vn', '-ac', '1', '-f', 's16le', '-'))
        assert samples and max(abs(sample) for sample in samples) > 500


@pytest.mark.asyncio
async def test_duration_probe_is_cached_but_never_overwrites_an_authored_trim(media, monkeypatch):
    from services.video import duration as duration_service
    _, chapter, _, video = await project()
    video.metadata = {'duration': 1}
    await video.save(update_fields=['metadata'])
    calls = []
    original = duration_service.measure_video_duration
    def measure(path):
        calls.append(path)
        return original(path)
    monkeypatch.setattr(duration_service, 'measure_video_duration', measure)
    document = EditDocument(clips=[video_clip(video.id, duration=.5, trim_in=.5, trim_out=1)])
    await ChapterEditDraft.create(chapter=chapter, revision=1, document=document.model_dump(mode='json'))
    from services.video.duration import generated_video_duration
    for _ in range(2):
        await generated_video_duration(video)
        value = await read_draft(chapter.id, AuthContext())
        assert value['media'][0]['duration'] == pytest.approx(2, abs=.05)
        assert value['document']['clips'][0]['duration'] == .5
        assert value['document']['clips'][0]['trim_out'] == 1
    assert len(calls) == 1
    assert (await ChapterEditDraft.get(chapter=chapter)).revision == 1


@pytest.mark.asyncio
async def test_changed_video_source_invalidates_measured_duration_cache(media):
    _, chapter, _, video = await project()
    ffmpeg('-i', media[0], '-t', '1', '-c', 'copy', media[0].with_name('short.mp4'))
    video.url = '/media/short.mp4'
    await video.save(update_fields=['url'])
    from services.video.duration import generated_video_duration
    await generated_video_duration(video)
    value = await read_draft(chapter.id, AuthContext())
    assert value['media'][0]['duration'] == pytest.approx(1, abs=.1)
    await video.refresh_from_db()
    assert video.metadata['duration_source_ref'] == '/media/short.mp4'


@pytest.mark.asyncio
async def test_opening_editor_never_downloads_or_probes_uncached_legacy_videos(monkeypatch):
    _, chapter, scene, video = await project()
    video.metadata = {'duration': 6}
    await video.save(update_fields=['metadata'])
    probe = AsyncMock(side_effect=AssertionError('Page reads must not probe media'))
    monkeypatch.setattr('services.video.duration.generated_video_duration', probe)
    monkeypatch.setattr(editor_storage, 'materialize', probe)
    value = await read_draft(chapter.id, AuthContext())
    assert value['media'][0]['duration'] == 6
    assert value['document']['clips'][0]['duration'] == 6
    probe.assert_not_called()
    # Preserve already measured durations without touching original media.
    video.metadata = {'duration': 6, 'duration_seconds': 158 / 24, 'duration_source_ref': video.url}
    await video.save(update_fields=['metadata'])
    value = await read_draft(chapter.id, AuthContext())
    assert value['document']['clips'][0]['duration'] == 158 / 24
    probe.assert_not_called()


@pytest.mark.asyncio
async def test_export_preserves_frame_aligned_segments_with_shorter_source_streams(tmp_path):
    from services.video_editor.render import EditRenderer
    from services.video_enhancement.media import inspect_media

    source = tmp_path / 'source.mp4'
    # Generated clips can have 30 fps video and slightly longer audio/container duration.
    ffmpeg('-f', 'lavfi', '-i', 'color=c=red:s=320x180:r=30:d=2',
           '-f', 'lavfi', '-i', 'sine=frequency=300:sample_rate=48000:duration=2.03',
           '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', source)
    duration = 49 / 24
    document = EditDocument(width=320, height=180, fps=24, clips=[
        video_clip(1, id=f'v{i}', start=i * duration, duration=duration)
        for i in range(9)
    ])
    renderer = EditRenderer(cancelled=AsyncMock(return_value=False), progress=AsyncMock())
    output = await renderer.render(document, {'video:1': (source, {'has_audio': True})}, tmp_path)
    actual = inspect_media(output)
    assert float(actual.duration) == pytest.approx(9 * duration, abs=1 / 24)
    assert float(actual.fps) == pytest.approx(24, abs=.01)
    raw = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
        'stream=nb_frames', '-of', 'json', str(output),
    ]))
    assert int(raw['streams'][0]['nb_frames']) == 9 * 49


@pytest.mark.asyncio
async def test_partial_export_skips_missing_shots_compacts_overlays_clamps_bgm_and_preserves_placeholders(media):
    novel, chapter, first_scene, first_video = await project()
    extra_scenes = [await Scene.create(chapter=chapter, sequence=i, duration=4, prompt=f'Shot {i}') for i in range(2, 14)]
    all_scenes = [first_scene, *extra_scenes]
    second_video = await Video.create(scene=all_scenes[1], model_type=1, status=3, url=first_video.url, metadata={'duration_seconds': 2})
    fourth_video = await Video.create(scene=all_scenes[3], model_type=1, status=3, url=first_video.url, metadata={'duration_seconds': 2})
    music = await editor_storage.import_file(
        chapter, UploadFile(filename='bgm.wav', file=io.BytesIO(media[1].read_bytes())), 'audio', AuthContext(),
    )
    clips = [
        video_clip(first_video.id, id='s1', start=0, duration=2),
        video_clip(second_video.id, id='s2', start=2, duration=2),
        {'id': 's3', 'type': 'video', 'name': '分镜 3', 'start': 4, 'duration': 4, 'source': {'kind': 'missing', 'id': all_scenes[2].id}},
        video_clip(fourth_video.id, id='s4', start=8, duration=2),
    ]
    cursor = 10
    for idx, sc in enumerate(all_scenes[4:], start=5):
        clips.append({'id': f's{idx}', 'type': 'video', 'name': f'分镜 {idx}', 'start': cursor, 'duration': 4, 'source': {'kind': 'missing', 'id': sc.id}})
        cursor += 4
    clips.extend([
        {'id': 'bgm', 'type': 'audio', 'name': 'BGM', 'source': music['source'], 'start': 0, 'duration': 20, 'loop': True, 'fade_in': 1.5, 'fade_out': 5},
        {'id': 'sub-on-s4', 'type': 'subtitle', 'start': 8.5, 'duration': 1, 'text': '第四镜对白'},
        {'id': 'sub-on-missing', 'type': 'subtitle', 'start': 14, 'duration': 2, 'text': '未生成镜头字幕'},
    ])
    document = EditDocument(width=320, height=180, clips=clips)
    await save_draft(chapter.id, EditSave(revision=0, document=document), AuthContext())

    row = await submit_export(chapter.id, 1, AuthContext())
    await editor_export_worker.execute(row.id)
    task = await AiTask.get(id=row.task_id)
    assert task.status == 3, task.error_message
    await row.refresh_from_db()
    assert abs(float(row.output_probe['duration']) - 6.0) < 0.12

    exported_clips = row.recipe['document']['clips']
    assert [c['id'] for c in exported_clips if c['type'] == 'video'] == ['s1', 's2', 's4']
    assert [(c['start'], c['duration']) for c in exported_clips if c['type'] == 'video'] == [(0, 2), (2, 2), (4, 2)]
    subs = [c for c in exported_clips if c['type'] == 'subtitle']
    assert len(subs) == 1 and subs[0]['id'] == 'sub-on-s4' and subs[0]['start'] == 4.5
    bgm = next(c for c in exported_clips if c['type'] == 'audio')
    assert bgm['duration'] == 6.0 and bgm['fade_out'] == 5.0

    # Saved timeline draft must still preserve all 13 shot slots (including 10 missing placeholders) for future generation sync.
    persisted = (await read_draft(chapter.id, AuthContext()))['document']['clips']
    assert len([c for c in persisted if c['type'] == 'video']) == 13
    assert len([c for c in persisted if c['type'] == 'video' and c['source']['kind'] == 'missing']) == 10


@pytest.mark.asyncio
async def test_concat_manifest_uses_explicit_lf_newlines_for_windows_ffmpeg(tmp_path, monkeypatch):
    from pathlib import Path
    from services.video_editor.render import EditRenderer

    source = tmp_path / 'source.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'color=c=blue:s=160x90:r=24:d=1',
           '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=1',
           '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', source)
    original_write_text = Path.write_text
    recorded = []

    def spy_write_text(self, data, encoding=None, errors=None, newline=None):
        if self.name == 'concat.txt':
            recorded.append({'encoding': encoding, 'newline': newline, 'data': data})
        return original_write_text(self, data, encoding=encoding, errors=errors, newline=newline)

    monkeypatch.setattr(Path, 'write_text', spy_write_text)
    document = EditDocument(width=160, height=90, fps=24, clips=[
        video_clip(1, id='v1', start=0, duration=1),
        video_clip(1, id='v2', start=1, duration=1),
    ])
    renderer = EditRenderer(cancelled=AsyncMock(return_value=False), progress=AsyncMock())
    output = await renderer.render(document, {'video:1': (source, {'has_audio': True})}, tmp_path)
    assert output.is_file()
    assert len(recorded) == 1
    assert recorded[0]['encoding'] == 'utf-8'
    assert recorded[0]['newline'] in ('\n', '')
    assert '\r' not in recorded[0]['data']
