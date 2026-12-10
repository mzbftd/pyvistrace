import tseslint from "typescript-eslint";
import reactHooks from "eslint-plugin-react-hooks";

// Only the checks that catch real bugs: React's rules of hooks.
export default tseslint.config({
  files: ["src/**/*.{ts,tsx}"],
  languageOptions: { parser: tseslint.parser },
  plugins: { "react-hooks": reactHooks },
  rules: {
    "react-hooks/rules-of-hooks": "error",
    "react-hooks/exhaustive-deps": "warn",
  },
});
