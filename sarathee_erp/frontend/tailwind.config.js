import frappeUIPreset from "frappe-ui/tailwind";

export default {
  presets: [frappeUIPreset],
  content: [
    "./index.html",
    "./src/**/*.{vue,ts}",
    "./node_modules/frappe-ui/src/**/*.{vue,js,ts}",
  ],
  theme: {
    extend: {
      colors: {
        denim: {
          DEFAULT: "#1e3a5f",
          deep: "#14283f",
          thread: "#3d5a80",
        },
        paper: "#f7f4ee",
        ink: "#1c1915",
      },
    },
  },
};
