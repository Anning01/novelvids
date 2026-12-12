import pytest
from pydantic import ValidationError

from schemas.video_edit import SubtitleClip, EditDocument, EditSave
from services.video_editor.subtitles import subtitle_styles, subtitle_ass, wrap_subtitle, escape_ass


def caption(**patch):
    return SubtitleClip(id='caption',type='subtitle',start=0,duration=1,text='文本\n字幕',**patch)


def test_twenty_four_dual_color_presets_plus_none():
    styles=subtitle_styles()
    assert len(styles)==24 and styles[0]['id']=='none'
    assert len({style['id'] for style in styles})==24
    for style in styles:
        clip=caption(**{key:value for key,value in style.items() if key not in {'id','name'}})
        assert clip.stroke_width <= 6
        if style['id'] != 'none':
            assert (
                clip.stroke_width > 0 and clip.color.lower() != clip.stroke_color.lower()
                or (clip.background_color is not None and clip.color.lower() != clip.background_color.lower())
                or (clip.shadow > 0 and clip.color.lower() != clip.shadow_color.lower())
            )
    assert caption().align=='center' and caption().opacity==1 and caption().background_color is None and caption().shadow_color=='#000000'


@pytest.mark.parametrize('patch',[{'letter_spacing':-6},{'line_spacing':101},{'opacity':1.1},{'opacity':float('nan')},{'align':'justify'},{'stroke_color':'red'},{'stroke_width':11},{'shadow_color':'blue'},{'background_color':'#12345'}])
def test_invalid_subtitle_styles_are_rejected(patch):
    with pytest.raises(ValidationError):caption(**patch)


def test_ass_layout_encodes_formatting_opacity_alignment_box_and_shadow_color():
    clip=caption(font_size=60,bold=True,italic=True,underline=True,letter_spacing=4,line_spacing=12,align='left',opacity=.5,stroke_color='#ff244a',shadow=4,shadow_color='#3b82f6')
    text=subtitle_ass(clip,1920,1080)
    assert '&H80ffffff' in text and '&H804a24ff' in text and '&H80f6823b' in text
    assert ',-1,-1,-1,0,100,100,4.00000,0,1,' in text
    events=[line for line in text.splitlines() if line.startswith('Dialogue:')]
    assert len(events)==2
    assert r'\an7' in events[0]
    assert ',804.00000)' in events[0] and ',888.00000)' in events[1]
    boxed=subtitle_ass(caption(color='#111111',background_color='#ffd600',stroke_width=0,shadow=0),1920,1080)
    assert '&H0000d6ff,&H0000d6ff' in boxed and ',0,3,8.00000,0.00000,' in boxed
    scaled=subtitle_ass(caption(font_size=84,stroke_width=6,shadow=0),1920,1080)
    assert ',0,1,12.00000,0.00000,' in scaled
    assert wrap_subtitle('你好世界你好',100,30,20)=='你好\n世界\n你好'
    escaped=escape_ass(r'{\alpha&HFF&}\Nunsafe')
    assert r'{\alpha' not in escaped and r'\Nunsafe' not in escaped


@pytest.mark.asyncio
async def test_subtitle_style_draft_roundtrip_and_old_draft_defaults():
    from test.test_services.test_video_editor import project
    from services.video_editor.drafts import read_draft,save_draft
    from models.video_edit import ChapterEditDraft
    from auth.deps import AuthContext
    from tortoise import Tortoise
    _,chapter,_,_=await project()
    legacy={'version':1,'clips':[{'id':'s','type':'subtitle','start':0,'duration':1,'text':'旧字幕','bottom':10}]}
    draft=await ChapterEditDraft.create(chapter=chapter,document=legacy)
    for _ in range(2):
        await Tortoise.generate_schemas(safe=True)
        assert (await ChapterEditDraft.get(id=draft.id)).document==legacy
        data=(await read_draft(chapter.id,AuthContext()))['document']['clips'][0]
        assert data['opacity']==1 and not data['bold'] and data['letter_spacing']==0
    clip=caption(bold=True,italic=True,underline=True,opacity=.4,letter_spacing=3,line_spacing=10,align='right')
    await save_draft(chapter.id,EditSave(revision=draft.revision,document=EditDocument(clips=[clip])),AuthContext())
    saved=(await read_draft(chapter.id,AuthContext()))['document']['clips'][0]
    assert saved['bold'] and saved['italic'] and saved['underline']
    assert saved['opacity']==.4 and saved['align']=='right' and saved['line_spacing']==10


