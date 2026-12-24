import '@fontsource-variable/manrope'
import '@fontsource-variable/noto-sans-sc'
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { i18n, initializeLocale } from './i18n'
import AppButton from './components/AppButton.vue'
import { refreshPublicSiteSettings, siteSettings } from './features/system/siteSettingsStore'
import router from './router'
import { initializeAppTheme } from './shared/appTheme'
import './styles.css'
import './features/workbench/styles/workbench.css'
import './features/workbench/styles/shengshimedia-workbench.css'
import './app-theme.css'

initializeAppTheme()

const INITIAL_BRANDING_TIMEOUT_MS = 1500

async function bootstrap() {
  if (!siteSettings.data) {
    await Promise.race([
      refreshPublicSiteSettings(),
      new Promise<void>(resolve => setTimeout(resolve, INITIAL_BRANDING_TIMEOUT_MS)),
    ])
  } else {
    void refreshPublicSiteSettings()
  }
  initializeLocale()
  createApp(App).use(i18n).component('AppButton', AppButton).use(createPinia()).use(router).mount('#app')
}

void bootstrap()
