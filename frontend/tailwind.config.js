/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: ["class", '[data-theme="dark"]'],
  theme: {
    extend: {
      colors: {
        canvas: "var(--color-canvas)",
        paper: "var(--color-paper)",
        raised: "var(--color-raised)",
        ink: {
          DEFAULT: "var(--color-ink)",
          5: "var(--color-ink-5)",
          10: "var(--color-ink-10)",
          15: "var(--color-ink-15)",
        },
        charcoal: "var(--color-charcoal)",
        slate: {
          DEFAULT: "var(--color-slate)",
          150: "var(--color-bone)",
        },
        granite: "var(--color-granite)",
        taupe: "var(--color-taupe)",
        wash: "var(--color-wash)",
        bone: "var(--color-bone)",
        signal: "var(--color-signal)",
        orbit: "var(--color-orbit)",
        clay: "var(--color-clay)",
        link: "var(--color-link)",
        extracted: {
          DEFAULT: "var(--color-extracted)",
          10: "var(--color-extracted-10)",
          25: "var(--color-extracted-25)",
        },
        calculated: {
          DEFAULT: "var(--color-calculated)",
          5: "var(--color-calculated-5)",
          10: "var(--color-calculated-10)",
          25: "var(--color-calculated-25)",
        },
        assumed: {
          DEFAULT: "var(--color-assumed)",
          5: "var(--color-assumed-5)",
          10: "var(--color-assumed-10)",
          15: "var(--color-assumed-15)",
          25: "var(--color-assumed-25)",
        },
        refused: {
          DEFAULT: "var(--color-refused)",
          5: "var(--color-refused-5)",
          10: "var(--color-refused-10)",
          20: "var(--color-refused-20)",
          25: "var(--color-refused-25)",
        },
        "canvas-15": "var(--color-canvas-15)",
        "canvas-20": "var(--color-canvas-20)",
        "canvas-25": "var(--color-canvas-25)",
        "ink-60": "var(--color-ink-60)",
      },
      fontFamily: {
        sans: ["Sofia Sans", "Inter", "Segoe UI", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "Consolas", "monospace"],
      },
      borderRadius: {
        control: "20px",
        stadium: "40px",
        detail: "6px",
      },
      boxShadow: {
        dock: "0 4px 24px var(--shadow-alpha-light)",
        paper: "0 24px 48px var(--shadow-alpha-medium)",
      },
      fontSize: {
        hero: ["4rem", { lineHeight: "1", letterSpacing: "-0.02em" }],
        section: ["2.25rem", { lineHeight: "2.75rem", letterSpacing: "-0.02em" }],
        subhead: ["1.5rem", { lineHeight: "1.2", letterSpacing: "-0.02em" }],
      },
      keyframes: {
        arrive: {
          from: { opacity: "0.92", transform: "translateY(7px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        swap: {
          from: { opacity: "0.88", transform: "translateY(3px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        progress: {
          from: { transform: "scaleX(0)" },
          to: { transform: "scaleX(1)" },
        },
        "fade-in": {
          from: { opacity: "0" },
          to: { opacity: "1" },
        },
        "slide-up": {
          from: { opacity: "0", transform: "translateY(12px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "slide-down": {
          from: { opacity: "0", transform: "translateY(-8px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
      },
      animation: {
        arrive: "arrive 0.55s cubic-bezier(0.2, 0.7, 0.25, 1) both",
        swap: "swap 0.24s ease-out both",
        progress: "progress 0.85s ease-out both",
        "fade-in": "fade-in 0.3s ease-out both",
        "slide-up": "slide-up 0.4s cubic-bezier(0.2, 0.7, 0.25, 1) both",
        "slide-down": "slide-down 0.3s ease-out both",
      },
    },
  },
  plugins: [],
};
