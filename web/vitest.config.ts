import { sveltekit } from '@sveltejs/kit/vite'
import { defineConfig } from 'vitest/config'

export default defineConfig({
    plugins: [sveltekit()],
    test: {
        pool: 'forks',
        testTimeout: 30_000,
        hookTimeout: 120_000,
        globalSetup: ['./vitest.global-setup.ts'],
        setupFiles: ['./vitest.setup.ts'],
        include: ['src/**/*.test.ts'],
    },
})
