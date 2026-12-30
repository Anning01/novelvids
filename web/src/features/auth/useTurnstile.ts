import { ref, watch, type Ref } from 'vue'
import { tr } from '@/i18n'

export interface TurnstileApi {
  render: (
    container: HTMLElement,
    options: {
      sitekey: string
      action?: string
      theme?: 'light' | 'dark' | 'auto'
      callback?: (token: string) => void
      'expired-callback'?: () => void
      'error-callback'?: () => void
    },
  ) => string
  reset: (widgetId?: string) => void
  remove: (widgetId?: string) => void
}

export interface UseTurnstileOptions {
  container: Readonly<Ref<HTMLElement | null>>
  siteKey: Readonly<Ref<string>>
  theme?: 'light' | 'dark' | 'auto'
  action?: string
  onVerified?: (token: string) => void
}

const TURNSTILE_SCRIPT_ID = 'cf-turnstile-api-script'
const TURNSTILE_SCRIPT_SRC = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'

let turnstileScriptPromise: Promise<TurnstileApi | null> | null = null

function getTurnstileGlobal(): TurnstileApi | null {
  if (typeof window === 'undefined') return null
  const w = window as Window & { turnstile?: TurnstileApi }
  return w.turnstile ?? null
}

export function loadTurnstileScript(): Promise<TurnstileApi | null> {
  const existing = getTurnstileGlobal()
  if (existing) return Promise.resolve(existing)
  if (turnstileScriptPromise) return turnstileScriptPromise
  turnstileScriptPromise = new Promise<TurnstileApi | null>((resolve) => {
    const finish = (api: TurnstileApi | null) => {
      if (!api) turnstileScriptPromise = null
      resolve(api)
    }
    const existingEl = document.getElementById(TURNSTILE_SCRIPT_ID) as HTMLScriptElement | null
    if (existingEl) {
      const ready = getTurnstileGlobal()
      if (ready) {
        finish(ready)
        return
      }
      existingEl.addEventListener('load', () => finish(getTurnstileGlobal()), { once: true })
      existingEl.addEventListener('error', () => finish(null), { once: true })
      return
    }
    const script = document.createElement('script')
    script.id = TURNSTILE_SCRIPT_ID
    script.src = TURNSTILE_SCRIPT_SRC
    script.async = true
    script.defer = true
    script.onload = () => finish(getTurnstileGlobal())
    script.onerror = () => finish(null)
    document.head.appendChild(script)
  })
  return turnstileScriptPromise
}

export function useTurnstile(options: UseTurnstileOptions) {
  const turnstileToken = ref('')
  const turnstileError = ref('')
  let turnstileWidgetId: string | null = null

  function teardownTurnstileWidget() {
    turnstileToken.value = ''
    turnstileError.value = ''
    if (turnstileWidgetId !== null) {
      try {
        getTurnstileGlobal()?.remove(turnstileWidgetId)
      } catch {
        // Ignore third-party widget cleanup errors
      }
      turnstileWidgetId = null
    }
  }

  function resetTurnstileWidget() {
    turnstileToken.value = ''
    if (turnstileWidgetId !== null) {
      try {
        getTurnstileGlobal()?.reset(turnstileWidgetId)
      } catch {
        // Ignore third-party widget reset errors
      }
    }
  }

  watch(
    [options.container, options.siteKey],
    async ([el, sitekey], _, onCleanup) => {
      if (!el || !sitekey) return
      let active = true
      onCleanup(() => {
        active = false
        teardownTurnstileWidget()
      })
      const apiObj = await loadTurnstileScript()
      if (!active) return
      if (!apiObj) {
        turnstileError.value = tr('人机验证组件加载失败，请刷新页面重试')
        return
      }
      try {
        turnstileWidgetId = apiObj.render(el, {
          sitekey,
          action: options.action ?? 'signup',
          theme: options.theme ?? 'auto',
          callback: (token: string) => {
            if (!active) return
            turnstileToken.value = token
            turnstileError.value = ''
            options.onVerified?.(token)
          },
          'expired-callback': () => {
            if (!active) return
            turnstileToken.value = ''
          },
          'error-callback': () => {
            if (!active) return
            turnstileToken.value = ''
            turnstileError.value = tr('人机验证加载异常，请检查网络或刷新重试')
          },
        })
      } catch {
        turnstileError.value = tr('人机验证初始化失败，请刷新页面重试')
      }
    },
    { flush: 'post' },
  )

  return {
    turnstileToken,
    turnstileError,
    resetTurnstileWidget,
    teardownTurnstileWidget,
  }
}
