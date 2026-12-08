import type { Theme } from "vitepress";
import DefaultTheme from "vitepress/theme";
import { type Component, defineComponent, h, onMounted, ref } from "vue";
import ApiPlayground from "./components/ApiPlayground.vue";
import BatteryCalculator from "./components/BatteryCalculator.vue";
import CircuitLab from "./components/CircuitLab.vue";
import NodeExplorer from "./components/NodeExplorer.vue";
import PortChecker from "./components/PortChecker.vue";
import ServerPanel from "./components/ServerPanel.vue";
import "./custom.css";

/** Rendered in the browser only: they read this browser's saved server and sign-in. */
const clientOnly = (inner: Component) =>
  defineComponent({
    inheritAttrs: false,
    setup(_, { attrs }) {
      const mounted = ref(false);
      onMounted(() => {
        mounted.value = true;
      });
      return () => (mounted.value ? h(inner, attrs) : h("div", { class: "qs-box qs-faint" }, "Loading…"));
    },
  });

// Interactive widgets usable in any page: <ApiPlayground template="grover-search" />, ...
export default {
  extends: DefaultTheme,
  enhanceApp({ app }) {
    app.component("ApiPlayground", clientOnly(ApiPlayground));
    app.component("BatteryCalculator", clientOnly(BatteryCalculator));
    app.component("CircuitLab", clientOnly(CircuitLab));
    app.component("NodeExplorer", clientOnly(NodeExplorer));
    app.component("PortChecker", clientOnly(PortChecker));
    app.component("ServerPanel", clientOnly(ServerPanel));
  },
} satisfies Theme;
