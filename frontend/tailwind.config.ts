import type { Config } from "tailwindcss";

export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        terminal: {
          bg: "#020617",
          panel: "#0b1220",
          border: "#1e293b",
          bid: "#10b981",
          ask: "#ef4444",
          accent: "#06b6d4",
        },
      },
    },
  },
  plugins: [],
} satisfies Config;
