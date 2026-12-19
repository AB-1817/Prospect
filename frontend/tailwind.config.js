/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#1F2A37",
        slate: { 150: "#EDF1F5" },
        extracted: "#1A4F9C",
        calculated: "#1E7A3C",
        assumed: "#9A6A00",
        refused: "#A32020",
      },
      fontFamily: {
        sans: ["Inter", "Segoe UI", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};
