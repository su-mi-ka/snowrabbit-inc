// These are the public demo defaults. Relative image paths work on a static host.
// The live roster uses the connected board's own agents, names and avatars.
globalThis.FlowConfig = {
  name: { en: "Snowrabbit.inc", ja: "Snowrabbit.inc" },
  icon: "./icon.svg",
  theme: "light",
  text: "normal",
  accent: { light: "#365b96", dark: "#a8c7ff" },
  sampleAgents: {
    coord:  { name: { en: "Coordinator", ja: "進行担当" },     icon: "./sample-avatars/coord.png" },
    build:  { name: { en: "Builder",     ja: "ビルド担当" },   icon: "./sample-avatars/build.png" },
    review: { name: { en: "Reviewer",    ja: "レビュー担当" }, icon: "./sample-avatars/review.png" },
    verify: { name: { en: "Verifier",    ja: "検証担当" },     icon: "./sample-avatars/verify.png" }
  }
};
