import nextCoreWebVitals from "eslint-config-next/core-web-vitals";
import nextTypescript from "eslint-config-next/typescript";
import userFeedback from "./scripts/eslint-user-feedback.mjs";

const providerImports = {
  group: ["openai", "openai/*", "@anthropic-ai/sdk", "@anthropic-ai/sdk/*"],
  message: "Use the owning module's backend API.",
};

const eslintConfig = [
  { ignores: [".pytest_cache/**"] },
  ...nextCoreWebVitals,
  ...nextTypescript,
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["**/*.test.{ts,tsx}", "**/generated/**"],
    plugins: { dazah: { rules: { "user-feedback": userFeedback } } },
    rules: {
      "dazah/user-feedback": "error",
      "no-restricted-imports": ["error", { patterns: [providerImports] }],
      "no-restricted-syntax": ["error",
        {
          selector: "MemberExpression[object.object.name='process'][object.property.name='env']:matches([property.name=/^(LLM_|AGENT_LLM_PROXY_TOKEN|HERMES_|DAZAH_LLM_)/], [property.value=/^(LLM_|AGENT_LLM_PROXY_TOKEN|HERMES_|DAZAH_LLM_)/])",
          message: "Model configuration belongs to the backend.",
        },
        {
          selector: "Literal[value=/(\\/chat\\/completions|\\/api\\/v1\\/agent\\/llm\\/)/], TemplateElement[value.raw=/(\\/chat\\/completions|\\/api\\/v1\\/agent\\/llm\\/)/]",
          message: "Use the owning module's backend API.",
        },
      ],
    },
  },
  {
    files: ["src/components/**/*.{ts,tsx}", "src/app/**/*.{ts,tsx}"],
    ignores: ["**/*.test.{ts,tsx}", "src/components/shared/PlatformNotice.tsx"],
    rules: {
      "no-restricted-imports": ["error", {
        paths: [{ name: "antd", importNames: ["Alert"], message: "Use PlatformNotice." }],
        patterns: [
          { group: ["antd/es/alert", "antd/lib/alert"], message: "Use PlatformNotice." },
          providerImports,
        ],
      }],
    },
  },
  {
    rules: {
      "no-console": ["error", { allow: ["warn", "error"] }],
      "no-debugger": "error",
      "@typescript-eslint/no-explicit-any": "warn",
      "react/no-unescaped-entities": "warn",
      "react/jsx-key": "warn",
      "prefer-const": "warn",
      "react-hooks/rules-of-hooks": "warn",
      "react-hooks/exhaustive-deps": "warn",
      "react-hooks/react-compiler": "off",
      "react-hooks/set-state-in-effect": "warn",
      "react-hooks/static-components": "warn",
      "react-hooks/immutability": "warn",
      "react-hooks/purity": "warn",
    },
  },
];

export default eslintConfig;
