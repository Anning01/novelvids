const imageTypes = ['image/jpeg', 'image/png', 'image/webp', 'image/gif']
const videoTypes = ['video/mp4', 'video/quicktime']
const audioTypes = ['audio/mpeg', 'audio/mp3', 'audio/wav', 'audio/x-wav', 'audio/wave']

export const imageUploadAccept = imageTypes.join(',')
export const videoUploadAccept = [...videoTypes, '.mp4', '.mov'].join(',')
export const audioUploadAccept = [...audioTypes, '.mp3', '.wav'].join(',')

export function droppedMediaKind(file: File) {
  if (imageTypes.includes(file.type)) return 'image_media'
  if (videoTypes.includes(file.type)) return 'video_media'
  if (audioTypes.includes(file.type)) return 'audio_media'
  if (!file.type || file.type === 'application/octet-stream') {
    if (/\.(jpe?g|png|webp|gif)$/i.test(file.name)) return 'image_media'
    if (/\.(mp4|mov)$/i.test(file.name)) return 'video_media'
    if (/\.(mp3|wav)$/i.test(file.name)) return 'audio_media'
  }
  return null
}
