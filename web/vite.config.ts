import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import { sveltekit } from '@sveltejs/kit/vite'
import { defineConfig, loadConfigFromFile, mergeConfig, type UserConfig } from 'vite'

const baseConfig: UserConfig = {
    plugins: [tailwindcss(), sveltekit()],
    build: {
        rollupOptions: {
            external: ['@getomnico/okta-sso', '@getomnico/entra-sso'],
        },
    },
}

// Core doesn't ship this file; a downstream build can add it to extend the config.
const extensionConfigPath = fileURLToPath(new URL('./vite.extensions.ts', import.meta.url))

export default defineConfig(async (env) => {
    if (!existsSync(extensionConfigPath)) {
        return baseConfig
    }
    const loaded = await loadConfigFromFile(env, extensionConfigPath)
    if (!loaded) {
        throw new Error(`Failed to load ${extensionConfigPath}`)
    }
    return mergeConfig(baseConfig, loaded.config)
})
