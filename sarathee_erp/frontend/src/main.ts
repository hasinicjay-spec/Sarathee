import { createApp } from "vue";
import { FrappeUI } from "frappe-ui";
import "frappe-ui/style.css";
import App from "./App.vue";
import "./style.css";

createApp(App).use(FrappeUI).mount("#app");
