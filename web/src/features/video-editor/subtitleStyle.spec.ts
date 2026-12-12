import { expect,it } from 'vitest'
import { presetPatch,presetSelected,presetSwatchFilter,presetSwatchStyle,subtitleAppearance,subtitleBlockWidth,subtitleVectorSpec } from './subtitleStyle'
import { editorFixture } from './fixtures'
import { addSubtitle,changeClip,subtitleLines } from './model'
import type { SubtitleClip,SubtitlePreset } from './types'

it('computes vector round-join SVG strokes and 3D shadows scaled proportionally with font_size and canvas height',()=>{
 const [document,id]=addSubtitle(editorFixture().document,0,'Line one\nTwo')
 const clip={...document.clips.find(clip=>clip.id===id),bold:true,italic:true,underline:true,letter_spacing:6,line_spacing:12,align:'right',opacity:.5,stroke_color:'#ff244a',stroke_width:6,shadow:0} as SubtitleClip
 expect(subtitleAppearance(clip,540)).toMatchObject({fontWeight:700,fontStyle:'italic',textDecoration:'underline',letterSpacing:'3px',lineHeight:'31.2px',textAlign:'right',opacity:.5,WebkitTextStroke:'0px transparent',textShadow:'none',outlineOffset:'5px'})
 const vec42=subtitleVectorSpec(clip,document,540)
 expect(vec42).toMatchObject({anchor:'end',anchorX:'100%',fill:'#ffffff',stroke:'#ff244a',strokeWidth:6,filter:'none',lines:['Line one','Two']})

 const largeClip={...clip,font_size:84} as SubtitleClip
 expect(subtitleAppearance(largeClip,540)).toMatchObject({fontSize:'42px',outlineOffset:'8px'})
 const vec84=subtitleVectorSpec(largeClip,document,540)
 expect(vec84.strokeWidth).toBe(12)

 const popClip={...clip,stroke_color:'#1d4ed8',stroke_width:3,shadow:5,shadow_color:'#3b82f6'} as SubtitleClip
 const popVec=subtitleVectorSpec(popClip,document,540)
 expect(popVec.stroke).toBe('#1d4ed8')
 expect(popVec.strokeWidth).toBe(3)
 expect(popVec.filter).toContain('drop-shadow(')
 expect(popVec.filter).toContain('#3b82f6')

 const boxClip={...clip,color:'#111111',background_color:'#ffd600',stroke_width:0,shadow:0} as SubtitleClip
 expect(subtitleAppearance(boxClip,540)).toMatchObject({color:'#111111',backgroundColor:'#ffd600',WebkitTextStroke:'0px transparent',textShadow:'none',boxSizing:'content-box'})
 const boxPreset:SubtitlePreset={id:'box-yellow-black',name:'黄底黑字',color:'#111111',stroke_color:'#ffd600',stroke_width:0,shadow:0,shadow_color:'#000000',background_color:'#ffd600',bold:true}
 expect(presetSwatchStyle(boxPreset)).toMatchObject({color:'#111111',backgroundColor:'#ffd600'})
 expect(presetSwatchFilter(boxPreset)).toBe('none')
 const popPreset:SubtitlePreset={id:'pop-white-blue',name:'白字蓝立体影',color:'#ffffff',stroke_color:'#1d4ed8',stroke_width:3,shadow:5,shadow_color:'#3b82f6',background_color:null,bold:true}
 expect(presetSwatchFilter(popPreset)).toContain('drop-shadow(')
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
