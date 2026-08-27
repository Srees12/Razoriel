import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{ts,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        surface: {
          DEFAULT: "#ffffff",
          muted: "#f6f7f9",
          inverted: "#0b0d12",
        },
        line: "#e3e6ea",
        ink: {
          DEFAULT: "#0b0d12",
          muted: "#5b6472",
        },
        accent: {
          DEFAULT: "#1c4ed8",
          soft: "#eef2ff",
        },
        state: {
          success: "#0f7b4f",
          warning: "#a55b00",
          danger: "#b42318",
        },
      },
      fontFamily: {
        sans: ["var(--font-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", "ui-monospace", "SFMono-Regular", "monospace"],
      },
    },
  },
  plugins: [],
};

export default config;
