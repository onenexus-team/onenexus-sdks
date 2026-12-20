import { defineConfig } from 'tsdown';

export default defineConfig({
    entry: {
        index: 'src/index.ts',
        'node/index': 'src/node/index.ts',
    },
    outDir: 'dist',
    format: ['esm'],
    platform: 'neutral',
    fixedExtension: false,
    target: 'es2022',
    dts: true,
    clean: true,
    sourcemap: true,
    treeshake: true,
    failOnWarn: true,
    // Keep Node built-in external for the Node-only `./node` subpath; `dist-bundle.test.ts`
    // enforces that the root entrypoint never pulls it in.
    deps: {
        neverBundle: ['node:fs/promises'],
    },
});
