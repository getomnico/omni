import { defineConfig } from 'vite'

export default defineConfig({
    define: {
        'import.meta.env.VITE_CONTRACT_EXTENSION_MARKER': JSON.stringify(
            'contract-extension-vite-config-merged',
        ),
    },
})