@pytest.mark.asyncio
async def test_rendered_subtitle_opacity_and_rich_formatting_reach_encoded_frames(tmp_path):
    from services.video_editor.render import EditRenderer
    from unittest.mock import AsyncMock
    from test.test_services.test_video_editor import ffmpeg
    async def cancelled():return False
    async def pixels(name,**patch):
        directory=tmp_path/name;directory.mkdir()
        clip=SubtitleClip(id='styled',type='subtitle',start=0,duration=1,text='Rich text\n字幕',font_size=120,**patch)
        renderer=EditRenderer(cancelled=cancelled,progress=AsyncMock())
        output=await renderer.render(EditDocument(width=320,height=180,clips=[clip]),{},directory)
        return ffmpeg('-ss','0.5','-i',output,'-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','-')
    plain=await pixels('plain',stroke_width=0,shadow=0)
    styled=await pixels('styled',bold=True,underline=True,italic=True,letter_spacing=5,line_spacing=20,align='left',opacity=.5,stroke_color='#ff244a',stroke_width=3)
    boxed=await pixels('boxed',color='#111111',background_color='#ffd600',stroke_width=0,shadow=0)
    shadowed=await pixels('shadowed',color='#111111',stroke_width=0,shadow=8,shadow_color='#22c55e')
    invisible=await pixels('invisible',bold=True,underline=True,opacity=0)
    assert max(plain)>220 and max(invisible)<20
    assert 60<max(styled)<200 and max(styled[1::3])<155
    assert styled!=plain
    assert any(boxed[idx]>200 and boxed[idx+1]>180 and boxed[idx+2]<40 for idx in range(0,len(boxed),3))
    assert any(shadowed[idx]<80 and shadowed[idx+1]>150 and shadowed[idx+2]<120 for idx in range(0,len(shadowed),3))


@pytest.mark.asyncio
async def test_capabilities_publish_the_same_twenty_four_presets(client):
    from auth.deps import get_auth_context,AuthContext
    from main import app
    app.dependency_overrides[get_auth_context]=lambda:AuthContext()
    try:
        response=(await client.get('/api/video-editor/capabilities')).json()
        assert response['code']==0,response
        assert response['data']['subtitle_styles']==subtitle_styles()
    finally:
        app.dependency_overrides.pop(get_auth_context,None)

@pytest.mark.asyncio
@pytest.mark.parametrize('step', [1, 1/24])
async def test_sequential_subtitles_above_overlay_limit_can_be_saved(monkeypatch, step):
    from auth.deps import AuthContext
    from test.test_services.test_video_editor import project
    from services.video_editor.drafts import save_draft, read_draft
    monkeypatch.setattr('config.settings.VIDEO_EDITOR_MAX_OVERLAYS',1)
    _,chapter,_,_=await project()
    doc=EditDocument(clips=[SubtitleClip(id=f's{i}',type='subtitle',start=i*step,duration=step,text=f'Line {i}') for i in range(80)])
    saved=await save_draft(chapter.id,EditSave(revision=0,document=doc),AuthContext())
    assert len(saved['document']['clips'])==80
    assert len((await read_draft(chapter.id,AuthContext()))['document']['clips'])==80


@pytest.mark.asyncio
async def test_overlay_limit_counts_simultaneous_subtitles_and_stickers(monkeypatch):
    from fastapi import HTTPException
    from services.video_editor.sources import EditSources
    from schemas.video_edit import StickerClip
    monkeypatch.setattr('config.settings.VIDEO_EDITOR_MAX_OVERLAYS',2)
    clips=[SubtitleClip(id=f's{i}',type='subtitle',start=0,duration=1,text=str(i)) for i in range(2)]
    clips.append(StickerClip(id='sticker',type='sticker',start=.5,duration=1,source={'kind':'asset','id':1}))
    with pytest.raises(HTTPException) as error:
        await EditSources(1,1).validate(EditDocument(clips=clips))
    assert error.value.status_code==422

@pytest.mark.asyncio
async def test_many_subtitles_export_with_one_overlay_pass(tmp_path):
    from unittest.mock import AsyncMock
    from services.video_editor.render import EditRenderer
    from services.video_editor.subtitles import subtitle_ass_many
    clips=[SubtitleClip(id=f's{i}',type='subtitle',start=i/24,duration=1/24,text=f'Text {i}',color='#ff0000' if i%2 else '#ffffff',bold=bool(i%2)) for i in range(80)]
    script=subtitle_ass_many(clips,320,180)
    assert len([line for line in script.splitlines() if line.startswith('Style: ')])==80
    assert script.count('Dialogue: ')==80
    assert 'Text0' in script and 'Text79' in script
    renderer=EditRenderer(cancelled=AsyncMock(return_value=False),progress=AsyncMock())
    renderer.command=AsyncMock(wraps=renderer.command)
    output=await renderer.render(EditDocument(width=320,height=180,clips=clips),{},tmp_path)
    assert output.is_file()
    passes=[call for call in renderer.command.call_args_list if str(call.args[0][-1]).split('/')[-1].startswith('overlay-')]
    assert len(passes)==1
