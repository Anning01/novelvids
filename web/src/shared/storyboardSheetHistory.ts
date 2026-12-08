export interface SheetHistoryItem {
  task_id: string
  source: boolean
  image_url: string
  is_current: boolean
  instruction: string
  created_at: string
  model?: string
  saved: boolean
}
export interface SheetHistory {
  scene_id: number
  revision: string
  task_id?: string | null
  task_status?: number | null
  model_config_id?: number | null
  current_prompt?: string
  current_image_url: string
  items: SheetHistoryItem[]
}
