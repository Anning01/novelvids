import { tr } from '@/i18n'

const TOOL_LABELS: Record<string, { operation: string; progress: string }> = {
  read_storyboard_sheet: {operation:'读取线稿与历史',progress:'正在读取线稿与历史'},
  edit_storyboard_sheet: {operation:'提交线稿修改',progress:'正在提交线稿修改'},
  modify_creation_image: {operation:'带原图参考修改画面',progress:'正在提交画面修改'},
  remember_creation_constraints: { operation: '保存创作要求', progress: '正在保存创作要求' },
  link_scene_references: { operation: '引用已有设定与形态', progress: '正在引用已有设定与形态' },
  read_episode_script: {operation:'读取本集剧本',progress:'正在读取本集剧本'},
  read_uploaded_attachment: {operation:'读取上传文档',progress:'正在读取上传文档'},
  import_uploaded_document: {operation:'导入上传剧本与章节',progress:'正在导入上传剧本与章节'},
  read_story_memory: {operation:'读取故事记忆',progress:'正在读取故事记忆'},
  create_episode: {operation:'新建分集与剧本',progress:'正在新建分集与剧本'},
  revise_episode_script: {operation:'保存本集剧本',progress:'正在保存本集剧本'},
  update_project_profile: {operation:'更新项目大纲与设定',progress:'正在更新项目大纲与设定'},
  read_file: { operation: '读取创作资料', progress: '正在读取创作资料' },
  read_skill: { operation: '读取创作规范', progress: '正在读取创作规范' },
  list_available_skills: { operation: '查看创作技能', progress: '正在查看创作技能' },
  get_production_context: { operation: '查看生成能力和进度', progress: '正在查看生成能力和进度' },
  submit_production: { operation: '提交生成任务', progress: '正在提交生成任务' },
  read_creation_history: { operation: '回查对话历史', progress: '正在回查对话历史' },
  get_creation_context: { operation: '读取创作上下文', progress: '正在读取创作上下文' },
  list_creation_objects: {operation:'浏览作品对象',progress:'正在浏览作品对象'},
  read_creation_references: {operation:'查看对象引用',progress:'正在查看对象引用'},
  query_creation_objects: { operation: '查找对象', progress: '正在查找对象' },
  create_creation_setting: { operation: '创建新设定', progress: '正在创建新设定' },
  patch_creation_prompts: { operation: '保存提示词调整', progress: '正在保存提示词调整' },
  revise_creation_object: { operation: '生成并保存完整设计', progress: '正在生成完整设计' },
  read_creation_objects: { operation: '查看设定和引用', progress: '正在查看设定和引用' },
  read_creation_prompt_page: { operation: '读取提示词原文', progress: '正在读取提示词原文' },
  apply_creation_changes: { operation: '保存创作调整', progress: '正在保存创作调整' },
  undo_creation_change: { operation: '撤销操作', progress: '正在撤销操作' },
  search_project_memory: { operation: '查找适用记忆', progress: '正在查找适用记忆' },
  get_creation_prompt_rules: { operation: '读取提示词规范', progress: '正在读取提示词规范' },
  finish_creation_reply: { operation: '保存回复与长期规则', progress: '正在保存回复与长期规则' },
}
export function creationAgentToolProgressLabel(name: string): string {
  return tr(TOOL_LABELS[name]?.progress ?? '正在调整提示词')
}
export function creationAgentToolOperationLabel(name: string): string {
  return tr(TOOL_LABELS[name]?.operation ?? '处理本地任务')
}
