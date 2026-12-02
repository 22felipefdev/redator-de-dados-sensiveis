import { fileURLToPath, URL } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, type ProxyOptions } from 'vite';

// Dentro do Compose o backend se chama "api". Fora dele, use API_URL (ou VITE_API_URL).
const alvoApi = process.env.API_URL || process.env.VITE_API_URL || 'http://api:8000';

// O token fica no processo do Vite e é injetado no proxy; nunca entra no bundle.
function injetarCredencial(
    proxy: Parameters<NonNullable<ProxyOptions['configure']>>[0],
): void {
    proxy.on('proxyReq', (proxyReq) => {
        const token = process.env.API_AUTH_TOKEN;
        if (token) proxyReq.setHeader('Authorization', `Bearer ${token}`);
    });
}

const proxyApi = (): ProxyOptions => ({
    target: alvoApi.replace(/\/$/, ''),
    changeOrigin: true,
    configure: injetarCredencial,
    // Sem diretivas do Nginx no dev: o limite é da API e do front.
    proxyTimeout: 120_000,
});

export default defineConfig({
    plugins: [react()],
    resolve: {
        alias: {
            '@': fileURLToPath(new URL('./src', import.meta.url)),
        },
    },
    server: {
        host: '0.0.0.0',
        port: 5173,
        proxy: {
            '/api': proxyApi(),
        },
    },
    preview: {
        proxy: {
            '/api': proxyApi(),
        },
    },
});
