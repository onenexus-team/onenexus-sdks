import { defineConfig } from 'vitest/config';

export default defineConfig({
    resolve: {
        conditions: ['development', 'import', 'module', 'node', 'default'],
    },
    test: {
        include: ['test/**/*.test.ts'],
        environment: 'node',
        coverage: {
            provider: 'v8',
            include: ['src/**/*.ts'],
            exclude: ['src/generated/**', 'src/**/index.ts'],
            reporter: ['text', 'html'],
        },
    },
});
