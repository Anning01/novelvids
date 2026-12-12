import { expect,it } from 'vitest'
import { presetPatch,presetSelected,presetSwatchStyle,subtitleAppearance,subtitleBlockWidth } from './subtitleStyle'
import { editorFixture } from './fixtures'
import { addSubtitle,changeClip,subtitleLines } from './model'
import type { SubtitleClip,SubtitlePreset } from './types'

it('scales round-join dual-color outlines and 3D shadows proportionally with font_size and canvas height',()=>{
 const [document,id]=addSubtitle(editorFixture().document,0,'Line one\nTwo')
 const clip={...document.clips.find(clip=>clip.id===id),bold:true,italic:true,underline:true,letter_spacing:6,line_spacing:12,align:'right',opacity:.5,stroke_color:'#ff244a',stroke_width:6,shadow:0} as SubtitleClip
 const at42=subtitleAppearance(clip,540)
 expect(at42).toMatchObject({fontWeight:700,fontStyle:'italic',textDecoration:'underline',letterSpacing:'3px',lineHeight:'31.2px',textAlign:'right',opacity:.5,WebkitTextStroke:'1.5px #ff244a',outlineOffset:'5px'})
 expect(String(at42.textShadow)).toContain('3px 0px 0px #ff244a')

 const largeClip={...clip,font_size:84} as SubtitleClip
 const at84=subtitleAppearance(largeClip,540)
 expect(at84).toMatchObject({fontSize:'42px',WebkitTextStroke:'3px #ff244a',outlineOffset:'8px'})
 expect(String(at84.textShadow)).toContain('6px 0px 0px #ff244a')

 const popClip={...clip,stroke_color:'#1d4ed8',stroke_width:3,shadow:5,shadow_color:'#3b82f6'} as SubtitleClip
 const popStyle=subtitleAppearance(popClip,540)
 expect(String(popStyle.textShadow)).toContain('#1d4ed8')
 expect(String(popStyle.textShadow)).toContain('2.5px 2.5px 0px #3b82f6')

 const boxClip={...clip,color:'#111111',background_color:'#ffd600',stroke_width:0,shadow:0} as SubtitleClip
 expect(subtitleAppearance(boxClip,540)).toMatchObject({color:'#111111',backgroundColor:'#ffd600',WebkitTextStroke:'0px transparent',textShadow:'none',boxSizing:'content-box'})
 const boxPreset:SubtitlePreset={id:'box-yellow-black',name:'黄底黑字',color:'#111111',stroke_color:'#ffd600',stroke_width:0,shadow:0,shadow_color:'#000000',background_color:'#ffd600',bold:true}
 expect(presetSwatchStyle(boxPreset)).toMatchObject({color:'#111111',backgroundColor:'#ffd600'})
 const patched=changeClip(document,id,presetPatch(boxPreset))
 expect(presetSelected(patched.clips.find(c=>c.id===id) as SubtitleClip,boxPreset)).toBe(true)
 expect(subtitleBlockWidth(clip,document,540)).toBeGreaterThan(80)
 for(const patch of [{opacity:1.1},{letter_spacing:-6},{line_spacing:101},{stroke_color:'red;other'},{shadow_color:'bad'},{background_color:'#123'}])expect(()=>changeClip(document,id,patch)).toThrow()
})

it('includes letter spacing when wrapping lines',()=>{
 const [document,id]=addSubtitle(editorFixture().document,0,'你好世界你好')
 const clip={...document.clips.find(clip=>clip.id===id),font_size:30,letter_spacing:20} as SubtitleClip
 expect(subtitleLines(clip,{...document,width:100,height:1080})).toBe('你好\n世界\n你好')
})
