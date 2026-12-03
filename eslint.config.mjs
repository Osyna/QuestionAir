import nextVitals from "eslint-config-next/core-web-vitals";
import nextTypescript from "eslint-config-next/typescript";

export default [
  ...nextVitals,
  ...nextTypescript,
  { files: ["frontend/**/*.{ts,tsx}"], settings: { next: { rootDir: "frontend/" } } },
  { ignores: ["**/.next/**", "**/dist/**", "**/node_modules/**", "frontend/next-env.d.ts"] },
];
